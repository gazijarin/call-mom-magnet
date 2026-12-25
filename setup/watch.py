# Listens to the board over USB for 6 minutes without restarting it, and saves what it says
# to log.txt next to this file. Run it, then press MENU (or tap the sticker) while it listens.
import glob, os, time
import serial
ports = glob.glob("/dev/cu.usbserial-*")
if not ports:
    raise SystemExit("Board not found: plug it in with the cable from its box, and quit Chrome.")
s = serial.Serial(); s.port = ports[0]; s.baudrate = 115200; s.timeout = 0.3
s.dtr = False; s.rts = False; s.open()
print("Listening (up to 6 minutes). Hold MENU on the board for 5 seconds now.")
end, buf, woke = time.time() + 360, b"", False
while time.time() < end:
    chunk = s.read(4096)
    if chunk:
        buf += chunk
        for line in chunk.decode(errors="replace").splitlines():
            if any(w in line for w in ("woke", "check", "screen:", "sleeping", "Error", "error", "call", "logging")):
                print("  " + line.strip())
            woke = woke or "woke:" in line
            if woke and "sleeping" in line:
                end = time.time() + 1          # she's gone back to sleep: stop listening
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "log.txt"), "w").write(buf.decode(errors="replace"))
print("Done. Saved to log.txt.")
