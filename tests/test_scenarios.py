"""Scenarios for the magnet, run against both board versions.

    python3 tests/test_scenarios.py
"""
import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as Hn
from harness import Clock, World, run

ART = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "art")
FAILS = []


def expect(cond, msg):
    if not cond:
        FAILS.append(msg)
        print("   FAIL:", msg)


def picture(name, gray=False):
    return np.asarray(Image.open("%s/%s/%s.png" % (ART, "gray" if gray else "bw", name)))


def glass_is(world, name, gray=False, note=False):
    want = picture(name, gray)
    got = world.panel.pixels
    if note:                                  # ignore the note strip at the bottom
        want, got = want[:270], got[:270]
    return (want == got).mean()


def check_glass(world, name, gray=False, note=False, label=""):
    match = glass_is(world, name, gray, note)
    expect(match == 1.0, "%s glass should be %s (match %.4f)" % (label, name, match))


def screen_of(printed):
    for line in printed:
        if line.startswith("woke:"):
            return line.split("screen: ")[1]
    return None


def scenario(title):
    print("\n==", title)


def days_pass(world, days, version_note=""):
    """Timer wake-ups until `days` have gone by. Returns the screens seen in order."""
    end = world.server_time + days * 86400
    seen, blinks_day, blinks_night, wakes = [], 0, 0, 0
    while world.server_time < end:
        quick_before = world.panel.quick
        hour = int(((world.server_time - 5 * 3600) % 86400) // 3600)
        printed, slept, alarms, awake = run(world, "timer")
        world.awake_total = getattr(world, "awake_total", 0) + awake
        world.checks = getattr(world, "checks", 0) + any("woke:" in l for l in printed) * 0
        wakes += 1
        s = screen_of(printed)
        if not seen or seen[-1] != s:
            seen.append(s)
        if world.panel.quick - quick_before >= 2:     # a blink is 2+; a no-flash scene change is 1
            if 7 <= hour < 23:
                blinks_day += 1
            else:
                blinks_night += 1
        expect(awake < 60, "a timer wake should be short (%.0f s)" % awake)
    return seen, wakes, blinks_day, blinks_night


def main_scenarios(version, cp11=False, singleton=False, busy_reg=False):
    print("\n################ board", version, "(pins held by the built-in display)" if cp11 else "",
          "(screen SPI is the board's shared object)" if singleton else "",
          "(BUSY register: %s)" % busy_reg if cp11 else "")
    w = World(version)
    w.cp11 = cp11
    w.spi_singleton = singleton
    w.busy_reg = busy_reg

    if cp11:
        scenario("very first start: no BUSY line, so it finds the screen version and restarts")
        printed, slept, alarms, awake = run(w, "boot")
        expect(alarms is None, "restarts after detecting")
        expect(any(("detected " + version) in l for l in printed), "detected %s: %s" % (version, [l for l in printed if "screen" in l]))
        expect(w.nvm[7] == (1 if version == "v1.0" else 2), "version saved in NVM")
        w.errors.clear()
    scenario("first boot, empty feed: happy Day 0 screen, no celebration")
    printed, slept, alarms, awake = run(w, "boot")
    expect(screen_of(printed) == "stage00", "first boot shows stage00, got %s" % screen_of(printed))
    expect(any(l.startswith("screen: " + version) for l in printed), "detected the right board version: %s" % [l for l in printed if l.startswith("screen")])
    check_glass(w, "stage00", label="first boot")
    expect(w.panel.full == 1, "one full refresh on first boot")
    expect(len(alarms) == 6, "timer + 5 buttons armed for sleep")
    expect(abs(slept - 300) < 0.01, "daytime: next wake for a blink in 5 minutes, got %s" % slept)
    expect(not w.errors, "no screen errors: %s" % w.errors[:3])

    scenario("12 days with no call: she drifts away, blinks by day, sleeps at night")
    seen, wakes, bd, bn = days_pass(w, 12)
    print("   screens:", " ".join(seen))
    print("   wakes: %d, daytime animations: %d, night animations: %d" % (wakes, bd, bn))
    want = ["stage00"] + ["stage%02d" % i for i in range(1, 19)]
    expect(seen[-1] == "stage18", "after 12 days she's gone (stage18)")
    expect([s for s in want if s in seen] == [s for s in seen if s in want], "stages in order")
    expect(len(set(seen)) >= 17, "most stages appear (%d)" % len(set(seen)))
    expect(bn == 0, "no animations at night")
    expect(bd > 100, "plenty of daytime blinks")
    check_glass(w, "stage18", label="day 12")
    expect(not w.errors, "no screen errors: %s" % w.errors[:3])
    print("   awake on average %.1f s per wake (simulated)" % (w.awake_total / wakes))
    print("   full refreshes: %d, quick refreshes: %d" % (w.panel.full, w.panel.quick))

    scenario("phone logs a call; the next check finds it: close-up + heart pulse")
    w.feed.append(w.server_time - 60)
    found = None
    for _ in range(12):
        printed, slept, alarms, awake = run(w, "timer")
        if screen_of(printed) == "party":
            found = printed
            break
    expect(found is not None, "party screen within 30 minutes of the call")
    check_glass(w, "party", label="after the call")

    scenario("2 hours later: back to happy Day 0")
    for _ in range(30):
        printed, slept, alarms, awake = run(w, "timer")
        if screen_of(printed) == "stage00":
            break
    expect(screen_of(printed) == "stage00", "stage00 after the party hours")
    check_glass(w, "stage00", label="after party")

    scenario("press MENU right after a call: the magnet waits for the phone's log")
    w.server_time += 3 * 86400
    Clock.t += 3 * 86400
    run(w, "timer")
    w.pending_post_at = (Clock.t + 6, 0)            # the phone's log lands 6 seconds later
    w.buttons = [(Clock.t, Clock.t + 0.3, "GPIO2")]
    printed, slept, alarms, awake = run(w, "BUTTON_MENU")
    expect(screen_of(printed) == "party", "MENU press catches the call, got %s" % screen_of(printed))
    check_glass(w, "party", label="menu press")

    scenario("hold MENU 2 s: log a call by hand (Mom called you)")
    w.server_time += 4 * 86400
    Clock.t += 4 * 86400
    run(w, "timer")
    posts = len([e for e in w.log if e[0] == "POST"])
    w.buttons = [(Clock.t, Clock.t + 3, "GPIO2")]
    printed, slept, alarms, awake = run(w, "BUTTON_MENU")
    expect(any(e[0] == "POST" for e in w.log), "hold logs a call")
    expect(screen_of(printed) == "party", "hold shows the close-up")

    scenario("EXIT: say hi (idle animation, no full refresh)")
    full, quick = w.panel.full, w.panel.quick
    w.buttons = [(Clock.t, Clock.t + 0.2, "GPIO1")]
    printed, slept, alarms, awake = run(w, "BUTTON_EXIT")
    expect(w.panel.full == full and w.panel.quick > quick, "EXIT animates with quick refreshes only")
    check_glass(w, "party", label="after say hi")

    scenario("wheel down: browse screens, then back to the real one")
    t = Clock.t
    w.buttons = [(t, t + 0.2, "GPIO4"), (t + 12, t + 12.2, "GPIO4"), (t + 24, t + 24.2, "GPIO6")]
    full = w.panel.full
    printed, slept, alarms, awake = run(w, "ROCKER_DOWN")
    shown = [l.split(": ")[1] for l in printed if l.startswith("preview:")]
    print("   preview showed:", shown)
    expect(shown[:3] == ["stage00", "stage01", "stage00"], "wheel steps through screens")
    check_glass(w, "party", label="after preview")
    expect(not w.errors, "no screen errors: %s" % w.errors[:3])

    scenario("Wi-Fi down for a day: she keeps drifting on her own clock, 'offline' note")
    w.wifi_ok = False
    w.server_time += 3 * 3600
    Clock.t += 3 * 3600
    seen, wakes, bd, bn = days_pass(w, 1.2)
    print("   screens:", " ".join(seen))
    expect(seen[-1] in ("stage02", "stage03"), "offline time estimate keeps her moving (%s)" % seen[-1])
    expect(glass_is(w, seen[-1], note=True) == 1.0, "picture intact above the note")
    expect((w.panel.pixels[275:300, :80] == 0).any(), "note drawn at the bottom left")
    w.wifi_ok = True
    printed, slept, alarms, awake = run(w, "BUTTON_MENU")
    check_glass(w, screen_of(printed), label="back online")

    expect(not w.errors, "no screen errors at the end: %s" % w.errors[:3])
    return w


def other_scenarios():
    scenario("no Wi-Fi settings: Day 0 picture with a setup note")
    w = World("v1.0")
    printed, slept, alarms, awake = run(w, "boot", env={"WIFI_SSID": None})
    expect(any("check failed" in l for l in printed), "reports the setup problem")
    expect(glass_is(w, "stage00", note=True) == 1.0, "stage00 above the note")
    expect((w.panel.pixels[275:300, :300] == 0).sum() > 200, "setup note is drawn")

    scenario("4 grays on a v1.0 board: gray picture, blinks keep the grays")
    w = World("v1.0")
    run(w, "boot", env={"GRAYS": 4})
    check_glass(w, "stage00", gray=True, label="4-gray boot")
    for _ in range(5):
        run(w, "timer", env={"GRAYS": 4})
    check_glass(w, "stage00", gray=True, label="4-gray after blinks")
    expect(w.panel.gray == 1, "no extra 4-gray refreshes for blinks (%d)" % w.panel.gray)
    expect(not w.errors, "no screen errors: %s" % w.errors[:3])

    scenario("4 grays asked for on a v1.2 board: falls back to black and white, no refresh loop")
    w = World("v1.2")
    run(w, "boot", env={"GRAYS": 4})
    full = w.panel.full
    for _ in range(5):
        run(w, "timer", env={"GRAYS": 4})
    check_glass(w, "stage00", label="v1.2 gray fallback")
    expect(w.panel.full == full, "no full refresh on every wake (%d -> %d)" % (full, w.panel.full))
    expect(not w.errors, "no screen errors: %s" % w.errors[:3])

    scenario("forced PANEL setting")
    w = World("v1.2")
    printed, *_ = run(w, "boot", env={"PANEL": "v1.2"})
    expect(any(l.startswith("screen: v1.2") for l in printed), "PANEL = v1.2 is used")
    check_glass(w, "stage00", label="forced v1.2")

    scenario("night: long sleeps, no blinks")
    w = World("v1.0")
    w.server_time = 1_765_800_000 + 17 * 3600      # midnight in New York
    printed, slept, *_ = run(w, "boot")
    printed, slept, *_ = run(w, "timer")
    expect(slept >= 3 * 3600 - 120, "sleeps ~3 hours at night, got %.0f" % slept)



def setup_mode_scenarios():
    scenario("fresh install: settings.toml has CIRCUITPY_WIFI_* from the installer")
    w = World("v1.0")
    w.settings = {"CIRCUITPY_WIFI_SSID": "home", "CIRCUITPY_WIFI_PASSWORD": "pw",
                  "CIRCUITPY_WEB_API_PASSWORD": "mom", "AIO_USERNAME": "me", "AIO_KEY": "k"}
    t = Clock.t
    w.buttons = [(t + 120, t + 120.3, "GPIO1")]          # EXIT after 2 minutes
    printed, slept, alarms, awake = run(w, "boot")
    expect(alarms is None, "setup mode ends with a restart, not a sleep")
    expect(any("setup mode" in l for l in printed), "setup mode announced")
    expect(110 < awake < 200, "stayed awake until EXIT (%.0f s)" % awake)
    expect(glass_is(w, "stage00", note=True) == 1.0, "Day 0 picture with the setup note")
    expect("CIRCUITPY_WIFI_SSID" not in w.settings and w.settings.get("WIFI_SSID") == "home",
           "file sharing turned off: %s" % w.settings)
    expect(w.settings.get("WIFI_PASSWORD") == "pw", "password kept")
    printed, slept, alarms, awake = run(w, "boot")      # the restart
    expect(alarms is not None and abs(slept - 300) < 0.01, "normal life after setup")
    check_glass(w, "stage00", label="after setup")

    scenario("no EXIT press: setup mode ends by itself after 15 minutes")
    w.settings["CIRCUITPY_WIFI_SSID"] = w.settings.pop("WIFI_SSID")
    w.settings["CIRCUITPY_WIFI_PASSWORD"] = w.settings.pop("WIFI_PASSWORD")
    printed, slept, alarms, awake = run(w, "boot")
    expect(alarms is None and 15 * 60 <= awake < 16 * 60, "15 minutes (%.0f s)" % awake)
    expect("WIFI_SSID" in w.settings and "CIRCUITPY_WIFI_SSID" not in w.settings, "sharing off")

    scenario("hold EXIT 3 s from sleep: file sharing back on, restart into setup mode")
    run(w, "boot")
    t = Clock.t
    w.buttons = [(t, t + 4, "GPIO1")]
    printed, slept, alarms, awake = run(w, "BUTTON_EXIT")
    expect(alarms is None, "restarted")
    expect(w.settings.get("CIRCUITPY_WIFI_SSID") == "home" and "WIFI_SSID" not in w.settings,
           "sharing on: %s" % w.settings)
    expect(w.settings.get("CIRCUITPY_WEB_API_PASSWORD") == "mom", "web password present")

    scenario("code.py copied before the art: waits in setup mode, no crash")
    w2 = World("v1.0")
    w2.settings = {"CIRCUITPY_WIFI_SSID": "home", "CIRCUITPY_WIFI_PASSWORD": "pw"}
    art = os.path.join(Hn.CP, "art", "screens.txt")
    os.rename(art, art + ".hidden")
    try:
        printed, slept, alarms, awake = run(w2, "boot")
    finally:
        os.rename(art + ".hidden", art)
    expect(alarms is None and awake >= 15 * 60, "waited for files instead of sleeping")
    expect(not w2.errors, "no screen errors: %s" % w2.errors[:3])
    expect(not w.errors, "no screen errors: %s" % w.errors[:3])


def demo_scenarios():
    for cp11, reg in ((False, False), (True, False), (True, True), (True, "dead")):
        scenario("demo mode: hold the wheel press 3 s%s" % (" (CircuitPython 11 board, BUSY register: %s)" % reg if cp11 else ""))
        w = World("v1.2"); w.cp11 = cp11; w.busy_reg = reg
        run(w, "boot")
        if cp11:
            run(w, "boot")                       # after the one-time detection restart
        t = Clock.t
        w.buttons = [(t, t + 3.5, "GPIO5"), (t + 70, t + 70.2, "GPIO2"), (t + 105, t + 105.3, "GPIO1")]
        full, quick = w.panel.full, w.panel.quick
        w.panel.quick_frames = []
        printed, slept, alarms, awake = run(w, "ROCKER_CLICK")
        shown = [l.split(": ")[1] for l in printed if l.startswith("demo:")]
        print("   demo showed:", " ".join(shown))
        fulls, quicks = w.panel.full - full, w.panel.quick - quick
        frames = w.panel.quick_frames
        print("   full refreshes: %d, quick: %d (scene changes %d, blinks %d)"
              % (fulls, quicks, frames.count(19), 0))
        expect(shown[:3] == ["party", "stage00", "stage01"], "demo plays the story in order")
        expect("party" in shown[3:], "MENU in demo jumps back to the close-up")
        expect(alarms is None, "EXIT ends the demo with a restart")
        screens = len(shown) - 1
        expect(fulls <= screens // 20 + 2, "only one full flash per loop (%d full for %d screens)" % (fulls, screens))
        expect(set(frames) == {19}, "every quick change uses the fast no-flash waveform: %s" % sorted(set(frames)))
        expect(len(frames) >= 3 * screens - 2, "scene changes and blinks are all quick (%d)" % len(frames))
        expect(not w.errors, "no screen errors: %s" % w.errors[:3])
        if reg is True:
            expect(any("BUSY register works" in l for l in printed), "BUSY register used")
        if reg == "dead":
            expect(any("shows nothing" in l for l in printed), "a dead register falls back to fixed waits")
        printed, slept, alarms, awake = run(w, "boot")
        check_glass(w, "stage00", note=True, label="after demo")

    scenario("a blink: how long the eyes stay shut")
    for reg in (False, True):
        w = World("v1.2"); w.cp11 = True; w.busy_reg = reg
        run(w, "boot"); run(w, "boot")
        start = Clock.t
        printed, slept, alarms, awake = run(w, "timer")
        print("   BUSY register %-5s: a blink wake lasts %.1f s" % (reg, awake))
        expect(not w.errors, "no screen errors: %s" % w.errors[:3])

def aio_style_scenarios():
    """However Adafruit IO words its answer, a call logged by MENU (held) shows the close-up."""
    for style in ("epoch", "created_at", "list_only", "real"):
        scenario("Adafruit IO answers with %s: hold MENU logs a call and she celebrates" % style)
        w = World("v1.2"); w.cp11 = True; w.aio_style = style
        w.stale_clock = 290 if style == "real" else 0
        run(w, "boot"); run(w, "boot")
        w.feed = []
        Clock.t += 3600; w.server_time += 3600
        t = Clock.t
        w.buttons = [(t, t + 2.4, "GPIO2")]                 # a 2.4 s hold, counted from the press
        printed, slept, alarms, awake = run(w, "BUTTON_MENU")
        print("   " + " / ".join(l for l in printed if l.startswith(("woke", "logging", "feed"))))
        if style == "real":
            wl = [l for l in printed if l.startswith("woke")][0]
            expect(str(w.feed[-1]) in wl, "the fresh call time is used, not the stale one: " + wl)
        expect(any("logging a call by hand" in l for l in printed), "a 2.4 s hold counts as a hold")
        expect(screen_of(printed) == "party", "she shows the close-up (got %s)" % screen_of(printed))
        expect(not w.errors, "no screen errors: %s" % w.errors[:3])
    scenario("a short MENU press blinks at once, then checks")
    w = World("v1.2"); w.cp11 = True
    run(w, "boot"); run(w, "boot")
    q = w.panel.quick
    t = Clock.t
    w.buttons = [(t, t + 0.3, "GPIO2")]
    printed, slept, alarms, awake = run(w, "BUTTON_MENU")
    expect(not any("logging" in l for l in printed), "a short press doesn't log a call")
    expect(w.panel.quick - q >= 2, "she blinks (quick refreshes: %d)" % (w.panel.quick - q))


def reel_scenarios():
    """Reel mode: starts far away at random, never sleeps, blinks, a tap shows the close-up
    without a black flash."""
    far = ("stage07", "stage09", "stage10", "stage11", "stage12", "stage13")

    scenario("reel mode: a tap on the sticker, then a new take")
    w = World("v1.2"); w.cp11 = True
    run(w, "boot"); run(w, "boot")                    # set up as normal first
    w.feed.append(w.server_time - 600)                # a real call 10 minutes ago: must not count
    t = Clock.t
    w.pending_post_at = (t + 20, 0)                   # the phone logs a call 20 s in
    w.buttons = [(t + 45, t + 45.2, "GPIO1"),         # EXIT: new take
                 (t + 60, t + 63, "GPIO2"),           # MENU held 3 s: close-up by hand
                 (t + 75, t + 75.2, "GPIO1")]         # EXIT again
    feed_len = len(w.feed) + 1
    q, f = w.panel.quick, w.panel.full
    Clock.stop_at = t + 90
    printed, slept, alarms, awake = run(w, "boot", env={"MODE": "reel"})
    screens = [l.split()[-1] for l in printed if l.startswith("reel: screen")]
    for l in printed:
        if l.startswith(("reel", "check failed")):
            print("   " + l)
    expect(alarms == "stopped", "she never goes to sleep")
    expect(screens and screens[0] in far, "she starts far away (%s)" % screens[:1])
    expect(screens[1:2] == ["party"], "the tap shows the close-up (%s)" % screens)
    call = next(i for i, l in enumerate(printed) if "reel: new call" in l)
    expect(any("reel: screen party" in l for l in printed[call:call + 3]), "straight away")
    expect(len(screens) >= 5 and screens[2] in far and screens[3] == "party" and screens[4] in far,
           "EXIT starts a new take far away, MENU held gives the close-up (%s)" % screens)
    expect(len(w.feed) == feed_len, "the MENU close-up logs nothing (%d calls, wanted %d)" % (len(w.feed), feed_len))
    expect(w.panel.full - f == 1, "only the very first picture flashes (%d full refreshes)" % (w.panel.full - f))
    blinks = w.panel.quick - q
    expect(blinks >= 20, "she keeps blinking (%d quick refreshes in 90 s)" % blinks)
    expect(not w.errors, "no screen errors: %s" % w.errors[:3])

    scenario("reel mode: a tap while she's still starting up counts too")
    w = World("v1.2"); w.cp11 = True
    run(w, "boot"); run(w, "boot")
    t = Clock.t
    w.pending_post_at = (t + 0.5, 0)
    Clock.stop_at = t + 30
    printed, slept, alarms, awake = run(w, "boot", env={"MODE": "reel"})
    screens = [l.split()[-1] for l in printed if l.startswith("reel: screen")]
    print("   screens:", screens)
    expect(screens[1:2] == ["party"], "the early tap shows the close-up")
    expect(not w.errors, "no screen errors: %s" % w.errors[:3])

    scenario("reel mode: the start is random")
    starts = set()
    for _ in range(6):
        w = World("v1.2"); w.cp11 = True
        run(w, "boot"); run(w, "boot")
        Clock.stop_at = Clock.t + 8
        printed, slept, alarms, awake = run(w, "boot", env={"MODE": "reel"})
        starts.update(l.split()[-1] for l in printed if l.startswith("reel: screen"))
    print("   starts seen:", sorted(starts))
    expect(len(starts) >= 2 and starts <= set(far), "different far-away starts")


def normal_flash_scenarios():
    """Normal (battery) mode: a call switches to the close-up without a black flash."""
    scenario("normal mode: the phone's call shows up with no black flash")
    w = World("v1.2"); w.cp11 = True
    run(w, "boot"); run(w, "boot")
    days_pass(w, 3)                                    # she's drifted away
    f = w.panel.full
    w.feed.append(w.server_time)                       # the phone logs a call
    printed, slept, alarms, awake = run(w, "BUTTON_MENU")
    print("   screen:", screen_of(printed), "| full refreshes:", w.panel.full - f)
    expect(screen_of(printed) == "party", "close-up after MENU")
    expect(w.panel.full - f == 0, "no black flash")
    check_glass(w, "party", label="after the call")
    expect(not w.errors, "no screen errors: %s" % w.errors[:3])


if __name__ == "__main__":
    for v in ("v1.0", "v1.2"):
        main_scenarios(v)
    for v in ("v1.0", "v1.2"):
        main_scenarios(v, cp11=True)        # the real CircuitPython 11 board: no BUSY line
    for v in ("v1.0", "v1.2"):
        main_scenarios(v, singleton=True)   # what CircuitPython 11.0.0 does on the real board
    other_scenarios()
    setup_mode_scenarios()
    demo_scenarios()
    print("\n%d failures" % len(FAILS))
    for f in FAILS:
        print(" -", f)
