"""Simple block models (VRML) for the footprints in PiSCU.pretty, so the renders show the parts.

The mini-DIN and the MENTOR light guide follow the datasheet drawings (see their comments); the others are
rough shapes from the catalogue sizes, good enough to see whether parts fit and where they stick out.
Footprint coordinates in mm (y down, as in the footprint); z up from the board.
The models go in 3d/ and every footprint gets a (model ...) line pointing there."""
import os, math, json
from paths import OUT

MM = 1 / 2.54          # KiCad VRML unit is 0.1 inch

COL = {"metal": (0.78, 0.79, 0.80, 0.6), "black": (0.08, 0.08, 0.08, 0.2), "ferrite": (0.25, 0.25, 0.27, 0.3),
       "copper": (0.85, 0.50, 0.25, 0.6), "clear": (0.80, 0.88, 0.95, 0.5), "white": (0.95, 0.95, 0.92, 0.2),
       "led": (0.3, 0.9, 0.3, 0.3), "dark": (0.18, 0.18, 0.18, 0.2)}

PRIMS = []    # the same shapes as plain data, for mk_step.py (STEP needs a CAD kernel KiCad's Python lacks)

def mat(c):
    r, g, b, s = COL[c]
    return (f"appearance Appearance {{ material Material {{ diffuseColor {r} {g} {b} "
            f"specularColor {s} {s} {s} shininess {0.2 + s / 2:.2f} }} }}")

def box(x0, x1, y0, y1, z0, z1, c):
    """Box between footprint x0..x1, y0..y1 (mm, y down) and z0..z1 above the board."""
    PRIMS.append(["box", [x0, x1, y0, y1, z0, z1], c])
    cx, cy, cz = (x0 + x1) / 2 * MM, -(y0 + y1) / 2 * MM, (z0 + z1) / 2 * MM
    sx, sy, sz = abs(x1 - x0) * MM, abs(y1 - y0) * MM, abs(z1 - z0) * MM
    return (f"Transform {{ translation {cx:.4f} {cy:.4f} {cz:.4f} children [ Shape {{ {mat(c)} "
            f"geometry Box {{ size {sx:.4f} {sy:.4f} {sz:.4f} }} }} ] }}")

def cyl(axis, cx, cy, cz, r, length, c):
    """Cylinder centred at (cx, cy, cz) along 'x', 'y' (footprint y) or 'z'."""
    PRIMS.append(["cyl", [axis, cx, cy, cz, r, length], c])
    # KiCad reads no Cylinder node: a 24-sided prism as faces
    n, h = 24, length / 2
    def p(a, t):          # point at angle a, position t along the axis, in mm (footprint frame)
        u, v = r * math.cos(a), r * math.sin(a)
        x, y, z = {"x": (cx + t, cy + u, cz + v), "y": (cx + u, cy + t, cz + v), "z": (cx + u, cy + v, cz + t)}[axis]
        return f"{x * MM:.4f} {-y * MM:.4f} {z * MM:.4f}"
    pts = [p(2 * math.pi * i / n, -h) for i in range(n)] + [p(2 * math.pi * i / n, h) for i in range(n)]
    faces = [f"{i} {(i + 1) % n} {n + (i + 1) % n} {n + i} -1" for i in range(n)]
    faces.append(" ".join(str(i) for i in range(n)) + " -1")
    faces.append(" ".join(str(n + i) for i in reversed(range(n))) + " -1")
    return (f"Shape {{ {mat(c)} geometry IndexedFaceSet {{ solid FALSE coord Coordinate {{ point [ "
            + ", ".join(pts) + " ] } coordIndex [ " + " ".join(faces) + " ] } }")

def write(name, shapes):
    os.makedirs(OUT + "3d", exist_ok=True)
    os.makedirs(OUT + "scripts/build", exist_ok=True)
    json.dump({"colours": COL, "prims": PRIMS}, open(OUT + f"scripts/build/{name}.json", "w"))
    PRIMS.clear()
    open(OUT + f"3d/{name}.wrl", "w", encoding="utf-8", newline="\n").write(
        "#VRML V2.0 utf8\n# PiSCU-LAN block model, rough shape only\n" + "\n".join(shapes) + "\n")

def prism_y(poly, y0, y1, c):
    """Flat shape poly [(x, z), ...] (footprint x, height z, counter-clockwise) extruded from y0 to y1."""
    PRIMS.append(["prism_y", [[list(q) for q in poly], y0, y1], c])
    n = len(poly)
    pts = [f"{x * MM:.4f} {-y0 * MM:.4f} {z * MM:.4f}" for x, z in poly] + \
          [f"{x * MM:.4f} {-y1 * MM:.4f} {z * MM:.4f}" for x, z in poly]
    faces = [f"{i} {(i + 1) % n} {n + (i + 1) % n} {n + i} -1" for i in range(n)]
    faces.append(" ".join(str(i) for i in range(n)) + " -1")
    faces.append(" ".join(str(n + i) for i in reversed(range(n))) + " -1")
    return (f"Shape {{ {mat(c)} geometry IndexedFaceSet {{ solid FALSE convex FALSE coord Coordinate {{ point [ "
            + ", ".join(pts) + " ] } coordIndex [ " + " ".join(faces) + " ] } }")

# Mini-DIN-6 Kycon KMDGX-6S-BS, right angle, fully shielded. Sizes from the Kycon drawing
# KMDGX-xS-BS rev C6: body 14.0 wide, 12.9 deep, 13.0 high; plug side at -y (footprint front edge
# y -6.45: pin rows 8.5 and 11.0 behind it). Socket opening Ø9.4 (measured on the drawing), centre
# 6.5 above the board, key notch at the top. Pins and shield tabs 3.5 below the board.
md = [box(-7.0, 7.0, -6.45, 6.45, 0.0, 13.0, "metal"),
      cyl("y", 0, -6.5, 6.5, 4.7, 0.2, "black"),        # opening
      cyl("y", 0, -6.6, 6.5, 3.6, 0.2, "dark"),         # contact insert, set back in the real part
      box(-0.88, 0.88, -6.7, -6.5, 9.55, 11.2, "black")]  # key notch
for x, y in ((1.3, 2.05), (-1.3, 2.05), (3.4, 2.05), (-3.4, 2.05), (3.4, 4.55), (-3.4, 4.55)):
    md.append(cyl("z", x, y, -1.75, 0.35, 3.5, "metal"))
for x in (-6.8, 6.8):
    md.append(box(x - 0.15, x + 0.15, -1.75, -0.15, -3.5, 0.0, "metal"))   # shield tabs
md.append(box(-1.3, 1.3, -2.15, -1.35, -3.5, 0.0, "metal"))                # centre fork
write("MiniDIN-6_Kycon_KMDGX-6S-BS_Horizontal", md)

# MENTOR 1296.1004, from the Mentor catalogue "Miniatur Mehrfach-Lichtleiter, liegend Ø2mm" page 30.
# Dimensioned: 15.7 overall, 11.1 high, base 4.9 wide, light guide 1.95 wide, heads Ø1.95 at
# 2.54/5.08/7.62/10.16 above the board, head plane 5.08 in front of peg 2 (x 6.35), heads A = 2.8
# long, pegs Ø1.5 x 3.1. So: back x -1.47, head plane x 11.43, tips x 14.23.
# Measured on the drawing (about 0.1): black base 10.6 long x 3.1 high, guide back 0.5 in front of
# the base back, outer bend radius about 3.9. The slits between the four guides are left out.
# The top head is fed by LED 1 (x 0), the lowest by LED 4 (x 7.62).
BK, HP, TIP = -1.47, 11.43, 14.23
lg = [box(BK, BK + 10.6, -2.45, 2.45, 0.0, 3.1, "black")]
gx, R = BK + 0.5, 3.9
arc = [(gx + R - R * math.cos(math.pi / 2 * k / 8), 11.1 - R + R * math.sin(math.pi / 2 * k / 8)) for k in range(9)]
lg.append(prism_y([(gx, 3.1), (HP, 3.1), (HP, 11.1)] + arc[::-1][:-1] + [arc[0]], -0.975, 0.975, "clear"))
for z in (2.54, 5.08, 7.62, 10.16):
    lg.append(cyl("x", (HP + TIP - 0.4) / 2, 0, z, 0.975, TIP - 0.4 - HP, "clear"))
    lg.append(cyl("x", TIP - 0.2, 0, z, 0.65, 0.4, "clear"))          # rounded tip, as a step
for x, y in ((1.27, 2.05), (6.35, -2.05)):
    lg.append(cyl("z", x, y, -1.55, 0.75, 3.1, "black"))
write("Mentor_1296.1004", lg)

# Fair-Rite 2744555577: ferrite block 11 x 5 x 5 mm, wire ends at the short sides
write("Fair-Rite_2744555577", [box(-4.8, 4.8, -2.5, 2.5, 0.3, 5.0, "ferrite"),
                               box(-5.5, -4.8, -0.6, 0.6, 0.0, 4.0, "copper"),
                               box(4.8, 5.5, -0.6, 0.6, 0.0, 4.0, "copper"),
                               box(-5.5, -3.0, -0.6, 0.6, 0.0, 0.3, "copper"),
                               box(3.0, 5.5, -0.6, 0.6, 0.0, 0.3, "copper")])

# L1: shielded power inductor 12.7 x 10 mm, about 6 mm high, metal tabs at the short sides
write("L_12.7x10mm", [box(-6.35, 6.35, -5.0, 5.0, 0.0, 6.0, "dark"),
                      box(-6.6, -5.2, -1.15, 1.15, 0.0, 1.5, "metal"),
                      box(5.2, 6.6, -1.15, 1.15, 0.0, 1.5, "metal")])

# 0805 LED, pads along y: 2.0 x 1.25 mm, 0.8 mm high
write("LED_0805_Mentor", [box(-0.62, 0.62, -1.0, 1.0, 0.0, 0.5, "white"),
                          box(-0.55, 0.55, -0.7, 0.7, 0.5, 0.8, "led")])

# 40 mm fan, 10 mm high, on top of the board: frame with the hub in the middle
fan = []
for z0, z1 in ((0.0, 1.5), (8.5, 10.0)):   # the frame rims round the round air channel
    fan += [box(-20, 20, -20, -18.3, z0, z1, "dark"), box(-20, 20, 18.3, 20, z0, z1, "dark"),
            box(-20, -18.3, -20, 20, z0, z1, "dark"), box(18.3, 20, -20, 20, z0, z1, "dark")]
for x in (-20, 17):
    for y in (-20, 17):
        fan.append(box(x, x + 3, y, y + 3, 1.5, 8.5, "dark"))
fan.append(cyl("z", 0, 0, 5.0, 18.3, 7.0, "black"))
fan.append(cyl("z", 0, 0, 5.0, 10.0, 9.6, "dark"))
write("Fan_40mm", fan)

# Raspberry Pi (3B+/4/5 outline) for the exploded view: board 85 x 56 x 1.4, origin on the corner by
# hole H1, x along the header, y away from it; z = 0 is the top of the Pi board. Rough blocks only.
COL["pcb"] = (0.10, 0.45, 0.20, 0.2)
pi = [box(0, 85, 0, 56, -1.4, 0.0, "pcb"),
      box(7.1, 57.9, 1.0, 6.0, 0.0, 2.5, "black"),                 # 2x20 header: plastic, then the pins
      box(28.5 - 7.5, 28.5 + 7.5, 32.5 - 7.5, 32.5 + 7.5, 0.0, 1.4, "metal"),   # SoC
      box(44, 57, 26, 41, 0.0, 1.0, "dark"),                       # RAM
      box(70, 87.1, 2.5, 15.6, 0.0, 16.0, "metal"),                # USB, USB
      box(70, 87.1, 20.5, 33.6, 0.0, 16.0, "metal"),
      box(66, 87.1, 37.2, 53.2, 0.0, 13.5, "metal"),               # Ethernet
      box(6.5, 15.5, 52, 57.5, 0.0, 3.2, "metal"),                 # USB-C power
      box(22, 30, 51, 57.5, 0.0, 3.0, "metal"), box(35.5, 43.5, 51, 57.5, 0.0, 3.0, "metal"),  # micro-HDMI
      box(-3.0, 12.0, 22.5, 33.5, -2.4, -1.4, "dark")]             # micro SD card, about 3 mm out
for i in range(20):
    for y in (2.23, 4.77):
        x = 8.37 + 2.54 * i
        pi.append(box(x - 0.32, x + 0.32, y - 0.32, y + 0.32, 2.5, 8.5, "copper"))
write("RPi_block", pi)

# point every footprint at its model
for fn in os.listdir(OUT + "PiSCU.pretty"):
    name = fn[:-len(".kicad_mod")]
    path = OUT + "PiSCU.pretty/" + fn
    s = open(path, encoding="utf-8").read()
    if "(model " in s or not os.path.exists(OUT + f"3d/{name}.wrl"):
        continue
    s = s.rstrip()
    assert s.endswith(")")
    s = s[:-1].rstrip() + (f'\n  (model "${{KIPRJMOD}}/3d/{name}.wrl" (offset (xyz 0 0 0)) '
                           f'(scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))\n)\n')
    open(path, "w", encoding="utf-8", newline="\n").write(s)
print("3d models ok")
