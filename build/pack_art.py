"""Pack the finished PNG screens into the files the magnet reads.

    python3 build/pack_art.py art board

All screens go into one file, art/screens.bin, 90000 bytes per screen in the order of
screens.txt:
    black and white: main frame (15000 bytes), idle frame (15000 bytes), then for the
    optional 4-gray mode: the main frame as two bit planes (for SSD1683 RAM 0x26, then
    RAM 0x24) and black/white versions of its main and idle frames for quick refreshes.
Bits: 1 = white, 0 = black, leftmost pixel in the highest bit, rows top to bottom.

art/screens.txt lists, in order: name, from which day it shows, the idle animation,
and the box (x, y, w, h; x and w are multiples of 8) that the idle animation changes.
art/font.bin holds a small 8x16 font for status notes.
"""
import os
import re
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

W, H = 400, 300
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"


def load(path):
    a = np.asarray(Image.open(path).convert("L"))
    assert a.shape == (H, W), (path, a.shape)
    return a


def pack(bits):
    """bits: bool array (H, W), True = white."""
    return np.packbits(bits.astype(np.uint8), axis=1).tobytes()


def box_of(changed):
    ys, xs = np.where(changed)
    if len(xs) == 0:
        return (0, 0, 0, 0)
    x0, x1 = xs.min() // 8 * 8, (xs.max() // 8 + 1) * 8
    y0, y1 = ys.min(), ys.max() + 1
    return (int(x0), int(y0), int(x1 - x0), int(y1 - y0))


def make_font(path):
    """95 printable ASCII glyphs, 8 px wide x 16 px tall, 16 bytes each (1 = ink)."""
    font = ImageFont.truetype(FONT, 13)
    out = bytearray()
    for code in range(32, 127):
        im = Image.new("L", (8, 16), 0)
        ImageDraw.Draw(im).text((0, 1), chr(code), fill=255, font=font)
        bits = np.asarray(im) > 110
        out += np.packbits(bits.astype(np.uint8), axis=1).tobytes()
    open(path, "wb").write(bytes(out))
    return len(out)


def main(src, dst):
    art = os.path.join(dst, "art")
    os.makedirs(art, exist_ok=True)
    rows = []
    blob = bytearray()
    sched = open(os.path.join(src, "schedule.txt")).read().splitlines()
    for line in sched:
        name = line.split()[0]
        if name == "party":
            day, idle = -1.0, "party"
        else:
            m = re.match(r"(\S+)\s+from day\s+([\d.]+)\s+(\S+)\s+idle:\s+(\S+)", line)
            day, idle = float(m.group(2)), m.group(4)
        bw_m = load(f"{src}/bw/{name}.png")
        bw_i = load(f"{src}/bw/{name}_idle.png")
        g_m = load(f"{src}/gray/{name}.png")
        g_i = load(f"{src}/gray/{name}_idle.png")
        assert set(np.unique(bw_m)) <= {0, 255} and set(np.unique(bw_i)) <= {0, 255}
        assert set(np.unique(g_m)) <= {0, 85, 170, 255}
        d4 = g_m != g_i
        assert set(np.unique(g_m[d4])) <= {0, 255} and set(np.unique(g_i[d4])) <= {0, 255}
        msb = (g_m & 0x80) > 0            # 255, 170 -> 1
        lsb = (g_m & 0x40) > 0            # 255, 85  -> 1
        blob += pack(bw_m > 127) + pack(bw_i > 127)
        blob += pack(msb) + pack(lsb) + pack(g_m > 127) + pack(g_i > 127)
        bx = box_of((bw_m != bw_i) | d4)
        rows.append((name, day, idle, bx))
    assert len(blob) == 90000 * len(rows)
    open(f"{art}/screens.bin", "wb").write(bytes(blob))
    with open(f"{art}/screens.txt", "w") as fh:
        fh.write("# name     from_day  idle     box_x box_y box_w box_h\n")
        for name, day, idle, (x, y, w, h) in rows:
            fh.write(f"{name:<10} {day:<9g} {idle:<8} {x:<5} {y:<5} {w:<5} {h}\n")
    if os.path.exists(FONT):                 # otherwise keep the font.bin that is already there
        make_font(f"{art}/font.bin")
    print(f"{len(rows)} screens packed")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
