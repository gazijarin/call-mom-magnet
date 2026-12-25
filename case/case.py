"""Sleek case for the Mom magnet (v2).

A slim frame (12.75 mm deep at the edge) holds the CrowPanel. Behind it, a smaller pod, hidden behind
the screen, holds the battery and the magnets, so the frame floats about 6 mm off the fridge.

Board sizes come from Elecrow's own 3D model (CrowPanel ESP32 4.2" E-paper HMI Display.stp).
Coordinates in mm, looking at the front: x = right, y = up, z = toward you. Board center (0, 0),
its acrylic front at z = 1.0.

Two prints:
  frame  - front, window, NFC chin, side openings. Print face down.
  back   - plate that closes the frame + the pod (battery bay, 6 magnet pillars). Print plate down.
"""
import os, math
import numpy as np
import trimesh
from manifold3d import Manifold, CrossSection, Mesh

Q = 48
STYLE = os.environ.get("CASE_STYLE", "plain")

# ----------------------------------------------------------------- the board (Elecrow STEP)
BX, BY = 53.65, 43.65
B_FRONT, B_BACK = 1.0, -8.1
GLASS_FRONT = 1.2
LCD = (-45.5, 45.5, -39.5, 38.5)
ACTIVE = (-42.4, 42.4, -28.2, 35.4)
WHEEL = (46.95, 55.95, -6.58, 6.58, -4.3, -1.5)
KEYS = [(51.05, 54.55, 17.6, 25.4, -5.6, -2.1), (51.05, 54.55, -25.4, -17.6, -5.6, -2.1)]
USB = (-53.5, -46.2, -25.0, -16.06, -5.31, -1.11)
BAT = (-53.5, -47.05, -2.0, 2.0, -5.1, -1.7)
TACT = [(-32.25, -27.75), (-18.55, -14.05)]            # y 35.75..40.25, down to z -8.6
SCREWS = [(sx * 49.5, sy * 39.5) for sx in (-1, 1) for sy in (-1, 1)] + [(-30, 0), (30, 0)]

# ----------------------------------------------------------------- frame
GAP = 0.3
PLUG = 3.7                    # room on the left for the battery plug
WALL = 1.6
FACE = 2.1
FACE_FRONT = B_FRONT + FACE   # 3.1
WIN_MARGIN, WIN_CHAMFER = 0.4, 1.4
R_OUT, R_CAV = 4.0, 2.4
TOP_EXTRA = R_CAV             # a little room above the board so the top corners can be round
SOFT_R = 2.4                  # front edge: 45 degrees at the bed, curving upright
BACK_CHAMFER = 1.0
NFC_D, NFC_DEPTH = 25.8, 1.3  # sticker 25 mm, up to 1.3 mm thick; 0.8 mm of plastic in front
win = (ACTIVE[0] - WIN_MARGIN, ACTIVE[1] + WIN_MARGIN, ACTIVE[2] - WIN_MARGIN, ACTIVE[3] + WIN_MARGIN)
NFC_Y = win[2] - 1.4 - NFC_D / 2
CHIN_IN = NFC_Y - NFC_D / 2 - 1.0

PLATE = 1.4
PLATE_FRONT = B_BACK - 0.15   # -8.25
PLATE_BACK = PLATE_FRONT - PLATE   # -9.65: back edge of the frame
FIT = 0.15                    # plate-in-frame clearance

CAV = (-(BX + GAP + PLUG), BX + GAP, CHIN_IN, BY + GAP + TOP_EXTRA)
BODY = (CAV[0] - WALL, CAV[1] + WALL, CAV[2] - WALL, CAV[3] + WALL)
FX = -BODY[0]                 # face is symmetric about the picture; it overhangs the right wall
FACE_OUT = (-FX, FX, BODY[2], BODY[3])

# ----------------------------------------------------------------- pod
BATT_IN = (-20.75, 20.75, -34.0, 34.0)       # battery 40 x 65
POD_IN = (-36.0, 36.0, -35.0, 35.0)
POD_WALL = 1.4
POD_BACK_IN = PLATE_FRONT - 6.5 - 0.15       # -14.9
ROOF = 1.2
POD_BACK = POD_BACK_IN - ROOF                # -16.1
PILLARS = [(sx * 29.3, y) for sx in (-1, 1) for y in (26.0, 0.0, -26.0)]
PILLAR_D = 14.0
MAG_D, MAG_H = 10.4, 3.1                     # magnets glued in flush from the back
GROOVE_Y = (8.0, 12.0)                       # battery wires: under the board, plate front


# ----------------------------------------------------------------- helpers
def rrect(box, r):
    x0, x1, y0, y1 = box
    r = min(r, (x1 - x0) / 2 - 0.01, (y1 - y0) / 2 - 0.01)
    sq = CrossSection.square([x1 - x0 - 2 * r, y1 - y0 - 2 * r], center=True).translate([(x0 + x1) / 2, (y0 + y1) / 2])
    return sq.offset(r, quality=Q) if r > 0 else sq


def prism(box, r, z0, z1):
    return rrect(box, r).extrude(z1 - z0).translate([0, 0, z0])


def grow(box, d):
    return (box[0] - d, box[1] + d, box[2] - d, box[3] + d)


def cube(x0, x1, y0, y1, z0, z1):
    return Manifold.cube([x1 - x0, y1 - y0, z1 - z0]).translate([x0, y0, z0])


def cyl(x, y, d, z0, z1):
    return Manifold.cylinder(z1 - z0, d / 2, d / 2, Q).translate([x, y, z0])


def slot_x(x0, x1, y0, y1, z0, z1, r):
    """Opening through a wall facing x, rounded in the y-z plane."""
    m = rrect((y0, y1, z0, z1), r).extrude(x1 - x0).to_mesh()
    p = m.vert_properties[:, :3]
    p = np.stack([p[:, 2] + x0, p[:, 0], p[:, 1]], axis=1).astype(np.float32)
    return Manifold(Mesh(vert_properties=p, tri_verts=m.tri_verts))


def soft_solid(cs, z_back, z_front, R=SOFT_R, n=10):
    """Extrude an outline with a soft edge on the z_front side (45 degrees at the bed, then upright)."""
    up = z_front > z_back
    D = 0.7071 * R
    body = abs(z_front - z_back) - D
    parts = [cs.extrude(body).translate([0, 0, z_back if up else z_front + D])] if body > 0 else []
    for i in range(n):
        d0, d1 = D * i / n, D * (i + 1) / n
        inset = R - math.sqrt(max(R * R - (D - (d0 + d1) / 2) ** 2, 0))
        z = (z_front - d1) if up else (z_front + d0)
        parts.append(cs.offset(-inset, quality=Q).extrude(d1 - d0 + 0.001).translate([0, 0, z]))
    out = parts[0]
    for p in parts[1:]:
        out = out + p
    return out


def heart_cs(width, cx=0.0, cy=0.0):
    t = np.linspace(0, 2 * np.pi, 120, endpoint=False)
    hx, hy = 16 * np.sin(t) ** 3, 13 * np.cos(t) - 5 * np.cos(2 * t) - 2 * np.cos(3 * t) - np.cos(4 * t)
    k = width / 32.0
    return CrossSection([np.stack([hx * k + cx, hy * k + cy], 1)[::-1]])


def star_cs(r, cx, cy, points=5, inner=0.48, rot=90):
    a = np.radians(rot) + np.arange(points * 2) * np.pi / points
    rr = np.where(np.arange(points * 2) % 2 == 0, r, r * inner)
    return CrossSection([np.stack([cx + rr * np.cos(a), cy + rr * np.sin(a)], 1)]).offset(0.4, quality=Q).offset(-0.4, quality=Q)


def ellipse_cs(cx, cy, rx, ry):
    return CrossSection.circle(1.0, Q).scale([rx, ry]).translate([cx, cy])


def deboss(cs, depth):
    return cs.extrude(depth + 1).translate([0, 0, FACE_FRONT - depth])


def only_top_bottom(cs):
    keep = (CrossSection.square([300, 60]).translate([-150, FACE_OUT[3] - 2])
            + CrossSection.square([300, 60]).translate([-150, FACE_OUT[2] + 2 - 60]))
    return cs ^ keep


def decor(style):
    """(front outline, extra solid outline or None, debossed marks)."""
    base = rrect(FACE_OUT, R_OUT)
    tap = deboss(heart_cs(11.0, 0, NFC_Y + 0.5), 0.4)
    if style == "plain":
        return base, None, tap
    if style == "critter":
        ex, ey, er = 40.0, FACE_OUT[3] - 1.5, 10.5
        ears = CrossSection.circle(er, Q).translate([-ex, ey]) + CrossSection.circle(er, Q).translate([ex, ey])
        fx, fy = 30.0, FACE_OUT[2] + 1.0
        feet = ellipse_cs(-fx, fy, 11.0, 5.5) + ellipse_cs(fx, fy, 11.0, 5.5)
        outline = (base + ears + feet).offset(2.5, quality=Q).offset(-2.5, quality=Q)
        m = deboss(CrossSection.circle(5.8, Q).translate([-ex - 0.6, ey + 1.6]) + CrossSection.circle(5.8, Q).translate([ex + 0.6, ey + 1.6]), 0.5)
        for sx in (-1, 1):
            beans = (ellipse_cs(sx * fx, fy - 1.6, 3.6, 2.2) + CrossSection.circle(1.2, Q).translate([sx * fx - 4.2, fy + 2.0])
                     + CrossSection.circle(1.2, Q).translate([sx * fx, fy + 3.0]) + CrossSection.circle(1.2, Q).translate([sx * fx + 4.2, fy + 2.0]))
            m = m + deboss(beans, 0.4)
        return outline, only_top_bottom(outline - base), m + tap
    if style == "kitty":
        ears = None
        for sx in (-1, 1):
            tri = np.array([[sx * 27.0, FACE_OUT[3] - 5], [sx * 52.0, FACE_OUT[3] - 5], [sx * 46.0, FACE_OUT[3] + 10.0]])
            tri = tri[::-1] if sx < 0 else tri
            e = CrossSection([tri]).offset(-2.0, quality=Q).offset(3.6, quality=Q)
            ears = e if ears is None else ears + e
        fx, fy = 30.0, FACE_OUT[2] + 1.0
        feet = ellipse_cs(-fx, fy, 10.0, 5.5) + ellipse_cs(fx, fy, 10.0, 5.5)
        outline = (base + ears + feet).offset(2.5, quality=Q).offset(-2.5, quality=Q)
        inner = None
        for sx in (-1, 1):
            tri = np.array([[sx * 35.0, FACE_OUT[3] - 1.0], [sx * 49.0, FACE_OUT[3] - 1.0], [sx * 45.5, FACE_OUT[3] + 7.0]])
            tri = tri[::-1] if sx < 0 else tri
            e = CrossSection([tri]).offset(-1.0, quality=Q).offset(1.6, quality=Q)
            inner = e if inner is None else inner + e
        m = deboss(inner, 0.5)
        for sx in (-1, 1):
            beans = (ellipse_cs(sx * fx, fy - 1.6, 3.4, 2.2) + CrossSection.circle(1.15, Q).translate([sx * fx - 3.9, fy + 2.0])
                     + CrossSection.circle(1.15, Q).translate([sx * fx, fy + 3.0]) + CrossSection.circle(1.15, Q).translate([sx * fx + 3.9, fy + 2.0]))
            m = m + deboss(beans, 0.4)
        return outline, only_top_bottom(outline - base), m + tap
    if style == "cloud":
        x0, x1, y0, y1 = FACE_OUT
        bumps, r = None, 6.0
        for x in np.linspace(x0 + 7, x1 - 7, 9):
            for y in (y1 - 3.2, y0 + 3.2):
                c = CrossSection.circle(r, Q).translate([x, y]); bumps = c if bumps is None else bumps + c
        for y in np.linspace(y0 + 7, y1 - 7, 8):
            for x in (x0 + 3.2, x1 - 3.2):
                bumps = bumps + CrossSection.circle(r, Q).translate([x, y])
        outline = (base + bumps).offset(0.8, quality=Q).offset(-0.8, quality=Q)
        stars = (star_cs(3.2, -FX + 7.5, FACE_OUT[3] - 6.0) + star_cs(2.2, -FX + 13.0, FACE_OUT[3] - 3.6)
                 + star_cs(3.2, FX - 7.5, FACE_OUT[3] - 6.0) + star_cs(2.0, FX - 12.5, FACE_OUT[3] - 3.4))
        return outline, None, deboss(stars, 0.4) + tap
    raise ValueError(style)


def to_trimesh(m):
    mm = m.to_mesh()
    return trimesh.Trimesh(vertices=mm.vert_properties[:, :3], faces=mm.tri_verts, process=True)


# ================================================================ frame
face_cs, lobe_cs, marks = decor(STYLE)
frame = soft_solid(face_cs, B_FRONT, FACE_FRONT)
body = prism(BODY, R_OUT, PLATE_BACK + BACK_CHAMFER, B_FRONT + 0.01)
body = body + Manifold.batch_hull([prism(grow(BODY, -BACK_CHAMFER), R_OUT - BACK_CHAMFER, PLATE_BACK, PLATE_BACK + 0.001),
                                   prism(BODY, R_OUT, PLATE_BACK + BACK_CHAMFER - 0.001, PLATE_BACK + BACK_CHAMFER)])
frame = frame + body
if lobe_cs is not None:                                     # ears / feet: solid back to the frame's back edge
    frame = frame + lobe_cs.extrude(B_FRONT + 0.01 - PLATE_BACK).translate([0, 0, PLATE_BACK])
frame = frame - prism(CAV, R_CAV, PLATE_BACK - 1, B_FRONT + 0.002)

RIB = 1.2
for y in (34.0, -10.0, -36.0):                              # left ribs (clear of USB, battery plug, wire path)
    frame = frame + cube(CAV[0] - 0.1, -(BX + GAP), y - RIB / 2, y + RIB / 2, PLATE_FRONT + 0.2, B_FRONT + 0.01)
for x in (-35.0, 0.0, 35.0):                                # top ribs
    frame = frame + cube(x - RIB / 2, x + RIB / 2, BY + GAP, CAV[3] + 0.1, PLATE_FRONT + 0.2, B_FRONT + 0.01)
for x in (-45.0, 45.0):                                     # chin ribs: the board's bottom edge rests here
    frame = frame + cube(x - RIB / 2, x + RIB / 2, CAV[2] - 0.1, -(BY + GAP), PLATE_FRONT + 0.2, B_FRONT + 0.01)

# window with a 45 degree bevel; recess so the face rests on the acrylic, not the glass
frame = frame - prism(win, 1.0, B_FRONT - 1, FACE_FRONT + 1)
frame = frame - Manifold.batch_hull([prism(win, 1.0, FACE_FRONT - WIN_CHAMFER, FACE_FRONT - WIN_CHAMFER + 0.001),
                                     prism(grow(win, WIN_CHAMFER + 0.01), 1.0 + WIN_CHAMFER, FACE_FRONT + 0.01, FACE_FRONT + 0.011)])
frame = frame - prism(grow(LCD, 0.4), 1.0, B_FRONT - 0.01, GLASS_FRONT + 0.2)
frame = frame - cyl(0, NFC_Y, NFC_D, B_FRONT - 0.01, B_FRONT + NFC_DEPTH)
frame = frame - marks

# right: wheel + MENU / EXIT, with a widened outer edge for a fingertip
for y0, y1, z0, z1 in ((-8.5, 8.5, -5.0, -0.6), (16.8, 26.2, -6.3, -1.3), (-26.2, -16.8, -6.3, -1.3)):
    frame = frame - slot_x(CAV[1] - 1.5, BODY[1] + 0.5, y0, y1, z0, z1, 1.5)
    frame = frame - slot_x(BODY[1] - 0.6, BODY[1] + 0.5, y0 - 0.6, y1 + 0.6, z0 - 0.6, min(z1 + 0.6, B_FRONT - 0.2), 1.8)
# left: USB-C
uy, uz = (USB[2] + USB[3]) / 2, (USB[4] + USB[5]) / 2
frame = frame - slot_x(BODY[0] - 0.5, CAV[0] + 0.5, uy - 7.0, uy + 7.0, uz - 3.9, uz + 3.9, 2.0)
# snap grooves for the plate's bumps
SNAP_Z = (PLATE_FRONT + PLATE_BACK) / 2
SNAPS = [("top", -25, 25), ("bottom", -25, 25), ("left", -30, -18), ("right", -40, -32)]


def snap_box(side, lo, hi, out0, out1, z0, z1, box=CAV):
    if side == "top":
        return cube(lo, hi, box[3] + out0, box[3] + out1, z0, z1)
    if side == "bottom":
        return cube(lo, hi, box[2] - out1, box[2] - out0, z0, z1)
    if side == "left":
        return cube(box[0] - out1, box[0] - out0, lo, hi, z0, z1)
    return cube(box[1] + out0, box[1] + out1, lo, hi, z0, z1)


for side, lo, hi in SNAPS:
    frame = frame - snap_box(side, lo - 0.5, hi + 0.5, -0.01, 0.4, SNAP_Z - 0.6, SNAP_Z + 0.6)
# pry notch on the bottom edge of the back
frame = frame - cube(-5, 5, BODY[2] - 1, CAV[2] + 0.01, PLATE_BACK - 1, PLATE_BACK + 1.0)

# ================================================================ back: plate + pod
PL = grow(CAV, -FIT)
back = prism(PL, max(R_CAV - FIT, 0.5), PLATE_BACK, PLATE_FRONT)
for side, lo, hi in SNAPS:                                  # snap bumps on the plate edge
    back = back + snap_box(side, lo, hi, -FIT - 0.01, 0.28, SNAP_Z - 0.45, SNAP_Z + 0.45)
back = back + (prism(grow(POD_IN, POD_WALL), 6.0, POD_BACK, PLATE_BACK + 0.01) - prism(POD_IN, 4.6, POD_BACK_IN, PLATE_BACK + 1))
back = back + prism(grow(POD_IN, POD_WALL), 6.0, POD_BACK, POD_BACK_IN)          # roof
back = back - prism(POD_IN, 4.6, POD_BACK_IN, PLATE_FRONT + 1)                    # open to the board inside the pod
for sx in (-1, 1):                                          # battery bay walls (full height, wire gap top-left)
    x0, x1 = sorted((sx * BATT_IN[1], sx * (BATT_IN[1] + 1.2)))
    w = cube(x0, x1, POD_IN[2] - 0.1, POD_IN[3] + 0.1, POD_BACK_IN - 0.01, PLATE_FRONT)
    if sx < 0:
        w = w - cube(-30, -10, BATT_IN[3] - 9, 40, POD_BACK_IN - 1, PLATE_FRONT + 1)
    back = back + w
for x, y in PILLARS:                                        # magnet pillars, magnets flush on the back
    back = back + cyl(x, y, PILLAR_D, POD_BACK, PLATE_FRONT)
    back = back - cyl(x, y, MAG_D, POD_BACK - 1, POD_BACK + MAG_H)
    if y == 0:                                              # room for the board's middle screw heads
        back = back - cyl(x, y, 7.0, PLATE_FRONT - 2.6, PLATE_FRONT + 1)
# holes for the board's corner screw heads and its RESET / BOOT buttons
for x, y in SCREWS[:4]:
    back = back - cyl(x, y, 7.0, PLATE_BACK - 1, PLATE_FRONT + 1)
back = back - prism((-33.5, -12.8, 34.8, 41.2), 1.0, PLATE_BACK - 1, PLATE_FRONT + 1)
# groove for the battery wires: from the pod, under the board, to the plug channel on the left
back = back - cube(CAV[0] - 1, POD_IN[0] + 1, GROOVE_Y[0], GROOVE_Y[1], PLATE_FRONT - 1.0, PLATE_FRONT + 1)
back = back - cube(POD_IN[0] - POD_WALL - 0.5, POD_IN[0] + 0.5, GROOVE_Y[0], GROOVE_Y[1], PLATE_FRONT - 4.0, PLATE_FRONT + 1)


if __name__ == "__main__":
    import json
    for name, m in (("frame", frame), ("back", back)):
        t = to_trimesh(m)
        print(name, json.dumps(dict(watertight=bool(t.is_watertight), cm3=round(t.volume / 1000, 1),
                                    bounds=t.bounds.round(2).tolist(), genus=m.genus())))
    print("outside: %.1f x %.1f, frame edge %.2f mm, with pod %.2f mm" % (2 * FX, BODY[3] - BODY[2], FACE_FRONT - PLATE_BACK, FACE_FRONT - POD_BACK))
    print("borders: sides %.2f top %.2f chin %.2f" % (FX - win[1], BODY[3] - win[3], win[2] - BODY[2]))
    # save the prints, turned the way they go on the bed (python3 case.py <folder>, or next to this file)
    import sys
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
    for name, m in (("frame", frame), ("back", back)):
        t = to_trimesh(m)
        t.apply_transform(trimesh.transformations.rotation_matrix(np.pi, [0, 1, 0]))   # flat side down
        t.apply_translation(-(t.bounds[0] + t.bounds[1]) / 2 * [1, 1, 0] - [0, 0, t.bounds[0][2]])
        t.export(os.path.join(out, name + ".stl"))
        print("saved", name + ".stl")
