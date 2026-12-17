"""Simple block models (VRML) for the footprints in PiSCU.pretty, so the renders show the parts.

These are rough shapes from the catalogue sizes, not manufacturer models: good enough to see
whether parts fit and where they stick out, not for a mechanical check to a tenth of a millimetre.
Footprint coordinates in mm (y down, as in the footprint); z up from the board.
The models go in 3d/ and every footprint gets a (model ...) line pointing there."""
import os, math
from paths import OUT

MM = 1 / 2.54          # KiCad VRML unit is 0.1 inch

COL = {"metal": (0.78, 0.79, 0.80, 0.6), "black": (0.08, 0.08, 0.08, 0.2), "ferrite": (0.25, 0.25, 0.27, 0.3),
       "copper": (0.85, 0.50, 0.25, 0.6), "clear": (0.80, 0.88, 0.95, 0.5), "white": (0.95, 0.95, 0.92, 0.2),
       "led": (0.3, 0.9, 0.3, 0.3), "dark": (0.18, 0.18, 0.18, 0.2)}

def mat(c):
    r, g, b, s = COL[c]
    return (f"appearance Appearance {{ material Material {{ diffuseColor {r} {g} {b} "
            f"specularColor {s} {s} {s} shininess {0.2 + s / 2:.2f} }} }}")

def box(x0, x1, y0, y1, z0, z1, c):
    """Box between footprint x0..x1, y0..y1 (mm, y down) and z0..z1 above the board."""
    cx, cy, cz = (x0 + x1) / 2 * MM, -(y0 + y1) / 2 * MM, (z0 + z1) / 2 * MM
    sx, sy, sz = abs(x1 - x0) * MM, abs(y1 - y0) * MM, abs(z1 - z0) * MM
    return (f"Transform {{ translation {cx:.4f} {cy:.4f} {cz:.4f} children [ Shape {{ {mat(c)} "
            f"geometry Box {{ size {sx:.4f} {sy:.4f} {sz:.4f} }} }} ] }}")

def cyl(axis, cx, cy, cz, r, length, c):
    """Cylinder centred at (cx, cy, cz) along 'x', 'y' (footprint y) or 'z'."""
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
    open(OUT + f"3d/{name}.wrl", "w", encoding="utf-8", newline="\n").write(
        "#VRML V2.0 utf8\n# PiSCU-LAN block model, rough shape only\n" + "\n".join(shapes) + "\n")

# Mini-DIN-6 Kycon KMDGX-6S-BS, right angle, shielded: body 14.0 x 12.9 mm, about 13 mm high,
# plug side at -y. Socket opening about 9.5 mm across, centre about 6.5 mm above the board.
md = [box(-7.0, 7.0, -6.45, 6.45, 0.0, 13.0, "metal"),
      cyl("y", 0, -6.55, 6.5, 4.75, 0.3, "black"),
      cyl("y", 0, -6.75, 6.5, 3.6, 0.3, "dark"),
      box(-1.6, 1.6, -6.8, -6.4, 3.6, 5.0, "metal")]   # key
write("MiniDIN-6_Kycon_KMDGX-6S-BS_Horizontal", md)

# MENTOR 1296.1004: body x -1.56..9.1, y +-2.45, 11.1 mm high; four round heads Ø1.95 mm, 2.54 mm apart
# one above the other, out at +x to 14.14 mm. The top head is fed by LED 1 (x 0), the lowest by LED 4.
lg = [box(-1.56, 9.1, -2.45, 2.45, 0.0, 11.1, "clear")]
for i in range(4):
    z = 11.1 - 1.0 - i * 2.54
    lg.append(cyl("x", (9.1 + 14.14) / 2, 0, z, 0.975, 14.14 - 9.1, "clear"))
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
