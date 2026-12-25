#!/bin/sh
# Builds mom-fs.img: the CrowPanel's CIRCUITPY file system with a 2 KB settings.toml slot
# that setup.py fills in on your Mac. Needs mtools and dosfstools.
set -e
cd "$(dirname "$0")/.."
export MTOOLS_SKIP_CHECK=1
rm -f /tmp/fs.img
mkfs.fat -C /tmp/fs.img 3072 -S 512 -s 1 -F 16 -n CIRCUITPY -i 4D4F4D21 > /dev/null
python3 -c '
slot = b"#MOM-SETTINGS-SLOT-7Q2Z#\n" + b"#\n" * ((2048 - 25) // 2)
slot += b"\n" * (2048 - len(slot))
open("/tmp/settings.toml", "wb").write(slot)'
mcopy -i /tmp/fs.img /tmp/settings.toml ::settings.toml
mmd -i /tmp/fs.img ::lib ::art
mcopy -i /tmp/fs.img board/lib/adafruit_requests.py board/lib/adafruit_connection_manager.py ::lib/
mcopy -i /tmp/fs.img board/art/font.bin board/art/screens.txt board/art/screens.bin ::art/
mcopy -i /tmp/fs.img board/epd.py board/code.py ::
fsck.fat -n /tmp/fs.img
python3 -c '
img = open("/tmp/fs.img", "rb").read(); slot = open("/tmp/settings.toml", "rb").read()
i = img.find(b"#MOM-SETTINGS-SLOT-7Q2Z#")
assert img.count(b"#MOM-SETTINGS-SLOT-7Q2Z#") == 1 and img[i:i + 2048] == slot, "slot not contiguous"
print("settings slot OK at", i)'
cp /tmp/fs.img setup/mom-fs.img
echo "Built setup/mom-fs.img"
