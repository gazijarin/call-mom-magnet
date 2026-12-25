# Mom magnet: the Call-Mom fridge magnet
# For the Elecrow CrowPanel ESP32-S3 4.2" e-paper board with CircuitPython 10 or newer.
#
# What it does
#   * Mom drifts further down the hallway the longer you go without calling her.
#   * Your phone logs each call to Adafruit IO (tap it on the NFC dial to call).
#     The magnet checks every 30 minutes (every 3 hours at night) and shows the
#     close-up of her face for 2 hours after a call.
#   * Every few minutes in the daytime she blinks (or cries, or a light flickers).
#
# Buttons
#   MENU                press: check for a call right now (do this after you hang up)
#                       hold 2 seconds: log a call by hand (when Mom called you)
#   EXIT                press: say hi (she does her idle animation)
#                       hold 3 seconds: setup mode, to change files from a browser
#   Wheel up / down     browse every screen; it goes back to normal after 30 seconds
#   Wheel press         same as MENU press
#                       hold 3 seconds: demo mode (the whole story in a few minutes)
#
# Secrets and a few options live in settings.toml.
#
# Setup mode: while settings.toml has CIRCUITPY_WIFI_SSID, CircuitPython shares the
# files over Wi-Fi (code.circuitpython.org). The magnet then stays awake, shows
# "Setup mode" and waits; press EXIT when done (or wait 15 minutes after the last
# file change). It then renames those lines to WIFI_SSID / WIFI_PASSWORD, which
# turns file sharing off so it doesn't cost battery on every wake, and restarts.

import os
import struct
import time

import alarm
import board
import digitalio
import microcontroller

import epd

# ---------------------------------------------------------------------------
# Settings you can change
# ---------------------------------------------------------------------------
PARTY_HOURS = 2            # how long the close-up stays after a call
PACE = 1.0                 # 2.0 = she drifts away twice as slowly
CHECK_EVERY_MINUTES = 30   # how often to ask Adafruit IO in the daytime
NIGHT_CHECK_EVERY_MINUTES = 180
IDLE_EVERY_MINUTES = 5     # daytime blinks; 0 turns them off (saves battery)
NIGHT_START_HOUR = 23      # no blinks between these hours, local time
NIGHT_END_HOUR = 7
LISTEN_SECONDS = 20        # after MENU, keep checking this long for the phone's log
HOLD_SECONDS = 2.0
WAKE_SECONDS = 1.4          # how long waking from deep sleep takes before the code runs
PREVIEW_SECONDS = 30
QUICK_REFRESHES_BEFORE_FULL = 100  # a full refresh now and then wipes ghosting
SETUP_MINUTES = 15
DEMO_SECONDS_PER_SCREEN = 8
REEL_CHECK_SECONDS = 2       # reel mode: how often to ask Adafruit IO for a tap
REEL_BLINK_SECONDS = 5       # reel mode: how often she blinks
REEL_START = "stage02"       # reel mode: a take starts on her neutral (content) face
REEL_SECONDS_PER_SCREEN = 6  # reel mode: she drifts one screen further this often, to the backrooms
REEL_WIPE_EVERY_LOOPS = 5    # reel mode: every 5th backrooms-to-neutral jump does one cleanup flash
SAD_STAGES = ("stage06", "stage07", "stage08", "stage09", "stage10", "stage11", "stage12", "stage13")
SAD_WHEEL = ("stage06", "stage17")   # sad mode: the wheel moves between these two
ART_DIR = "/art"
SETTINGS = "/settings.toml"


def _setting(name, default):
    value = os.getenv(name)
    return default if value is None else value


SHARING = bool(os.getenv("CIRCUITPY_WIFI_SSID"))     # setup mode: files shared over Wi-Fi
WIFI_SSID = os.getenv("WIFI_SSID") or os.getenv("CIRCUITPY_WIFI_SSID")
WIFI_PASSWORD = os.getenv("WIFI_PASSWORD") or os.getenv("CIRCUITPY_WIFI_PASSWORD")
AIO_USERNAME = os.getenv("AIO_USERNAME")
AIO_KEY = os.getenv("AIO_KEY")
AIO_FEED = os.getenv("AIO_FEED") or "mom-calls"
UTC_OFFSET_HOURS = int(_setting("UTC_OFFSET_HOURS", -5))
GRAYS = int(_setting("GRAYS", 2))
PANEL = str(_setting("PANEL", "auto"))
MODE = str(_setting("MODE", "")).strip().lower()  # setup.py --reel / --fast; nothing = normal
if MODE not in ("reel", "fast", "normal", "black", "sad"):          # older settings files
    MODE = "fast" if int(_setting("DEMO", 0)) else "reel" if int(_setting("PLUGGED", 0)) else "normal"
DEMO = MODE == "fast"
REEL = MODE == "reel"

AIO_URL = "https://io.adafruit.com/api/v2"
NOTHING = 255
BLACK_SHOWN = 254          # mem.shown in black mode

NOTE_NONE = 0
NOTE_OFFLINE = 1
NOTE_SETUP = 2
NOTE_PREVIEW = 3
NOTE_SHARING = 4


def log(*args):
    print(*args)


# ---------------------------------------------------------------------------
# Pure logic (no hardware): easy to read, easy to test
# ---------------------------------------------------------------------------
def load_screens(path=ART_DIR + "/screens.txt"):
    """[(name, from_day, idle, (x, y, w, h)), ...] in order; party first."""
    screens = []
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            p = line.split()
            screens.append((p[0], float(p[1]), p[2], (int(p[3]), int(p[4]), int(p[5]), int(p[6]))))
    return screens


def choose_screen(screens, age_seconds):
    """Index of the screen for a call that happened age_seconds ago."""
    if age_seconds < PARTY_HOURS * 3600:
        return 0
    days = age_seconds / 86400 / PACE
    best = 1
    for i in range(1, len(screens)):
        if days >= screens[i][1]:
            best = i
    return best


def iso_epoch(stamp):
    """'2026-12-21T16:12:47Z' (also with a fraction or +hh:mm) -> seconds since 1970, UTC."""
    try:
        date, _, clock = stamp.partition("T")
        y, mo, d = (int(x) for x in date.split("-"))
        clock = clock.rstrip("Z")
        offset = 0
        for sign in ("+", "-"):
            if sign in clock:
                clock, _, off = clock.partition(sign)
                oh, _, om = off.partition(":")
                offset = (int(oh) * 3600 + int(om or 0) * 60) * (1 if sign == "+" else -1)
        h, mi, sec = clock.split(":")
        y2 = y - (1 if mo <= 2 else 0)                 # days from the civil date
        era = (y2 if y2 >= 0 else y2 - 399) // 400
        yoe = y2 - era * 400
        doy = (153 * (mo + (-3 if mo > 2 else 9)) + 2) // 5 + d - 1
        doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
        days = era * 146097 + doe - 719468
        return int(days * 86400 + int(h) * 3600 + int(mi) * 60 + float(sec)) - offset
    except (ValueError, AttributeError, TypeError):
        return None


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def http_date_epoch(value):
    """'Mon, 21 Dec 2026 16:17:40 GMT' -> seconds since 1970, or None."""
    try:
        parts = value.split()
        day, month, year, clock = int(parts[1]), MONTHS.index(parts[2]) + 1, int(parts[3]), parts[4]
        return iso_epoch("%04d-%02d-%02dT%sZ" % (year, month, day, clock))
    except (ValueError, AttributeError, IndexError, TypeError):
        return None


def is_newer(remote, last):
    return remote is not None and (last is None or remote > last + 30)


def local_hour(now):
    return int(((now + UTC_OFFSET_HOURS * 3600) % 86400) // 3600)


def is_night(now):
    if now is None:
        return False
    hour = local_hour(now)
    if NIGHT_START_HOUR > NIGHT_END_HOUR:
        return hour >= NIGHT_START_HOUR or hour < NIGHT_END_HOUR
    return NIGHT_START_HOUR <= hour < NIGHT_END_HOUR


def plan_sleep(now, next_check, has_idle):
    """Seconds to sleep: until the next blink or the next check, whichever is first."""
    if MODE == "black":
        return 24 * 3600                  # nothing to do: the screen holds black with no power
    if now is None:
        return CHECK_EVERY_MINUTES * 60
    until_check = max(60, next_check - now)
    if has_idle and IDLE_EVERY_MINUTES > 0 and not is_night(now):
        return int(min(until_check, IDLE_EVERY_MINUTES * 60))
    return int(until_check)


def check_interval(now):
    return (NIGHT_CHECK_EVERY_MINUTES if is_night(now) else CHECK_EVERY_MINUTES) * 60


# ---------------------------------------------------------------------------
# Memory: sleep memory survives deep sleep; NVM survives power loss
# ---------------------------------------------------------------------------
class Memory:
    # magic, shown, note, wifi_fails, gray, panel, quick refreshes, last_now, slept, next_check
    FMT = "<BBBBBBHIII"
    MAGIC = 0x4D

    def __init__(self):
        size = struct.calcsize(self.FMT)
        values = struct.unpack(self.FMT, bytes(alarm.sleep_memory[0:size]))
        if values[0] != self.MAGIC:
            values = (self.MAGIC, NOTHING, NOTE_NONE, 0, 0, 0, 0, 0, 0, 0)
        (_, self.shown, self.note, self.wifi_fails, self.gray, self.panel,
         self.quick, self.last_now, self.slept, self.next_check) = values

    def now(self):
        """Best guess at the time while offline: last real time plus time slept."""
        return self.last_now + self.slept if self.last_now else None

    def save(self):
        raw = struct.pack(
            self.FMT, self.MAGIC, self.shown, self.note, min(self.wifi_fails, 255),
            self.gray, self.panel, min(self.quick, 65535),
            int(self.last_now) & 0xFFFFFFFF, min(int(self.slept), 0xFFFFFFFF),
            int(self.next_check) & 0xFFFFFFFF)
        alarm.sleep_memory[0:len(raw)] = raw


NVM_MAGIC = b"MOM"


def nvm_last_call():
    nvm = microcontroller.nvm
    if nvm is None:
        return None
    raw = bytes(nvm[0:7])
    if raw[0:3] != NVM_MAGIC:
        return None
    return struct.unpack("<I", raw[3:7])[0]


def nvm_save_last_call(epoch):
    if microcontroller.nvm is not None:
        microcontroller.nvm[0:7] = NVM_MAGIC + struct.pack("<I", int(epoch))


def nvm_panel():
    """The screen version found on an earlier start, if any."""
    nvm = microcontroller.nvm
    if nvm is None:
        return None
    return {1: epd.V10, 2: epd.V12}.get(nvm[7])


def nvm_save_panel(panel):
    if microcontroller.nvm is not None:
        microcontroller.nvm[7] = 1 if panel == epd.V10 else 2


# ---------------------------------------------------------------------------
# Buttons
# ---------------------------------------------------------------------------
def _pin(name, gpio):
    pin = getattr(board, name, None)
    return pin if pin is not None else getattr(microcontroller.pin, gpio)


MENU = _pin("BUTTON_MENU", "GPIO2")
EXIT = _pin("BUTTON_EXIT", "GPIO1")
WHEEL_UP = _pin("ROCKER_UP", "GPIO6")
WHEEL_DOWN = _pin("ROCKER_DOWN", "GPIO4")
WHEEL_PRESS = _pin("ROCKER_CLICK", "GPIO5")
BUTTONS = (MENU, EXIT, WHEEL_UP, WHEEL_DOWN, WHEEL_PRESS)


class Buttons:
    """Read the buttons while awake (they read LOW when pressed)."""

    def __init__(self):
        self.ios = {}
        for pin in BUTTONS:
            try:
                io = digitalio.DigitalInOut(pin)
                io.switch_to_input(pull=digitalio.Pull.UP)
                self.ios[pin] = io
            except ValueError:
                pass

    def pressed(self, pin):
        io = self.ios.get(pin)
        return io is not None and not io.value

    def held(self, pin, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if not self.pressed(pin):
                return False
            time.sleep(0.05)
        return True

    def wait_release(self, max_seconds=5):
        end = time.monotonic() + max_seconds
        while time.monotonic() < end and any(self.pressed(p) for p in BUTTONS):
            time.sleep(0.05)

    def deinit(self):
        for io in self.ios.values():
            io.deinit()
        self.ios = {}


def wake_reason():
    woke = alarm.wake_alarm
    if woke is None:
        return "boot", None
    if isinstance(woke, alarm.time.TimeAlarm):
        return "timer", None
    if isinstance(woke, alarm.pin.PinAlarm):
        return "button", woke.pin
    return "boot", None


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------
class SetupError(Exception):
    pass


def connect_wifi():
    import wifi
    if not WIFI_SSID:
        raise SetupError("Add your Wi-Fi to settings.toml")
    if not (AIO_USERNAME and AIO_KEY):
        raise SetupError("Add Adafruit IO to settings.toml")
    if wifi.radio.connected:
        return
    for attempt in range(2):
        try:
            wifi.radio.connect(WIFI_SSID, WIFI_PASSWORD or "", timeout=12)
            return
        except Exception as e:
            log("wifi attempt", attempt + 1, "failed:", e)
            time.sleep(1)
    raise RuntimeError("no wifi")


class AdafruitIO:
    def __init__(self):
        import ssl
        import socketpool
        import wifi
        import adafruit_requests
        pool = socketpool.SocketPool(wifi.radio)
        self.session = adafruit_requests.Session(pool, ssl.create_default_context())
        self.feed_url = "%s/%s/feeds/%s" % (AIO_URL, AIO_USERNAME, AIO_FEED)

    server_now = None                       # freshest time seen in any reply's Date header

    def _get(self, url, keyed=True):
        headers = {"X-AIO-Key": AIO_KEY} if keyed else {}
        response = self.session.get(url, headers=headers, timeout=15)
        try:
            stamp = http_date_epoch((getattr(response, "headers", None) or {}).get("date"))
            if stamp:
                self.server_now = max(self.server_now or 0, stamp)
            return response.status_code, response.text
        finally:
            response.close()

    def check_feed(self):
        code, _ = self._get(self.feed_url)
        if code in (401, 403):
            raise SetupError("Adafruit IO key was rejected")
        if code == 404:
            raise SetupError("No feed called %s" % AIO_FEED)
        if code != 200:
            raise RuntimeError("feed check %d" % code)

    def now(self):
        """The time now. Adafruit's clock answer can come from a cache minutes old, so this asks
        with a one-off address and also uses the Date of every reply: the latest wins."""
        code, text = self._get(AIO_URL + "/time/seconds?fresh=%d" % (int(time.monotonic() * 1000) % 1000000007),
                               keyed=False)
        best = self.server_now or 0
        if code == 200:
            try:
                best = max(best, int(float(text.strip())))
            except ValueError:
                pass
        if not best:
            raise RuntimeError("time %d" % code)
        return best

    def _epoch(self, data):
        if not isinstance(data, dict):
            return None
        stamp = data.get("created_at")           # the field that's been right on the real feed
        epoch = iso_epoch(stamp) if stamp else None
        if epoch is None and data.get("created_epoch") is not None:
            epoch = int(float(data.get("created_epoch")))
        return epoch

    def last_call(self):
        """When the newest row in the feed was made (seconds since 1970), or None."""
        import json
        self.asks = getattr(self, "asks", 0) + 1       # a new address each time: never a cached answer
        code, text = self._get(self.feed_url + "/data/last?n=%d" % self.asks)
        log("feed last:", code, (text or "")[:300].replace("\n", " "))
        if code in (401, 403):
            raise SetupError("Adafruit IO key was rejected")
        if code not in (200, 404):
            raise RuntimeError("feed %d" % code)
        epoch = None
        text = (text or "").strip()
        if code == 200 and text not in ("", "null", "{}"):
            try:
                epoch = self._epoch(json.loads(text))
            except ValueError:
                epoch = None
        if epoch is None:                       # a second way: the newest row of the list
            code, text = self._get(self.feed_url + "/data?limit=1&n=%d" % self.asks)
            log("feed list:", code, (text or "")[:160].replace("\n", " "))
            if code == 200:
                try:
                    rows = json.loads((text or "").strip() or "[]")
                    if isinstance(rows, list) and rows:
                        epoch = self._epoch(rows[0])
                except ValueError:
                    pass
        return epoch

    def log_call(self):
        response = self.session.post(self.feed_url + "/data", headers={"X-AIO-Key": AIO_KEY},
                                     json={"value": "talked"}, timeout=15)
        code = response.status_code
        response.close()
        if code not in (200, 201):
            raise RuntimeError("logging failed %d" % code)


# ---------------------------------------------------------------------------
# Pictures
# ---------------------------------------------------------------------------
FRAME = epd.FRAME_BYTES
_font = None


def _read(offset, buffers):
    with open(ART_DIR + "/screens.bin", "rb") as fh:
        fh.seek(offset)
        for buf in buffers:
            if fh.readinto(buf) != len(buf):
                raise OSError("screens.bin is too short")


SCREEN_BYTES = 6 * FRAME          # per screen in screens.bin: bw main, bw idle, 4 for 4-gray


class Picture:
    """One screen: main and idle frames (and 4-gray planes if wanted)."""

    def __init__(self, index, gray):
        self.index = index
        self.main = bytearray(FRAME)
        self.idle = bytearray(FRAME)
        self.gray = None
        if gray:
            self.gray = (bytearray(FRAME), bytearray(FRAME))
            _read(index * SCREEN_BYTES + 2 * FRAME, (self.gray[0], self.gray[1], self.main, self.idle))
        else:
            _read(index * SCREEN_BYTES, (self.main, self.idle))

    def add_note(self, text):
        """A small white label with black text, bottom left, on both frames."""
        if not text:
            return
        if self.gray is not None:              # notes are drawn on the black-and-white frames
            self.gray = None
            _read(self.index * SCREEN_BYTES, (self.main, self.idle))
        for buf in (self.main, self.idle):
            draw_text(buf, text, 8, epd.HEIGHT - 24)


def draw_text(buf, text, x, y):
    """A white label with a thin black frame and black text; x is rounded to 8 pixels."""
    global _font
    if _font is None:
        try:
            with open(ART_DIR + "/font.bin", "rb") as fh:
                _font = fh.read()
        except OSError:
            _font = b""
    row_bytes = epd.WIDTH // 8
    b0 = x // 8
    text = text[: (epd.WIDTH // 8 - b0) - 2]
    b1 = min(row_bytes, b0 + len(text) + 1)          # box: 4 px padding each side
    for yy in range(max(0, y - 3), min(epd.HEIGHT, y + 19)):
        edge = yy in (y - 3, y + 18)
        for bx in range(b0, b1):
            buf[yy * row_bytes + bx] = 0x00 if edge else 0xFF
        buf[yy * row_bytes + b0] &= 0x7F
        buf[yy * row_bytes + b1 - 1] &= 0xFE
    if not _font:
        return
    for i, ch in enumerate(text):
        code = ord(ch)
        if code < 32 or code > 126:
            code = 63
        glyph = (code - 32) * 16
        px = b0 * 8 + 4 + i * 8                       # 4 px in from the frame
        bx, shift = px // 8, px % 8
        for r in range(16):
            yy = y + r
            if yy >= epd.HEIGHT:
                break
            g = _font[glyph + r]
            base = yy * row_bytes
            if bx < row_bytes:
                buf[base + bx] &= ~(g >> shift) & 0xFF
            if shift and bx + 1 < row_bytes:
                buf[base + bx + 1] &= ~(g << (8 - shift)) & 0xFF


def show(screen, pic, mem, old=None):
    if pic.gray is not None and screen.can_gray:
        screen.show_gray(pic.gray[0], pic.gray[1])
        mem.gray = 1
    else:
        screen.show(pic.main, old)
        mem.gray = 0
    mem.quick = 0


def animate(screen, pic, idle, box, mem, times=1):
    """The idle animation: quick refreshes between the main and idle frames."""
    if box[2] <= 0 or box[3] <= 0:
        return
    for _ in range(times):
        if idle == "tear":
            screen.quick(pic.main, pic.idle, box)
            time.sleep(1.2)
            screen.quick(pic.idle, pic.main, box)
            mem.quick += 2
        elif idle == "flicker":
            for pause in (0.05, 0.4):
                screen.quick(pic.main, pic.idle, box)
                time.sleep(pause)
                screen.quick(pic.idle, pic.main, box)
            mem.quick += 4
        else:                                   # blink (and the heart pulse after a call)
            screen.quick(pic.main, pic.idle, box)
            time.sleep(0.1)
            screen.quick(pic.idle, pic.main, box)
            mem.quick += 2


NOTES = {NOTE_OFFLINE: "offline", NOTE_PREVIEW: "preview"}



# ---------------------------------------------------------------------------
# Setup mode: CircuitPython shares the files over Wi-Fi while
# CIRCUITPY_WIFI_SSID is in settings.toml
# ---------------------------------------------------------------------------
PAIRS = (("CIRCUITPY_WIFI_SSID", "WIFI_SSID"), ("CIRCUITPY_WIFI_PASSWORD", "WIFI_PASSWORD"))


def set_sharing(on):
    """Rename the Wi-Fi lines in settings.toml to turn file sharing on or off."""
    with open(SETTINGS) as fh:
        lines = fh.read().split("\n")
    keys = [ln.split("=")[0].strip() if "=" in ln and not ln.lstrip().startswith("#") else ""
            for ln in lines]
    out = []
    for line, key in zip(lines, keys):
        for shared, private in PAIRS:
            src, dst = (private, shared) if on else (shared, private)
            if key == src:
                line = None if dst in keys else dst + " " + line[line.index("="):]
                break
        if line is not None:
            out.append(line)
    if on and "CIRCUITPY_WEB_API_PASSWORD" not in keys:
        out.append('CIRCUITPY_WEB_API_PASSWORD = "mom"')
    with open(SETTINGS, "w") as fh:
        fh.write("\n".join(out).rstrip("\n") + "\n")
    log("file sharing", "on" if on else "off")


def wait_in_setup_mode(buttons):
    """Stay awake so files can be changed. Each file change restarts code.py (and this wait)."""
    log("setup mode: waiting for EXIT or %d minutes" % SETUP_MINUTES)
    end = time.monotonic() + SETUP_MINUTES * 60
    buttons.wait_release()
    while time.monotonic() < end:
        if buttons.pressed(EXIT):
            break
        time.sleep(0.1)
    buttons.wait_release()
    set_sharing(False)
    microcontroller.reset()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
TICKS_MASK = (1 << 29) - 1


def ticks_diff(later, earlier):
    return ((later - earlier) & TICKS_MASK) / 1000.0


class Presses:
    """Button presses, queued in the background so a press during a 5 s refresh isn't lost.
    Falls back to reading the buttons directly if keypad isn't there."""

    def __init__(self, buttons):
        self.buttons, self.keys = buttons, None
        try:
            import keypad
            buttons.deinit()
            self.keys = keypad.Keys(BUTTONS, value_when_pressed=False, pull=True)
            self.event = keypad.Event()
        except Exception as e:            # ImportError, or a pin in use
            log("keypad unavailable:", e)
            if not buttons.ios:
                buttons.__init__()

    def next(self):
        if self.keys is None:
            for pin in BUTTONS:
                if self.buttons.pressed(pin):
                    self.buttons.wait_release(1)
                    return pin
            return None
        while self.keys.events.get_into(self.event):
            if self.event.pressed:
                return BUTTONS[self.event.key_number]
        return None

    def next_event(self):
        """(pin, pressed, ms) for a press (pressed True) or release, or None. ms is when it
        happened, in milliseconds that wrap at 2**29: compare two with ticks_diff()."""
        if self.keys is None:
            down = getattr(self, "_down", set())
            self._down = down
            ms = int(time.monotonic() * 1000) & TICKS_MASK
            for pin in BUTTONS:
                now_down = self.buttons.pressed(pin)
                if now_down and pin not in down:
                    down.add(pin)
                    return pin, True, ms
                if not now_down and pin in down:
                    down.discard(pin)
                    return pin, False, ms
            return None
        if self.keys.events.get_into(self.event):
            ms = getattr(self.event, "timestamp", None)
            if ms is None:
                ms = int(time.monotonic() * 1000) & TICKS_MASK
            return BUTTONS[self.event.key_number], bool(self.event.pressed), ms
        return None

    def close(self):
        if self.keys is not None:
            self.keys.deinit()
            self.keys = None
            self.buttons.__init__()


def preview(screen, screens, buttons, mem, start, step):
    """Wheel browsing: step through every screen until 30 s pass with no wheel turn."""
    buttons.wait_release(1)
    presses = Presses(buttons)
    try:
        i = start
        last_turn = time.monotonic()
        while True:
            i = (i + step) % len(screens)
            name, day, idle, box = screens[i]
            log("preview:", name)
            pic = Picture(i, False)
            pic.add_note("%s  day %s" % (name, "call" if day < 0 else day))
            show(screen, pic, mem)
            animate(screen, pic, idle, box, mem)
            step = 0
            while step == 0:
                pin = presses.next()
                if pin == WHEEL_UP:
                    step = -1
                elif pin == WHEEL_DOWN:
                    step = 1
                elif pin == EXIT or time.monotonic() - last_turn > PREVIEW_SECONDS:
                    return
                else:
                    time.sleep(0.05)
            last_turn = time.monotonic()
    finally:
        presses.close()


def demo(screen, screens, buttons, mem):
    """The whole story in a few minutes: every screen with its idle animation.
    MENU or wheel press = a call (back to the close-up), wheel up/down = step, EXIT = stop."""
    log("demo mode")
    buttons.wait_release()                # let go of the 3 s hold first
    presses = Presses(buttons)
    try:
        i, shown, glass = 0, 0, None
        while True:
            name, day, idle, box = screens[i]
            log("demo:", name)
            pic = Picture(i, False)
            if glass is None or i == len(screens) - 1:
                show(screen, pic, mem)                    # full refresh on the empty hallway: cleans ghosts
            else:
                screen.quick(glass, pic.main, (0, 0, epd.WIDTH, epd.HEIGHT), scene=True)
            shown += 1
            glass = pic.main
            end = time.monotonic() + DEMO_SECONDS_PER_SCREEN
            next_idle = time.monotonic() + 1.0
            step = None
            while step is None and time.monotonic() < end:
                pin = presses.next()
                if pin == EXIT:
                    log("demo: stop")
                    return
                if pin in (MENU, WHEEL_PRESS):
                    step = "call"
                elif pin == WHEEL_UP:
                    step = -1
                elif pin == WHEEL_DOWN:
                    step = 1
                elif time.monotonic() >= next_idle:
                    animate(screen, pic, idle, box, mem, times=2 if i == 0 else 1)
                    next_idle = time.monotonic() + 3.0
                else:
                    time.sleep(0.05)
            i = 0 if step == "call" else (i + (step or 1)) % len(screens)
    finally:
        presses.close()


def open_screen(reason):
    """The screen driver, with the version this board was found to have."""
    if PANEL in (epd.V10, epd.V12):
        panel = PANEL
    else:
        panel = nvm_panel() or "auto"
    screen = epd.Screen(panel, log)
    if screen.guessed:                    # version unknown and no BUSY line to ask
        screen.sleep()
        found = epd.detect_by_release(log)
        if found:
            nvm_save_panel(found)
            log("saved screen version", found, "- restarting to draw with it")
            microcontroller.reset()
        screen = epd.Screen(epd.V10, log)  # couldn't tell: fall back to v1.0
    elif screen.panel != nvm_panel():
        nvm_save_panel(screen.panel)
    return screen


def reel_start(screens, avoid, names):
    """A random screen from names to start on (not the one she's on now)."""
    import random
    picks = [i for i, sc in enumerate(screens) if sc[0] in names and i != avoid]
    if not picks:
        picks = [i for i in range(1, len(screens)) if i != avoid] or [1]
    return random.choice(picks)


def reel_mode(reason, screens, buttons, mem, sad=False):
    """Reel mode (setup.py --reel), for filming, on USB or the battery: never sleeps.
    A take starts on her neutral face and drifts one screen further every few seconds, all the
    way to the empty backrooms, then starts again from neutral until a call comes. She blinks the whole time and asks Adafruit IO
    for a tap every 2 s: a tap, at any point, jumps straight to the happy close-up. No black
    flashes after the first picture. MENU held 2 s and let go: close-up without a tap (nothing
    is logged). EXIT: start the take again. Wheel up/down: closer/further (the drift carries on
    from there). Wheel press: one full refresh to wipe faint leftovers.
    sad=True (setup.py --sad): just sad. Starts on a random sad or teary screen and stays,
    blinking or crying; no Wi-Fi, no calls. EXIT: another sad screen. Wheel: stage06 to stage17."""
    tag = "sad" if sad else "reel"
    names_at = [sc[0] for sc in screens]
    start = names_at.index(REEL_START) if REEL_START in names_at else 1
    lo, hi = 1, len(screens) - 1
    if sad and SAD_WHEEL[0] in names_at and SAD_WHEEL[1] in names_at:
        lo, hi = names_at.index(SAD_WHEEL[0]), names_at.index(SAD_WHEEL[1])
    log(tag + " mode")
    screen = open_screen(reason)
    presses = Presses(buttons)
    want = reel_start(screens, mem.shown, SAD_STAGES) if sad else start
    next_step, loops = 0.0, 0
    shown, pic, glass, wipe = None, None, None, True     # first picture: one clean full refresh
    io, base, ready, fails = None, None, False, 0
    next_check, next_blink = 0.0, 0.0
    menu_down = None
    while True:
        event = presses.next_event()
        while event is not None:                        # buttons, timed by when they happened
            pin, down, ms = event
            if pin == MENU and down:
                menu_down = ms
            elif pin == MENU and menu_down is not None and sad:
                menu_down = None                        # sad mode: no close-ups
            elif pin == MENU and menu_down is not None:
                if ticks_diff(ms, menu_down) >= HOLD_SECONDS:
                    log("reel: close-up by hand")
                    want = 0
                else:
                    next_check = 0.0
                menu_down = None
            elif down and pin == EXIT:
                want = reel_start(screens, shown, SAD_STAGES) if sad else start
                log(tag + ": new take")
                if want == shown:
                    next_step = time.monotonic() + REEL_SECONDS_PER_SCREEN
            elif down and pin == WHEEL_UP:
                want = max(lo, min(hi, (shown or lo) - 1))
            elif down and pin == WHEEL_DOWN:
                want = min(hi, max(lo, (shown or 0) + 1))
            elif down and pin == WHEEL_PRESS:
                wipe = True
            event = presses.next_event()

        if want != shown or wipe:                       # change the picture first: it's what people see
            pic = Picture(want, False)
            if wipe or glass is None:
                show(screen, pic, mem)
            else:
                screen.quick(glass, pic.main, (0, 0, epd.WIDTH, epd.HEIGHT), scene=True)
                mem.quick += 1
            log(tag + ": screen", screens[want][0])
            shown, glass, wipe = want, pic.main, False
            mem.shown, mem.note = shown, NOTE_NONE
            next_blink = time.monotonic() + (0.2 if shown == 0 else 1.5)
            next_step = time.monotonic() + REEL_SECONDS_PER_SCREEN
            continue

        if not sad and shown != 0 and time.monotonic() >= next_step:
            if shown < len(screens) - 1:
                want = shown + 1                        # drift one screen further
            else:
                want, loops = start, loops + 1          # no call: back to neutral, round again
                wipe = loops % REEL_WIPE_EVERY_LOOPS == 0   # now and then, clean the screen here
                log("reel: loop", loops)
            continue

        if not sad and time.monotonic() >= next_check:  # ask Adafruit IO for a tap
            try:
                if io is None:
                    connect_wifi()
                    io = AdafruitIO()
                remote = io.last_call()
                if not ready:                           # calls from before she started don't count,
                    now = io.server_now or io.now()     # but a tap while she was starting up does
                    started = now - int(time.monotonic() - _started) - 5
                    ready, base = True, remote
                    if remote is not None and remote >= started:
                        base = None
                if remote is not None and (base is None or remote > base):   # any newer tap counts
                    base = remote
                    nvm_save_last_call(remote)          # normal mode will know about the call too
                    log("reel: new call at", remote)
                    want = 0
                fails = 0
            except Exception as e:
                fails += 1
                log("check failed:", e)
                if fails >= 3:
                    io = None                           # start the connection over next time
            next_check = time.monotonic() + REEL_CHECK_SECONDS * (1 if fails < 3 else 5)
            continue

        if time.monotonic() >= next_blink:
            name, day, idle, box = screens[shown]
            if idle != "none":
                animate(screen, pic, idle, box, mem, times=2 if shown == 0 else 1)
            next_blink = time.monotonic() + REEL_BLINK_SECONDS
        else:
            time.sleep(0.05)


def ack_blink(reason, screens, mem):
    """MENU: blink straight away so it's clear she heard you."""
    name, day, idle, box = screens[mem.shown]
    if idle == "none":
        return
    try:
        screen = open_screen(reason)
        try:
            animate(screen, Picture(mem.shown, False), idle, box, mem)
        finally:
            screen.sleep()
    except Exception as e:
        log("blink failed:", e)


def main(mem):
    global _buttons
    reason, pin = wake_reason()
    buttons = _buttons = Buttons()
    first_run = reason == "boot" or mem.shown == NOTHING

    if reason == "button" and pin == EXIT and not SHARING and buttons.held(EXIT, 3.0):
        set_sharing(True)                 # setup mode: restart with file sharing on
        microcontroller.reset()

    if MODE == "black":                   # setup.py --black: one solid black screen, then sleep
        if reason == "boot" or mem.shown != BLACK_SHOWN:
            screen = open_screen(reason)
            try:
                screen.show(bytearray(FRAME))         # all bits 0: black
            finally:
                screen.sleep()
            mem.shown, mem.note, mem.gray, mem.quick = BLACK_SHOWN, NOTE_NONE, 0, 0
            log("black screen")
        return None, mem, False

    if DEMO or (reason == "button" and pin == WHEEL_PRESS and buttons.held(WHEEL_PRESS, 3.0)):
        screen = open_screen(reason)
        try:
            demo(screen, load_screens(), buttons, mem)
        finally:
            screen.sleep()
        mem.shown = NOTHING               # redraw the real screen next
        if DEMO:
            return None, mem, True
        microcontroller.reset()

    try:
        screens = load_screens()
    except OSError:                       # art not copied yet
        log("no art/screens.txt yet")
        if SHARING:
            wait_in_setup_mode(buttons)
        return None, mem, False

    if REEL or MODE == "sad":
        try:
            reel_mode(reason, screens, buttons, mem, sad=MODE == "sad")   # never returns
        except Exception as e:
            log("reel mode stopped:", e)
            time.sleep(5)
            microcontroller.reset()

    menu = reason == "button" and pin in (MENU, WHEEL_PRESS)
    held = menu and pin == MENU and buttons.held(MENU, max(0.5, HOLD_SECONDS - WAKE_SECONDS))
    browse = reason == "button" and pin in (WHEEL_UP, WHEEL_DOWN)
    say_hi = reason == "button" and pin == EXIT

    if menu and mem.shown < len(screens):
        ack_blink(reason, screens, mem)       # she heard you: blink now, then check

    stored_last = nvm_last_call()
    last = stored_last
    now = mem.now()
    due = first_run or menu or now is None or now >= mem.next_check
    error = None
    celebrate = False

    if due:
        try:
            connect_wifi()
            io = AdafruitIO()
            if reason == "boot":
                io.check_feed()
            if held:
                log("logging a call by hand")
                io.log_call()
            remote = io.last_call()
            if menu and not held:
                deadline = time.monotonic() + LISTEN_SECONDS
                while not is_newer(remote, last) and time.monotonic() < deadline:
                    time.sleep(3)
                    remote = io.last_call()
            now = io.now()
            if remote is not None and remote > now:
                now = remote                      # a call can't be in the future: the clock is behind
            log("feed check: newest call", remote, "| now", now)
            if is_newer(remote, last):
                last = remote
                celebrate = now - remote < 6 * 3600
            mem.wifi_fails = 0
            mem.last_now = now
            mem.slept = 0
        except Exception as e:      # keep going: she still drifts away offline
            error = e
            mem.wifi_fails += 1
            log("check failed:", e)
        mem.next_check = (now or 0) + check_interval(now)

    if last is None and now is not None and error is None:
        last = now - PARTY_HOURS * 3600   # very first run with an empty feed: start happy
    if last is not None and last != stored_last:
        nvm_save_last_call(last)

    index = mem.shown if mem.shown < len(screens) else 1
    if now is not None and last is not None:
        index = choose_screen(screens, max(0, now - last))

    note, text = NOTE_NONE, ""
    if isinstance(error, SetupError):
        note, text = NOTE_SETUP, str(error)
    elif error is not None and (first_run or menu):
        note, text = NOTE_SETUP, "Can't reach Adafruit IO"
    elif SHARING:
        note, text = NOTE_SHARING, "Setup mode: press EXIT when done"
    elif mem.wifi_fails >= 3:
        note, text = NOTE_OFFLINE, NOTES[NOTE_OFFLINE]

    name, day, idle, box = screens[index]
    log("woke:", reason, "| last call:", last, "| now:", now, "| screen:", name)

    want_gray = GRAYS == 4 and not text and mem.panel != 2      # 4 grays: v1.0 boards only
    changed = (first_run or index != mem.shown or note != mem.note or celebrate
               or (mem.gray == 1) != want_gray)
    refresh_due = mem.quick >= QUICK_REFRESHES_BEFORE_FULL and reason == "timer"  # never on a press
    # switch scenes the no-flash way when the old picture is a plain one we can load again;
    # the now-and-then cleanup flash waits for a wake where nothing changes, never a call
    quick_ok = (changed and not first_run and mem.shown < len(screens) and mem.gray == 0
                and not want_gray and note == NOTE_NONE and mem.note == NOTE_NONE
                and (not refresh_due or index == 0 or celebrate))
    blink = idle != "none" and (changed or celebrate or say_hi or held or reason == "timer")
    if reason == "timer" and is_night(now):
        blink = False

    if changed or refresh_due or blink or browse:
        screen = open_screen(reason)
        mem.panel = 1 if screen.panel == epd.V10 else 2
        want_gray = want_gray and screen.can_gray
        try:
            pic = Picture(index, want_gray)
            pic.add_note(text)
            if changed or refresh_due:
                if quick_ok:
                    if index != mem.shown:
                        old = Picture(mem.shown, False)
                        screen.quick(old.main, pic.main, (0, 0, epd.WIDTH, epd.HEIGHT), scene=True)
                        old = None
                        mem.quick += 1
                else:
                    show(screen, pic, mem)
                mem.shown, mem.note = index, note
            if browse:
                buttons.wait_release(1)
                preview(screen, screens, buttons, mem, index, -1 if pin == WHEEL_UP else 1)
                pic = Picture(index, want_gray)
                pic.add_note(text)
                show(screen, pic, mem)
            if blink:
                animate(screen, pic, idle, box, mem, times=2 if celebrate else 1)
        finally:
            screen.sleep()

    if SHARING:
        mem.save()
        wait_in_setup_mode(buttons)
    buttons.wait_release()
    return now, mem, idle != "none"


def go_to_sleep(now, mem, has_idle):
    awake = int(time.monotonic() - _started)
    seconds = plan_sleep(now, mem.next_check, has_idle)
    if mem.last_now:
        mem.slept += seconds + awake
    mem.save()
    if _buttons is not None:
        _buttons.deinit()
    alarms = [alarm.time.TimeAlarm(monotonic_time=time.monotonic() + seconds)]
    try:
        alarms += [alarm.pin.PinAlarm(pin=p, value=False, pull=True) for p in BUTTONS]
    except Exception as e:  # still wake on the timer if the buttons can't be armed
        log("buttons can't wake:", e)
        alarms = alarms[:1]
    log("sleeping", seconds, "seconds")
    alarm.exit_and_deep_sleep_until_alarms(*alarms)


_started = time.monotonic()
_buttons = None
_mem = Memory()
_now, _has_idle = None, True
try:
    _now, _mem, _has_idle = main(_mem)
except Exception as e:      # last resort: never stay awake draining the battery
    log("unexpected error:", e)
    try:
        import traceback
        traceback.print_exception(e)
    except Exception:
        pass
go_to_sleep(_now, _mem, _has_idle)
