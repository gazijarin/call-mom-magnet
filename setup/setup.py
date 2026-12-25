# Puts the Mom magnet onto the CrowPanel.
# Fills in settings.toml (your Wi-Fi and Adafruit IO details stay on this Mac),
# writes the board's file system with esptool, then records the magnet's first start-up.
import getpass, glob, json, os, struct, subprocess, sys, time

HOME = os.path.expanduser("~")
HERE = os.path.dirname(os.path.abspath(__file__))
MARK = b"#MOM-SETTINGS-SLOT-7Q2Z#"
SLOT = 2048


def find_port():
    ports = sorted(glob.glob("/dev/cu.usbserial-*") + glob.glob("/dev/cu.wchusbserial*"))
    if not ports:
        sys.exit("The board isn't showing up. Check the USB-C cable is plugged in.")
    return ports[0]


def partition():
    paths = [os.path.join(d, "crowpanel-cp11.bin") for d in (HERE, HOME)]
    path = next((p for p in paths if os.path.exists(p)), None)
    if path is None:
        sys.exit("Can't find crowpanel-cp11.bin. Download CircuitPython for this board and put it in the setup folder.")
    with open(path, "rb") as f:
        f.seek(0x8000)
        table = f.read(0xC00)
    for i in range(0, len(table), 32):
        e = table[i:i + 32]
        if e[:2] != b"\xaa\x50":
            continue
        ptype, sub = e[2], e[3]
        off, size = struct.unpack("<II", e[4:12])
        if ptype == 1 and sub == 0x81:
            return off, size
    sys.exit("Couldn't find the file system area in crowpanel-cp11.bin.")


def ask(prompt, secret=False):
    value = getpass.getpass(prompt) if secret else input(prompt)
    return value.strip()


port = find_port()
off, size = partition()
img = bytearray(open(os.path.join(HERE, "mom-fs.img"), "rb").read())
if len(img) > size:
    sys.exit("The file system image is bigger than the board's file area: %d > %d" % (len(img), size))
at = img.find(MARK)
if at < 0 or img.count(MARK) != 1:
    sys.exit("mom-fs.img looks damaged. Rebuild it with build/build_fs.sh.")

def keychain_load():
    r = subprocess.run(["security", "find-generic-password", "-a", "mom-magnet", "-s", "mom-magnet-settings", "-w"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None
    try:
        return bytes.fromhex(r.stdout.strip()).decode()
    except ValueError:
        return None


def keychain_save(text):
    subprocess.run(["security", "add-generic-password", "-a", "mom-magnet", "-s", "mom-magnet-settings", "-U",
                    "-w", text.encode().hex()], capture_output=True)


saved = None if "--new" in sys.argv else keychain_load()
if saved and "--aio" in sys.argv:          # add or change only the Adafruit IO details
    print("\nAdafruit IO details (your saved Wi-Fi stays as it is).")
    user = ask("Adafruit IO username: ")
    key = ask("Adafruit IO key (hidden): ", secret=True)
    keep = [l for l in saved.splitlines() if l.partition("=")[0].strip() not in ("AIO_USERNAME", "AIO_KEY")]
    keep += ["AIO_USERNAME = %s" % json.dumps(user), "AIO_KEY = %s" % json.dumps(key)]
    saved = "\n".join(keep) + "\n"
    keychain_save(saved)
if saved:
    print("\nUsing your saved Wi-Fi and Adafruit IO details from the Keychain.")
    print("(To change them, run setup.py --new)")
    settings_text = saved
else:
    print("\nYour details go into the board's settings.toml and your Mac's Keychain, nowhere else.")
    ssid = ask("Wi-Fi name: ")
    pw = ask("Wi-Fi password (hidden): ", secret=True)
    user = ask("Adafruit IO username (Return to skip for now): ")
    key = ask("Adafruit IO key (hidden): ", secret=True) if user else ""
    lines = ["WIFI_SSID = %s" % json.dumps(ssid), "WIFI_PASSWORD = %s" % json.dumps(pw),
             'CIRCUITPY_WEB_API_PASSWORD = "mom"']
    if user:
        lines += ["AIO_USERNAME = %s" % json.dumps(user), "AIO_KEY = %s" % json.dumps(key)]
    lines += ['AIO_FEED = "mom-calls"', "UTC_OFFSET_HOURS = -5", "GRAYS = 2", 'PANEL = "auto"']
    settings_text = "\n".join(lines) + "\n"
    keychain_save(settings_text)

# This board is a v1.2 (tested), and --demo plays the whole story in a few minutes on every start.
keep = [l for l in settings_text.splitlines()
        if l.partition("=")[0].strip() not in ("PANEL", "DEMO", "PLUGGED", "MODE")]
keep.append('PANEL = "v1.2"')
if "--reel" in sys.argv or "--plugged" in sys.argv:
    keep.append('MODE = "reel"')
    print("Reel mode: she starts neutral, drifts all the way to the backrooms, and a tap brings her back happy. "
          "Never sleeps, on USB or the battery.")
elif "--sad" in sys.argv:
    keep.append('MODE = "sad"')
    print("Sad mode: she stays sad, blinking or crying every few seconds. Never sleeps; doesn't react to calls.")
elif "--black" in sys.argv:
    keep.append('MODE = "black"')
    print("Black mode: one solid black screen, then she sleeps. Run setup.py again to bring her back.")
elif "--fast" in sys.argv or "--demo" in sys.argv:
    keep.append('MODE = "fast"')
    print("Fast mode: every screen in order, 8 seconds each, on a loop.")
else:
    keep.append('MODE = "normal"')
    print("Normal mode: the real story, saves the battery. Checks for calls every 30 minutes, or press MENU.")
settings_text = "\n".join(keep) + "\n"

secrets = []
for line in settings_text.splitlines():
    k, _, v = line.partition("=")
    if k.strip() in ("WIFI_PASSWORD", "AIO_KEY") and v.strip():
        secrets.append(json.loads(v.strip()))
text = settings_text.encode()
if len(text) > SLOT:
    sys.exit("Those details are too long to fit.")
img[at:at + SLOT] = text + b"\n" * (SLOT - len(text))

ready = os.path.join(HERE, "mom-fs-ready.img")
open(ready, "wb").write(img)
print("\nWriting the magnet's files to the board (about 2 minutes)...")
try:
    for baud in ("460800", "115200"):
        r = subprocess.run([sys.executable, "-m", "esptool", "--port", port, "--baud", baud,
                            "write_flash", hex(off), ready])
        if r.returncode == 0:
            break
        print("\nTrying again more slowly...")
    else:
        sys.exit("Writing failed. If it says the port is busy, quit Chrome (Cmd+Q) and run this again.")
finally:
    os.remove(ready)                       # don't leave a copy with your password lying around

print("\nDone writing. Watching the magnet start up for 60 seconds: look at its screen!")
import serial
s = serial.Serial(); s.port = port; s.baudrate = 115200; s.timeout = 0.3
s.dtr = False; s.rts = False; s.open()
s.rts = True; time.sleep(0.2); s.rts = False
buf, end = b"", time.time() + 60
while time.time() < end:
    buf += s.read(4096)
out = buf.decode(errors="replace")
for secret in secrets:
    if secret:
        out = out.replace(secret, "***")
open(os.path.join(HERE, "log.txt"), "w").write(out)
for line in out.splitlines():
    if any(w in line for w in ("screen", "woke:", "check failed", "sleeping", "Traceback", "Error", "error", "File ")):
        print("  " + line.strip())
