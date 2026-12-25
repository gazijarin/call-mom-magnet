# Driver for the CrowPanel ESP32-S3 4.2" e-paper screen (400 x 300).
#
# Elecrow ships two versions under the same name:
#   v1.0  SSD1683 controller  (BUSY is HIGH while it works)
#   v1.2  UC8276C controller  (BUSY is LOW while it works, needs GPIO41 powered too)
# The version is found automatically from the BUSY line, or set PANEL in settings.toml.
#
# Images are 15000-byte buffers: 1 bit per pixel, 1 = white, leftmost pixel in the
# highest bit, 50 bytes per row, rows top to bottom.
#
# Command sequences follow GxEPD2 by Jean-Marc Zingg (GxEPD2_420_GDEY042T81 for v1.0,
# GxEPD2_420_SE0420NQ04 for v1.2) and, for 4-gray, Adafruit's SSD1683 driver.

import time

import board
import busio
import digitalio
import microcontroller

WIDTH = 400
HEIGHT = 300
ROW = WIDTH // 8
FRAME_BYTES = WIDTH * HEIGHT // 8

V10 = "v1.0"
V12 = "v1.2"


def _pin(name, gpio):
    pin = getattr(board, name, None)
    return pin if pin is not None else getattr(microcontroller.pin, gpio)


def _output(pin, value):
    """A push-pull output, or None if the pin is already held by something else."""
    try:
        io = digitalio.DigitalInOut(pin)
    except ValueError:
        return None
    io.switch_to_output(value=value)
    return io


# --- v1.2 (UC8276C) waveforms, from GxEPD2_420_SE0420NQ04 -------------------------
_UC_FULL = (
    (0x20, 56, (0x01, 0x08, 0x00, 0x00, 0x00, 0x02, 0x00,
                0x01, 0x68, 0xA8, 0x00, 0x00, 0x01, 0x00,
                0x01, 0x14, 0x00, 0x00, 0x00, 0x01, 0x00,
                0x01, 0x12, 0x12, 0x00, 0x00, 0x01, 0x00)),
    (0x21, 42, (0x01, 0x48, 0x00, 0x00, 0x00, 0x02, 0x00,
                0x01, 0xA8, 0x68, 0x00, 0x00, 0x01, 0x00,
                0x01, 0x54, 0x00, 0x00, 0x00, 0x01, 0x00,
                0x01, 0x92, 0x92, 0x00, 0x00, 0x01, 0x00)),
    (0x22, 56, (0x01, 0x48, 0x00, 0x00, 0x00, 0x02, 0x00,
                0x01, 0xA8, 0x68, 0x00, 0x00, 0x01, 0x00,
                0x01, 0x54, 0x00, 0x00, 0x00, 0x01, 0x00,
                0x01, 0x92, 0x92, 0x00, 0x00, 0x01, 0x00)),
    (0x23, 56, (0x01, 0x88, 0x00, 0x00, 0x00, 0x02, 0x00,
                0x01, 0xA8, 0x68, 0x00, 0x00, 0x01, 0x00,
                0x01, 0x94, 0x00, 0x00, 0x00, 0x01, 0x00,
                0x01, 0x52, 0x52, 0x00, 0x00, 0x01, 0x00)),
    (0x24, 56, (0x01, 0x88, 0x00, 0x00, 0x00, 0x02, 0x00,
                0x01, 0xA8, 0x68, 0x00, 0x00, 0x01, 0x00,
                0x01, 0x94, 0x00, 0x00, 0x00, 0x01, 0x00,
                0x01, 0x52, 0x52, 0x00, 0x00, 0x01, 0x00)),
)


def _uc_part(drive, pre=0):
    """Quick-refresh waveform that drives only the pixels that change: unchanged pixels
    get no pulse at all, so nothing flickers dark. drive = 20 ms frames pushing a pixel
    to its new color; pre = optional frames pushing the other way first (none: the
    change starts at once). Over a blink, close then open, the pushes balance out."""
    tail = (0x01, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00)

    def group(first, then):                      # levels: 0x40 = to black, 0x80 = to white
        phases = [b for b in ((first + pre) if pre else 0, then + drive) if b & 0x3F]
        phases += [0] * (4 - len(phases))
        return (0x01,) + tuple(phases) + (0x01, 0x00) + tail

    still = group(0, 0)                          # same frame count, no drive
    return (
        (0x20, 56, still),                       # VCOM
        (0x21, 42, still),                       # white stays white
        (0x22, 56, group(0x80, 0x40)),           # to black
        (0x23, 56, group(0x40, 0x80)),           # to white
        (0x24, 56, still),                       # black stays black
    )


_UC_PART = _uc_part(18)    # blinks and scene changes, no black flash: the switch takes about 0.35 s
_UC_BLINK = _UC_PART       # one quick waveform, so the chip never swaps waveforms mid-run


def _frames(luts):
    """How many 20 ms frames a waveform lasts (from its VCOM table)."""
    t, n = luts[0][2], 0
    for g in range(0, len(t) - 6, 7):
        n += sum(b & 0x3F for b in t[g + 1:g + 5]) * t[g + 5]
    return n


def _timed(luts):
    """A safe fixed wait for a waveform when BUSY can't be read."""
    return _frames(luts) * 0.02 * 1.45 + 0.1


def _inv(buf):
    """Every bit flipped: the v1.2 chip (UC8276C) reads 1 as black, our pictures use 1 = white."""
    n = len(buf)
    try:                                         # one big-number XOR: fast, done in C
        return (int.from_bytes(buf, "little") ^ ((1 << (8 * n)) - 1)).to_bytes(n, "little")
    except Exception:
        out = bytearray(buf)
        for i in range(n):
            out[i] ^= 0xFF
        return out


def _busy_register(log):
    """BUSY (GPIO48) read straight from the chip's GPIO input register, because the
    built-in display holds the pin. Trusted only after it follows a real refresh."""
    try:
        import memorymap
        reg = memorymap.AddressRange(start=0x60004040, length=4)   # GPIO_IN1_REG: GPIO32-53

        def read():
            return bool(reg[0:4][2] & 0x01)                         # bit 16 = GPIO48
        read()
        return read
    except Exception as e:
        log("screen: no BUSY register:", e)
        return None


# --- v1.0 (SSD1683) 4-gray waveform, from Adafruit_CircuitPython_SSD1680 ------------
_GRAY4_LUT_HEX = (
    "010A1B0F030101" "050A010A010101" "05080302040101" "01040402000101"
    "01000000000101" "01000000000101"
    "010A1B0F030101" "054A018A010101" "05480382840101" "01848482000101"
    "01000000000101" "01000000000101"
    "010A1B8F030101" "054A018A010101" "05488382040101" "01040402000101"
    "01000000000101" "01000000000101"
    "018A1B8F030101" "054A018A010101" "05488302040101" "01040402000101"
    "01000000000101" "01000000000101"
    "018A9B8F030101" "054A018A010101" "05480342040101" "01040442000101"
    "01000000000101" "01000000000101"
    "00000000000000" "00000000000000" "020000"
)


class _RawLink:
    """Our own SPI bus and pins (works when nothing else holds them)."""

    def __init__(self):
        made = []
        self.shared_spi = False
        try:
            try:
                self.spi = busio.SPI(_pin("EPD_CLK", "GPIO12"), MOSI=_pin("EPD_MOSI", "GPIO11"))
                made.append(self.spi)
            except ValueError:
                epd_spi = getattr(board, "EPD_SPI", None)   # the board's own shared screen SPI
                if epd_spi is None:
                    raise
                self.spi = epd_spi()
                self.shared_spi = True
            while not self.spi.try_lock():
                pass
            self.spi.configure(baudrate=4000000, polarity=0, phase=0)
            pins = []
            for name, gpio in (("EPD_CS", "GPIO45"), ("EPD_DC", "GPIO46"), ("EPD_RES", "GPIO47")):
                io = digitalio.DigitalInOut(_pin(name, gpio))
                made.append(io)
                io.switch_to_output(value=True)
                pins.append(io)
            self.cs, self.dc, self.rst = pins
            self.busy = digitalio.DigitalInOut(_pin("EPD_BUSY", "GPIO48"))
            made.append(self.busy)
            self.busy.switch_to_input()
        except Exception:
            for obj in made:
                try:
                    if obj is getattr(self, "spi", None):
                        obj.unlock()
                    obj.deinit()
                except Exception:
                    pass
            if self.shared_spi:
                try:
                    self.spi.unlock()
                except Exception:
                    pass
            raise

    def reset(self):
        self.rst.value = True
        time.sleep(0.01)
        self.rst.value = False
        time.sleep(0.01)
        self.rst.value = True
        time.sleep(0.02)

    def send(self, command, data):
        self.dc.value = False
        self.cs.value = False
        self.spi.write(bytes((command,)))
        if data:
            self.dc.value = True
            self.spi.write(data)
        self.cs.value = True

    def busy_value(self):
        return self.busy.value

    def close(self):
        try:
            self.spi.unlock()
        except Exception:
            pass
        for io in ((self.cs, self.dc, self.rst, self.busy) if self.shared_spi
                   else (self.spi, self.cs, self.dc, self.rst, self.busy)):
            try:
                io.deinit()
            except Exception:
                pass


class _BusLink:
    """CircuitPython's own screen bus (when it won't hand the pins back)."""

    def __init__(self, bus, display=None):
        self.bus = bus
        self.display = display
        self.bus.reset()                         # fails here if the bus is no longer usable
        try:
            self.busy = digitalio.DigitalInOut(_pin("EPD_BUSY", "GPIO48"))
            self.busy.switch_to_input()
        except Exception:
            self.busy = None                     # no BUSY line: fixed waits instead

    def reset(self):
        self.bus.reset()
        time.sleep(0.02)

    def send(self, command, data):
        self.bus.send(command, data if data else b"")

    def busy_value(self):
        return None if self.busy is None else self.busy.value

    def close(self):
        if self.busy is not None:
            self.busy.deinit()


def _open_link(log):
    """Get control of the screen, whichever way this CircuitPython version allows.
    boot.py releases the built-in display, so the first try normally works."""
    try:
        link = _RawLink()
        return link, "board.EPD_SPI" if link.shared_spi else "own pins"
    except ValueError as e:
        log("screen: pins held (%s)" % e)
    display = getattr(board, "DISPLAY", None)
    try:
        bus = getattr(display, "bus", None) if display is not None else None
    except Exception:                            # already released (boot.py)
        display, bus = None, None
    if bus is not None and hasattr(bus, "send"):
        try:
            try:
                import displayio
                display.root_group = displayio.Group()   # stop CircuitPython drawing its console
            except Exception:
                pass
            return _BusLink(bus, display), "built-in display bus"
        except Exception as e:
            log("screen: built-in bus unusable:", e)
    for release in ("deinit", "release_displays"):
        try:
            if release == "deinit" and display is not None:
                display.deinit()
            elif release == "release_displays":
                import displayio
                displayio.release_displays()
        except Exception as e:
            log("screen: %s:" % release, e)
        try:
            return _RawLink(), "own pins after " + release
        except ValueError as e:
            log("screen: still held (%s)" % e)
    report = []
    for gpio in ("GPIO11", "GPIO12", "GPIO45", "GPIO46", "GPIO47", "GPIO48"):
        try:
            io = digitalio.DigitalInOut(getattr(microcontroller.pin, gpio))
            io.deinit()
            report.append(gpio + " free")
        except Exception as e:
            report.append("%s %s" % (gpio, e))
    log("screen: pin report:", ", ".join(report))
    raise RuntimeError("can't get the screen's pins")


class Screen:
    def __init__(self, panel="auto", log=print):
        self.log = log
        # Power: GPIO7 feeds the screen; v1.2 boards also need GPIO41 (the red LED line).
        self._rails = [_output(_pin("LED", "GPIO41"), True),
                       _output(_pin("EPD_ENABLE", "GPIO7"), True)]
        time.sleep(0.1)
        self.link, how = _open_link(log)
        self.link.reset()
        has_busy = self.link.busy_value() is not None
        if panel in (V10, V12):
            self.panel = panel
        elif has_busy:
            self.panel = self._detect()
        else:
            self.panel = V10                     # can't tell without BUSY: see detect_by_release()
        self.guessed = panel not in (V10, V12) and not has_busy
        self.mode = None                 # None, "full", "part" or "gray": how the chip is set up
        self.luts = None                 # v1.2: the waveform loaded now
        self.timeouts = 0
        self._busy_reg = None            # v1.2 without a BUSY line: read GPIO48 another way
        self._busy_ok = None             # None = not checked yet, True = follows refreshes
        if not has_busy and self.panel == V12:
            self._busy_reg = _busy_register(log)
        log("screen:", self.panel, "| via", how, "| busy line" if has_busy else "| no busy line")

    # ---------------------------------------------------------------- low level
    def _reset(self):
        self.link.reset()

    def _detect(self):
        # After a reset both chips go idle within a few milliseconds.
        # Idle BUSY is LOW on the SSD1683 (v1.0) and HIGH on the UC8276C (v1.2).
        time.sleep(0.2)
        return V12 if self.link.busy_value() else V10

    def _cmd(self, command, data=None):
        self.link.send(command, data)

    def _wait(self, seconds, what, timed=None):
        if self.link.busy_value() is None:       # no BUSY line from the bus
            refresh = timed is not None              # refreshes pass their own fixed time
            if timed is None:
                if seconds >= 10:
                    timed = 5.0                      # full refresh
                elif seconds >= 3:
                    timed = 1.7 if self.panel == V12 else 1.2   # quick refresh
                else:
                    timed = min(seconds, 1.0)
            if self._busy_reg is not None and refresh:       # refreshes: watch the register
                timed = self._wait_register(seconds, what, timed)
            if timed > 0:
                time.sleep(timed)
            return True
        busy_level = self.panel == V10    # SSD1683: HIGH means busy. UC8276C: LOW means busy.
        start = time.monotonic()
        while self.link.busy_value() == busy_level:
            if time.monotonic() - start > seconds:
                self.timeouts += 1
                self.log("screen: %s took too long" % what)
                return False
            time.sleep(0.005)
        return True

    def _wait_register(self, seconds, what, timed):
        """Wait for a v1.2 refresh by watching GPIO48 in the GPIO register.
        Returns how much of the fixed wait is still needed (0 = done)."""
        start = time.monotonic()
        saw_busy = False
        while True:
            busy = not self._busy_reg()              # UC8276C: LOW = busy
            took = time.monotonic() - start
            if busy:
                saw_busy = True
                if took > seconds:
                    self.log("screen: %s took too long - back to fixed waits" % what)
                    self._busy_reg = None
                    self.timeouts += 1
                    return 0
            elif saw_busy:
                if self._busy_ok is None:
                    self.log("screen: BUSY register works (%s took %.2f s)" % (what, took))
                self._busy_ok = True
                return 0
            elif took > 0.1:                         # never went busy: can't trust it
                self.log("screen: BUSY register shows nothing - fixed waits")
                self._busy_reg = None
                return max(0.0, timed - took)
            time.sleep(0.002)

    # ---------------------------------------------------------------- v1.0 (SSD1683)
    def _ssd_area(self, x, y, w, h):
        self._cmd(0x11, b"\x03")                                   # x then y, both increasing
        self._cmd(0x44, bytes((x // 8, (x + w - 1) // 8)))
        y1 = y + h - 1
        self._cmd(0x45, bytes((y & 0xFF, y >> 8, y1 & 0xFF, y1 >> 8)))
        self._cmd(0x4E, bytes((x // 8,)))
        self._cmd(0x4F, bytes((y & 0xFF, y >> 8)))

    def _ssd_init_bw(self):
        if self.mode is not None:
            self._reset()
        self._wait(1, "reset")
        self._cmd(0x12)                                            # software reset
        time.sleep(0.01)
        self._wait(1, "software reset")
        self._cmd(0x01, b"\x2B\x01\x00")                           # 300 gate lines
        self._cmd(0x3C, b"\x01")                                   # border
        self._cmd(0x18, b"\x80")                                   # internal temperature sensor
        self._ssd_area(0, 0, WIDTH, HEIGHT)
        self.mode = "full"

    def _ssd_write(self, ram, image):
        self._ssd_area(0, 0, WIDTH, HEIGHT)
        self._cmd(ram, image)

    def _ssd_full(self, image):
        if self.mode != "full" and self.mode != "part":
            self._ssd_init_bw()
        self._ssd_write(0x26, image)                               # "previous" (for later idle refreshes)
        self._ssd_write(0x24, image)                               # new picture
        self._cmd(0x21, b"\x40\x00")                               # full refresh ignores "previous"
        self._cmd(0x22, b"\xF7")
        self._cmd(0x20)
        self._wait(12, "full refresh")
        self.mode = "part"

    def _ssd_partial(self, old, new, box):
        if self.mode != "full" and self.mode != "part":
            self._ssd_init_bw()
        self._ssd_write(0x26, old)
        self._ssd_write(0x24, new)
        x, y, w, h = box
        self._ssd_area(x, y, w, h)                                 # only this window is refreshed
        self._cmd(0x21, b"\x00\x00")
        self._cmd(0x22, b"\xFC")                                   # quick refresh, changed pixels only
        self._cmd(0x20)
        self._wait(4, "quick refresh")
        self.mode = "part"

    def _ssd_gray(self, plane_26, plane_24):
        self._reset()
        time.sleep(0.2)
        self._wait(1, "reset")
        self._cmd(0x12)
        time.sleep(0.2)
        self._wait(1, "software reset")
        self._cmd(0x0C, b"\x8B\x9C\xA4\x0F")                       # booster soft start
        self._cmd(0x11, b"\x03")
        self._cmd(0x3C, b"\x03")
        self._cmd(0x21, b"\x00\x00")
        self._cmd(0x3F, b"\x07")
        self._cmd(0x03, b"\x17")                                   # gate voltage
        self._cmd(0x04, b"\x41\xA8\x32")                           # source voltages
        self._cmd(0x2C, b"\x30")                                   # VCOM
        self._cmd(0x01, b"\x2B\x01\x00")
        self._cmd(0x32, bytes.fromhex(_GRAY4_LUT_HEX))             # 4-gray waveform
        self._ssd_write(0x26, plane_26)
        self._ssd_write(0x24, plane_24)
        self._cmd(0x22, b"\xCF")
        self._cmd(0x20)
        self._wait(12, "4-gray refresh")
        self.mode = "gray"                                         # the next quick refresh re-inits

    # ---------------------------------------------------------------- v1.2 (UC8276C)
    def _uc_init(self, luts, border):
        if self.mode is not None:
            self._reset()
        self._wait(1, "reset")
        self._cmd(0x00, b"\x3F\xCA")                               # panel setting, waveform from registers
        self._cmd(0x01, b"\x03\x10\x3F\x3F\x03")                   # power setting
        self._cmd(0x06, b"\xE7\xE7\x3D")                           # booster soft start
        self._cmd(0x60, b"\x22")
        self._cmd(0x82, b"\x00")
        self._cmd(0x30, b"\x09")                                   # 50 Hz
        self._cmd(0xE3, b"\x88")
        self._cmd(0x61, b"\x01\x90\x01\x2C")                       # 400 x 300
        self._uc_luts(luts, border)
        self._cmd(0x04)                                            # power on
        self._wait(1, "power on")

    def _uc_luts(self, luts, border):
        """Load a waveform (part of the setup after a reset)."""
        self._cmd(0x50, border)
        for command, size, table in luts:
            data = bytearray(size)
            data[0:len(table)] = bytes(table)
            self._cmd(command, data)
        self.luts = luts

    def _uc_use(self, luts, border):
        if self.mode in (None, "gray") or self.luts is not luts:
            self._uc_init(luts, border)          # reset + setup: the way that drew cleanly on the board

    def _uc_full(self, old, image):
        self._uc_use(_UC_FULL, b"\xB7")
        self.mode = "full"
        self._cmd(0x10, _inv(old))                                 # what the screen shows now
        self._cmd(0x13, _inv(image))                               # new picture
        self._cmd(0x12)
        self._wait(15, "full refresh", _timed(_UC_FULL))

    def _uc_partial(self, old, new, box, luts):
        self._uc_use(luts, b"\x37")
        self.mode = "part"
        self._cmd(0x10, _inv(old))                                 # what the screen shows now
        self._cmd(0x13, _inv(new))                                 # only pixels that differ get driven
        self._cmd(0x12)
        self._wait(4, "quick refresh", _timed(luts))

    # ---------------------------------------------------------------- public
    @property
    def can_gray(self):
        return self.panel == V10

    def show(self, image, old=None):
        """Full refresh: the whole screen flashes and settles on image."""
        if self.panel == V10:
            self._ssd_full(image)
        else:
            self._uc_full(old if old is not None else image, image)

    def show_gray(self, plane_26, plane_24):
        """Full refresh in 4 grays (v1.0 boards only)."""
        self._ssd_gray(plane_26, plane_24)

    def quick(self, old, new, box, scene=False):
        """Quick refresh: only pixels that differ between old and new change.
        scene=True: a big change (a new picture), so use the cleaner, slower waveform."""
        x, y, w, h = box
        if w <= 0 or h <= 0:
            return
        if self.panel == V10:
            self._ssd_partial(old, new, box)
        else:
            self._uc_partial(old, new, box, _UC_PART if scene else _UC_BLINK)

    def sleep(self):
        """Put the chip to sleep and cut its power. The picture stays on the screen."""
        try:
            if self.mode is not None:
                if self.panel == V10:
                    self._cmd(0x10, b"\x01")                       # deep sleep
                else:
                    self._cmd(0x02)                                # power off
                    self._wait(1, "power off")
                    self._cmd(0x07, b"\xA5")                       # deep sleep
                time.sleep(0.05)
        finally:
            self.link.close()
            for io in self._rails:
                if io is not None:
                    io.value = False
                    io.deinit()


def detect_by_release(log=print):
    """Read the BUSY line once by letting go of CircuitPython's built-in display.
    Afterwards the screen can't be driven until the board restarts, so call this,
    save the answer, and restart."""
    rail = _output(_pin("LED", "GPIO41"), True)            # v1.2 screens need this power line
    time.sleep(0.2)
    display = getattr(board, "DISPLAY", None)
    try:
        if display is not None:
            display.deinit()
    except Exception as e:
        log("screen: display.deinit:", e)
    try:
        busy = digitalio.DigitalInOut(_pin("EPD_BUSY", "GPIO48"))
        busy.switch_to_input()
        rst = _output(_pin("EPD_RES", "GPIO47"), True)
        if rst is not None:
            time.sleep(0.01)
            rst.value = False
            time.sleep(0.01)
            rst.value = True
        time.sleep(0.3)
        found = V12 if busy.value else V10
        busy.deinit()
        if rst is not None:
            rst.deinit()
        log("screen: detected", found)
        return found
    except Exception as e:
        log("screen: can't read BUSY:", e)
        return None
    finally:
        if rail is not None:
            rail.value = False
            rail.deinit()
