"""Run the magnet's code.py on a desktop with a fake CrowPanel and a fake Adafruit IO.

Each run() is one wake-up. Sleep memory, NVM, the cloud feed and the e-paper panel
itself persist between runs, like on the real board. Both screen chips are emulated
from their command sets: the SSD1683 (board v1.0) and the UC8276C (board v1.2).
"""
import json
import os
import re
import sys
import types

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
CP = os.path.join(HERE, "..", "board")
W, H = 400, 300


class Clock:
    t = 1000.0
    stop_at = float("inf")


class StopSim(BaseException):
    """Ends a run that never sleeps (plugged-in mode); code.py's 'except Exception' can't catch it."""


def fake_sleep(seconds):
    Clock.t += max(0.0, seconds)
    if Clock.t > Clock.stop_at:
        raise StopSim()


def fake_monotonic():
    Clock.t += 0.0005          # every look at the clock costs a little time (avoids endless loops)
    return Clock.t


def unpack(buf):
    return np.unpackbits(np.frombuffer(bytes(buf), np.uint8)).reshape(H, W).astype(bool)


class Panel:
    """The glass: what a person would see. Survives deep sleep and power cuts."""

    def __init__(self):
        rng = np.random.default_rng(1)
        self.pixels = rng.integers(0, 2, (H, W)).astype(np.uint8) * 255   # unknown at first
        self.full = 0
        self.quick = 0
        self.gray = 0


class Chip:
    """Shared plumbing: command/data parsing, BUSY timing, power."""

    def __init__(self, world):
        self.world = world
        self.panel = world.panel
        self.busy_until = 0.0
        self.cmd = None
        self.data = bytearray()
        self.errors = world.errors
        self.asleep = False

    def powered(self):
        return self.world.pins.get("GPIO7") is True

    def hw_reset(self):
        self.asleep = False
        self.busy_until = Clock.t + 0.002
        self.on_reset()

    def write(self, dc, data):
        if not self.powered():
            self.errors.append("SPI traffic while the screen has no power")
            return
        if self.asleep:
            self.errors.append("SPI traffic while the chip is in deep sleep")
            return
        if Clock.t < self.busy_until:
            self.errors.append("SPI traffic while BUSY (%s)" % (hex(self.cmd) if self.cmd is not None else "?"))
        if not dc:
            for c in data:
                self.finish()
                self.cmd = c
                self.data = bytearray()
                self.start(c)
        else:
            self.data += data
            self.stream(data)

    def finish(self):
        if self.cmd is not None:
            self.end(self.cmd, bytes(self.data))
            self.cmd = None

    def cs_high(self):
        self.finish()

    # hooks
    def on_reset(self):
        pass

    def start(self, c):
        pass

    def stream(self, data):
        pass

    def end(self, c, data):
        pass


class SSD1683(Chip):
    busy_when = True

    def __init__(self, world):
        super().__init__(world)
        self.on_reset()

    def on_reset(self):
        rng = np.random.default_rng(int(Clock.t * 1000) % 2**32)
        self.ram = {0x24: bytearray(rng.integers(0, 256, 15000, dtype=np.uint8).tobytes()),
                    0x26: bytearray(rng.integers(0, 256, 15000, dtype=np.uint8).tobytes())}
        self.win = (0, 49, 0, 299)
        self.ctr = [0, 0]
        self.ctrl21 = b"\x00\x00"
        self.seq = None
        self.lut = None

    def start(self, c):
        if c in (0x24, 0x26):
            self.ram_cmd = c

    def stream(self, data):
        if self.cmd not in (0x24, 0x26):
            return
        x0, x1, y0, y1 = self.win
        ram = self.ram[self.cmd]
        for b in data:
            x, y = self.ctr
            ram[y * 50 + x] = b
            x += 1
            if x > x1:
                x = x0
                y += 1
                if y > y1:
                    y = y0
            self.ctr = [x, y]

    def end(self, c, d):
        if c == 0x12:
            self.on_reset_soft()
            self.busy_until = Clock.t + 0.005
        elif c == 0x11 and d != b"\x03":
            self.errors.append("unexpected data entry mode")
        elif c == 0x44:
            self.win = (d[0], d[1], self.win[2], self.win[3])
        elif c == 0x45:
            self.win = (self.win[0], self.win[1], d[0] | d[1] << 8, d[2] | d[3] << 8)
        elif c == 0x4E:
            self.ctr[0] = d[0]
        elif c == 0x4F:
            self.ctr[1] = d[0] | d[1] << 8
        elif c == 0x21:
            self.ctrl21 = d
        elif c == 0x22:
            self.seq = d[0]
        elif c == 0x32:
            self.lut = d
        elif c == 0x10 and d[:1] == b"\x01":
            self.asleep = True
        elif c == 0x20:
            self.activate()

    def on_reset_soft(self):
        self.ctrl21, self.seq, self.lut = b"\x00\x00", None, None
        self.win = (0, 49, 0, 299)

    def activate(self):
        p = self.panel
        new = unpack(self.ram[0x24])
        old = unpack(self.ram[0x26])
        if self.seq == 0xF7:
            if self.ctrl21[0] != 0x40:
                self.errors.append("full refresh without bypassing the previous RAM")
            p.pixels = np.where(new, 255, 0).astype(np.uint8)
            p.full += 1
            self.busy_until = Clock.t + 3.0
        elif self.seq == 0xFC:
            x0, x1, y0, y1 = self.win
            region = np.zeros((H, W), bool)
            region[y0:y1 + 1, x0 * 8:(x1 + 1) * 8] = True
            if not (p.pixels[region & (old != new)] == np.where(old, 255, 0)[region & (old != new)]).all():
                self.errors.append("quick refresh: 'previous' RAM doesn't match the glass")
            change = region & (old != new)
            p.pixels[change] = np.where(new[change], 255, 0)
            p.quick += 1
            self.busy_until = Clock.t + 0.4
        elif self.seq == 0xCF:
            if self.lut is None or len(self.lut) != 227:
                self.errors.append("4-gray refresh without the 227-byte waveform")
            msb, lsb = old, new                         # RAM 0x26 holds the high bit
            p.pixels = (msb * 170 + lsb * 85).astype(np.uint8)
            p.full += 1
            p.gray += 1
            self.busy_until = Clock.t + 3.0
        else:
            self.errors.append("unknown update sequence %r" % self.seq)


class UC8276C(Chip):
    busy_when = False

    def __init__(self, world):
        super().__init__(world)
        self.on_reset()

    def on_reset(self):
        rng = np.random.default_rng(int(Clock.t * 1000 + 7) % 2**32)
        self.old = bytearray(rng.integers(0, 256, 15000, dtype=np.uint8).tobytes())
        self.new = bytearray(rng.integers(0, 256, 15000, dtype=np.uint8).tobytes())
        self.on = False
        self.lut_kind = None
        self.frames = 0
        self.pos = 0
        self.window = None          # (byte0, byte1, y0, y1) while partial window mode is on
        self.pt_scan = 1

    def powered(self):
        return super().powered() and self.world.pins.get("GPIO41") is True

    def start(self, c):
        self.pos = 0
        if c in (0x10, 0x13) and self.window is not None:
            self.pos = 0

    def stream(self, data):
        if self.cmd in (0x10, 0x13):
            ram = self.old if self.cmd == 0x10 else self.new
            if self.window is None:
                n = min(len(data), 15000 - self.pos)
                ram[self.pos:self.pos + n] = data[:n]
                self.pos += n
            else:
                b0, b1, y0, y1 = self.window
                width = b1 - b0
                for byte in data:
                    r, c = divmod(self.pos, width)
                    if y0 + r < y1:
                        ram[(y0 + r) * 50 + b0 + c] = byte
                    self.pos += 1

    def end(self, c, d):
        if c == 0x20 and len(d) >= 14:
            self.frames = sum(sum(b & 0x3F for b in d[g + 1:g + 5]) * d[g + 5] for g in range(0, len(d) - 6, 7))
        elif c == 0x21:
            self.lut_kind = "full" if d[1] == 0x48 else "part"
        elif c == 0x04:
            self.on = True
            self.busy_until = Clock.t + 0.05
        elif c == 0x02:
            self.on = False
            self.busy_until = Clock.t + 0.05
        elif c == 0x07 and d[:1] == b"\xA5":
            self.asleep = True
        elif c == 0x91:
            self.window = (0, 50, 0, 300)
        elif c == 0x92:
            self.window = None
        elif c == 0x90:
            if self.window is None:
                self.errors.append("UC8276C: window set outside partial mode")
                return
            x0, x1, y0, y1 = (d[0] << 8 | d[1]), (d[2] << 8 | d[3]), (d[4] << 8 | d[5]), (d[6] << 8 | d[7])
            if x0 % 8 or x1 % 8 != 7:
                self.errors.append("UC8276C: window not on byte edges")
            self.window = (x0 // 8, x1 // 8 + 1, y0, y1 + 1)
            self.pt_scan = d[8]
        elif c in (0x10, 0x13):
            b0, b1, y0, y1 = self.window or (0, 50, 0, 300)
            if len(d) != (b1 - b0) * (y1 - y0):
                self.errors.append("UC8276C: frame data is %d bytes, window needs %d" % (len(d), (b1 - b0) * (y1 - y0)))
        elif c == 0x12:
            self.refresh()

    def refresh(self):
        p = self.panel
        if not self.on:
            self.errors.append("UC8276C: refresh without power on")
            return
        new, old = ~unpack(self.new), ~unpack(self.old)     # on this chip a 1 bit is black (seen on the board)
        mask = np.ones((H, W), bool)
        if self.window is not None:
            b0, b1, y0, y1 = self.window
            mask[:] = False
            mask[y0:y1, b0 * 8:b1 * 8] = True
            if self.pt_scan and (old[~mask] != new[~mask]).any():
                self.errors.append("UC8276C: stale RAM outside the window would be driven")
        if self.lut_kind == "full":
            if self.window is not None:
                self.errors.append("UC8276C: full refresh inside a partial window")
            p.pixels = np.where(new, 255, 0).astype(np.uint8)
            p.full += 1
        elif self.lut_kind == "part":
            change = (old != new) & mask
            if not (p.pixels[change] == np.where(old, 255, 0)[change]).all():
                self.errors.append("quick refresh: 'old' data doesn't match the glass")
            p.pixels[change] = np.where(new[change], 255, 0)
            p.quick += 1
            p.quick_frames = getattr(p, "quick_frames", []) + [self.frames]
        else:
            self.errors.append("UC8276C: refresh with no waveform loaded")
            return
        self.busy_until = Clock.t + self.frames * 0.02 + 0.03


class World:
    """State that survives between wake-ups (sleep memory, NVM, the cloud, the glass)."""

    def __init__(self, board_version="v1.0"):
        self.version = board_version
        self.sleep_memory = bytearray(256)
        self.nvm = bytearray(256)
        self.server_time = 1_765_800_000      # 2025-12-15 ~12:00 UTC (7 am New York)
        self.feed = []
        self.feed_exists = True
        self.key_ok = True
        self.wifi_ok = True
        self.panel = Panel()
        self.pins = {}
        self.errors = []
        self.log = []
        self.buttons = []                     # (start, end, pin name) presses by fake clock
        self.pending_post_at = None
        self.chip = None
        self.settings = {"WIFI_SSID": "home", "WIFI_PASSWORD": "pw", "AIO_USERNAME": "me", "AIO_KEY": "k"}
        import tempfile
        self.settings_path = tempfile.mktemp(suffix=".toml")


GPIO = {"BUTTON_BOOT": 0, "BUTTON_EXIT": 1, "BUTTON_MENU": 2, "ROCKER_DOWN": 4, "ROCKER_CLICK": 5,
        "ROCKER_UP": 6, "EPD_ENABLE": 7, "LED": 41, "EPD_BUSY": 48, "EPD_RES": 47, "EPD_DC": 46,
        "EPD_CS": 45, "EPD_CLK": 12, "EPD_MOSI": 11}


class Pin:
    def __init__(self, gpio):
        self.name = "GPIO%d" % gpio

    def __repr__(self):
        return self.name


def install(world, wake):
    pins = {g: Pin(g) for g in set(GPIO.values())}
    board = types.ModuleType("board")
    for n, g in GPIO.items():
        setattr(board, n, pins[g])
    microcontroller = types.ModuleType("microcontroller")
    microcontroller.nvm = world.nvm

    class Reset(BaseException):
        pass

    def reset():
        raise Reset()

    microcontroller.reset = reset
    microcontroller.Reset = Reset
    microcontroller.pin = types.SimpleNamespace(**{p.name: p for p in pins.values()})

    world.chip = (SSD1683 if world.version == "v1.0" else UC8276C)(world)
    chip = world.chip
    claimed = set()

    # digitalio ---------------------------------------------------------
    digitalio = types.ModuleType("digitalio")

    class Pull:
        UP, DOWN = "up", "down"

    class DigitalInOut:
        def __init__(self, pin):
            if pin.name in claimed:
                raise ValueError("%s in use" % pin.name)
            claimed.add(pin.name)
            self.pin = pin
            self.out = None

        def switch_to_input(self, pull=None):
            self.out = None

        def switch_to_output(self, value=False):
            self.out = None
            self.value = value

        @property
        def value(self):
            if self.out is not None:
                return self.out
            if self.pin.name == "GPIO48":
                busy = Clock.t < chip.busy_until
                if isinstance(chip, UC8276C) and not chip.powered():
                    busy = True
                return chip.busy_when if busy else (not chip.busy_when)
            for start, end, name in world.buttons:
                if name == self.pin.name and start <= Clock.t < end:
                    return False
            return True

        @value.setter
        def value(self, v):
            prev = world.pins.get(self.pin.name)
            self.out = bool(v)
            world.pins[self.pin.name] = bool(v)
            if self.pin.name == "GPIO47" and prev is False and v:
                chip.hw_reset()
            if self.pin.name == "GPIO45" and v:
                chip.cs_high()
            if self.pin.name == "GPIO7" and not v:
                chip.on_reset()

        def deinit(self):
            claimed.discard(self.pin.name)
            if self.out is not None and self.pin.name in ("GPIO7", "GPIO41") and self.out:
                world.errors.append("%s left on when released" % self.pin.name)
            if self.pin.name in ("GPIO7", "GPIO41"):
                world.pins[self.pin.name] = False

    digitalio.Pull = Pull
    digitalio.DigitalInOut = DigitalInOut

    if getattr(world, "cp11", False):
        for g in (11, 12, 45, 46, 47, 48):
            claimed.add("GPIO%d" % g)
        claimed.add("GPIO7")                 # the board turns the screen power on and keeps it
        world.pins["GPIO7"] = True

        state = {"alive": True}

        class FourWire:
            def send(self, command, data):
                if not state["alive"]:
                    raise ValueError("Object has been deinitialized and can no longer be used. Create a new object.")
                world.pins["GPIO45"] = False; world.pins["GPIO46"] = False
                chip.write(False, bytes((command,)))
                if data:
                    world.pins["GPIO46"] = True
                    chip.write(True, bytes(data))
                world.pins["GPIO45"] = True; chip.cs_high()

            def reset(self):
                if not state["alive"]:
                    raise ValueError("Object has been deinitialized and can no longer be used. Create a new object.")
                world.pins["GPIO47"] = False
                world.pins["GPIO47"] = True
                chip.hw_reset()

        class EPaperDisplay:
            root_group = None
            busy = False

            @property
            def bus(self):
                if not state["alive"]:
                    raise ValueError("Object has been deinitialized and can no longer be used. Create a new object.")
                return FourWire()

            def deinit(self):
                # what the real board does: control pins and BUSY come free, the SPI pins stay held
                state["alive"] = False
                for g in (45, 46, 47, 48):
                    claimed.discard("GPIO%d" % g)

        board.DISPLAY = EPaperDisplay()

    # busio -------------------------------------------------------------
    busio = types.ModuleType("busio")

    class SPI:
        def __init__(self, clock, MOSI=None, MISO=None):
            for p in (clock, MOSI):
                if p.name in claimed:
                    raise ValueError("%s in use" % p.name)
                claimed.add(p.name)
            self.pins = (clock, MOSI)
            self.locked = False

        def try_lock(self):
            self.locked = True
            return True

        def configure(self, **kw):
            pass

        def write(self, data):
            assert self.locked
            if world.pins.get("GPIO45") is not False:
                world.errors.append("SPI write with CS high")
            chip.write(world.pins.get("GPIO46"), bytes(data))

        def unlock(self):
            self.locked = False

        def deinit(self):
            for p in self.pins:
                claimed.discard(p.name)

    busio.SPI = SPI

    if getattr(world, "spi_singleton", False):
        class SharedSPI(SPI):
            def __init__(self):
                self.pins = ()
                self.locked = False

            def deinit(self):
                world.errors.append("the board's shared SPI was deinitialized")

        shared = SharedSPI()
        for g in (11, 12):
            claimed.add("GPIO%d" % g)
        board.EPD_SPI = lambda: shared

    displayio = types.ModuleType("displayio")
    displayio.release_displays = lambda: None
    displayio.Group = lambda: object()

    # alarm -------------------------------------------------------------
    alarm = types.ModuleType("alarm")
    alarm.sleep_memory = world.sleep_memory
    alarm_time = types.ModuleType("alarm.time")
    alarm_pin = types.ModuleType("alarm.pin")

    class TimeAlarm:
        def __init__(self, monotonic_time):
            self.monotonic_time = monotonic_time

    class PinAlarm:
        def __init__(self, pin, value, pull=False, edge=False):
            if pin.name in claimed:
                raise ValueError("%s in use (PinAlarm)" % pin.name)
            self.pin, self.value, self.pull = pin, value, pull

    alarm_time.TimeAlarm, alarm_pin.PinAlarm = TimeAlarm, PinAlarm
    alarm.time, alarm.pin = alarm_time, alarm_pin

    class Slept(Exception):
        pass

    def exit_and_deep_sleep_until_alarms(*alarms):
        raise Slept(alarms)

    alarm.exit_and_deep_sleep_until_alarms = exit_and_deep_sleep_until_alarms
    alarm.Slept = Slept
    if wake == "boot":
        alarm.wake_alarm = None
    elif wake == "timer":
        alarm.wake_alarm = TimeAlarm(0)
    else:
        alarm.wake_alarm = PinAlarm.__new__(PinAlarm)
        alarm.wake_alarm.pin, alarm.wake_alarm.value = pins[GPIO[wake]], False

    # network -------------------------------------------------------------
    wifi = types.ModuleType("wifi")

    class Radio:
        connected = False

        def connect(self, ssid, password, timeout=None):
            if not world.wifi_ok:
                raise ConnectionError("no AP")
            Clock.t += 3
            self.connected = True

    wifi.radio = Radio()
    socketpool = types.ModuleType("socketpool")
    socketpool.SocketPool = lambda radio: object()
    ssl = types.ModuleType("ssl")
    ssl.create_default_context = lambda: object()
    requests_mod = types.ModuleType("adafruit_requests")

    class Response:
        def __init__(self, code, text):
            import email.utils
            self.status_code, self.text = code, text
            self.headers = {"date": email.utils.formatdate(srv(), usegmt=True)}

        def close(self):
            pass

    def srv():
        return world.server_time + int(Clock.t - getattr(world, "run_start", Clock.t))

    def deliver_pending():
        if world.pending_post_at and Clock.t >= world.pending_post_at[0]:
            world.feed.append(srv() + world.pending_post_at[1])
            world.pending_post_at = None

    class Session:
        def __init__(self, pool, ctx):
            pass

        def get(self, url, headers=None, timeout=None):
            deliver_pending()
            url = re.sub(r"[?&]n=\d+$", "", url)      # code.py adds a counter so replies are never cached
            world.log.append(("GET", url.split("/api/v2")[1]))
            stale = getattr(world, "stale_clock", 0)
            if "/time/seconds" in url:
                return Response(200, "%d\n" % (srv() - stale))
            if not world.key_ok:
                return Response(401, '{"error":"bad key"}')
            if not world.feed_exists:
                return Response(404, '{"error":"not found"}')
            style = getattr(world, "aio_style", "epoch")
            def iso(t):
                import datetime
                return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if url.endswith("/data/last"):
                if not world.feed or style == "list_only":
                    return Response(404, '{"error":"no data"}')
                row = {"value": "called", "feed_key": "mom-calls"}
                if style == "created_at":
                    row["created_at"] = iso(world.feed[-1])
                elif style == "real":                 # what the real feed sent: fresh created_at, stale epoch
                    row["created_at"] = iso(world.feed[-1])
                    row["created_epoch"] = world.feed[-1] - stale
                else:
                    row["created_epoch"] = world.feed[-1] + 0.25
                return Response(200, json.dumps(row))
            if url.endswith("/data?limit=1"):
                if not world.feed:
                    return Response(200, "[]")
                return Response(200, json.dumps([{"value": "called", "created_at": iso(world.feed[-1])}]))
            return Response(200, "{}")

        def post(self, url, headers=None, json=None, timeout=None):
            world.log.append(("POST", url.split("/api/v2")[1], json))
            world.feed.append(srv())
            return Response(200, "{}")

    requests_mod.Session = Session

    # keypad: presses are queued in the background, even during a refresh ---
    keypad = types.ModuleType("keypad")

    class Event:
        def __init__(self):
            self.key_number, self.pressed, self.released = 0, False, False

    class _Events:
        def __init__(self, keys):
            self.keys = keys

        def clear(self):
            self.keys.pending = []
            self.keys.seen = Clock.t

        def get_into(self, ev):
            k = self.keys
            for n, p in enumerate(k.pins):
                for start, end, name in world.buttons:
                    if name != p.name:
                        continue
                    if k.seen < start <= Clock.t:
                        k.pending.append((start, n, True))
                    if k.seen < end <= Clock.t:
                        k.pending.append((end, n, False))
            k.seen = Clock.t
            if not k.pending:
                return False
            k.pending.sort()
            when, ev.key_number, ev.pressed = k.pending.pop(0)
            ev.timestamp = int(when * 1000) & ((1 << 29) - 1)
            ev.released = not ev.pressed
            return True

    class Keys:
        def __init__(self, pins, value_when_pressed=False, pull=True):
            for p in pins:
                if p.name in claimed:
                    raise ValueError("%s in use" % p.name)
            for p in pins:
                claimed.add(p.name)
            self.pins, self.pending, self.seen = list(pins), [], Clock.t
            for n, p in enumerate(self.pins):        # a key already down shows up as a press
                for start, end, name in world.buttons:
                    if name == p.name and start <= Clock.t < end:
                        self.pending.append((Clock.t, n, True))
            self.events = _Events(self)

        def deinit(self):
            for p in self.pins:
                claimed.discard(p.name)
            self.pins = []

    keypad.Keys, keypad.Event = Keys, Event

    # memorymap: the GPIO input register (GPIO48 = BUSY at bit 16) ----------
    memorymap = types.ModuleType("memorymap")

    def busy_level():
        busy = Clock.t < chip.busy_until
        if isinstance(chip, UC8276C) and not chip.powered():
            busy = True
        return chip.busy_when if busy else (not chip.busy_when)

    class AddressRange:
        def __init__(self, *, start, length):
            mode = getattr(world, "busy_reg", False)
            if not mode:
                raise ValueError("Address range not allowed")
            self.start, self.length, self.mode = start, length, mode

        def __getitem__(self, i):
            assert self.start == 0x60004040 and i == slice(0, 4), (self.start, i)
            level = busy_level() if self.mode is True else True    # "dead": never shows busy
            world.reg_reads = getattr(world, "reg_reads", 0) + 1
            return (0x2A00 | (int(level) << 16)).to_bytes(4, "little")

    memorymap.AddressRange = AddressRange

    sys.modules.update({
        "keypad": keypad, "memorymap": memorymap,
        "board": board, "microcontroller": microcontroller, "digitalio": digitalio,
        "busio": busio, "displayio": displayio, "alarm": alarm, "alarm.time": alarm_time,
        "alarm.pin": alarm_pin, "wifi": wifi, "socketpool": socketpool, "ssl": ssl,
        "adafruit_requests": requests_mod,
    })
    return alarm


def write_settings(world):
    with open(world.settings_path, "w") as fh:
        for k, v in world.settings.items():
            fh.write("%s = %s\n" % (k, v if isinstance(v, int) else '"%s"' % v))


def read_settings(world):
    world.settings = {}
    for line in open(world.settings_path).read().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            v = v.strip()
            world.settings[k.strip()] = v.strip('"') if v.startswith('"') else int(v)


def run(world, wake, env=None, settings=None):
    """One wake-up. Returns (log lines, seconds it chose to sleep, alarms, awake seconds).
    alarms is None if the board restarted itself (microcontroller.reset)."""
    for k, v in (env or {}).items():
        if v is None:
            world.settings.pop(k, None)
        else:
            world.settings[k] = v
    write_settings(world)
    for k in list(os.environ):
        if k in ("WIFI_SSID", "WIFI_PASSWORD", "AIO_USERNAME", "AIO_KEY", "AIO_FEED", "UTC_OFFSET_HOURS",
                 "GRAYS", "PANEL", "DEMO", "PLUGGED", "MODE") or k.startswith("CIRCUITPY_"):
            os.environ.pop(k)
    for k, v in world.settings.items():
        os.environ[k] = str(v)
    alarm = install(world, wake)
    import time as real_time
    real_time.sleep, real_time.monotonic = fake_sleep, fake_monotonic
    sys.modules.pop("epd", None)
    sys.path.insert(0, CP)
    src = open(os.path.join(CP, "code.py")).read()
    src = src.replace('ART_DIR = "/art"', 'ART_DIR = %r' % os.path.join(CP, "art"))
    src = src.replace('SETTINGS = "/settings.toml"', 'SETTINGS = %r' % world.settings_path)
    for name, value in (settings or {}).items():
        src, n = re.subn(r"^%s = .*$" % name, "%s = %r" % (name, value), src, count=1, flags=re.M)
        assert n == 1, name
    printed = []
    g = {"__name__": "__main__", "print": lambda *a: printed.append(" ".join(str(x) for x in a))}
    world.log = []
    start = world.run_start = Clock.t
    reset = sys.modules["microcontroller"].Reset
    try:
        exec(compile(src, "code.py", "exec"), g)
        raise AssertionError("code.py returned without sleeping")
    except alarm.Slept as s:
        alarms = s.args[0]
    except reset:
        alarms = None
    except StopSim:
        alarms = "stopped"
    finally:
        Clock.stop_at = float("inf")
        sys.path.remove(CP)
        read_settings(world)
    held = ("GPIO41",) if getattr(world, "cp11", False) else ("GPIO7", "GPIO41")
    if alarms == "stopped":                     # plugged-in mode: still running when we stopped looking
        awake = Clock.t - start
        world.server_time += int(awake)
        return printed, 0, "stopped", awake
    if alarms is None:
        for name in held:
            if world.pins.get(name):
                world.errors.append("%s still on at restart" % name)
        awake = Clock.t - start
        world.server_time += int(awake)
        return printed, 0, None, awake
    for name in held:
        if world.pins.get(name):
            world.errors.append("%s still on at sleep" % name)
    timer = [a for a in alarms if hasattr(a, "monotonic_time")][0]
    slept = timer.monotonic_time - Clock.t
    awake = Clock.t - start
    # the world moves on while the board sleeps
    world.server_time += int(awake + slept)
    Clock.t += slept
    return printed, slept, alarms, awake
