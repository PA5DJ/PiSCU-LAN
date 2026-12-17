"""3D renders of the HAT on a Raspberry Pi 5: render-met-pi-*.png.

KiCad has no 3D model of a Pi 4 or 5, so this writes a simple one (build/pi5.wrl):
the board, the 40-pin header, Ethernet and USB, the SoC, USB-C, micro HDMI and the
11 mm standoffs, after Raspberry Pi's mechanical drawing (approximate, for a look only).
It goes on a copy of the board (build/render.kicad_pcb), not on the board itself.
Run with KiCad's Python: "C:/Program Files/KiCad/10.0/bin/python.exe" render_pi.py
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pcbnew
from pcbnew import VECTOR2I, FromMM as MM

from paths import BUILD, OUT

PROJECT = "PiSCU-LAN-HAT"
CLI = os.path.join(os.path.dirname(sys.executable), "kicad-cli.exe")
OX, OY = 100.0, 100.0  # where the Pi's corner (holes side, header edge) is on the board
HAT = 1.6              # board thickness
STANDOFF = 11.0        # between the Pi's top and the HAT's underside
PI_TOP = -(HAT + STANDOFF)  # z of the Pi's top surface, from the HAT's top surface
PI = 1.4               # the Pi's thickness

# Boxes in the Pi frame: x along the 85 mm side, y from the header edge, z up from the Pi's top.
# (name, x1, y1, z1, x2, y2, z2, colour)
GREEN, BLACK, METAL, GOLD, DARK, BRASS, BLUE, WHITE = (
    (0.05, 0.38, 0.17), (0.08, 0.08, 0.08), (0.78, 0.78, 0.80), (0.85, 0.68, 0.25),
    (0.18, 0.18, 0.20), (0.80, 0.62, 0.25), (0.15, 0.35, 0.80), (0.92, 0.92, 0.90))
BOXES = [
    ("board", 0, 0, -PI, 85, 56, 0, GREEN),
    ("header", 7.1, 1.0, 0, 57.9, 6.0, 2.5, BLACK),
    ("ethernet", 65.0, 2.25, 0, 87.0, 18.25, 13.5, METAL),
    ("usb3", 68.5, 22.2, 0, 87.0, 36.0, 16.0, METAL),
    ("usb3-tongue", 86.0, 23.8, 2.2, 87.05, 34.4, 13.8, BLUE),
    ("usb2", 68.5, 40.1, 0, 87.0, 53.9, 16.0, METAL),
    ("usb2-tongue", 86.0, 41.7, 2.2, 87.05, 52.3, 13.8, BLACK),
    ("soc", 22.0, 20.0, 0, 39.0, 37.0, 1.2, DARK),
    ("rp1", 54.0, 24.0, 0, 61.0, 31.0, 1.0, DARK),
    ("ram", 41.0, 20.5, 0, 52.0, 32.5, 1.0, DARK),
    ("usb-c", 7.4, 49.0, 0, 16.4, 57.3, 3.2, METAL),
    ("hdmi0", 22.6, 50.5, 0, 29.6, 57.3, 3.0, METAL),
    ("hdmi1", 36.1, 50.5, 0, 43.1, 57.3, 3.0, METAL),
    ("fan-connector", 63.0, 4.0, 0, 66.0, 8.0, 2.0, WHITE),
    ("sd-card", -3.0, 22.5, -PI - 1.0, 12.0, 33.5, -PI, DARK),   # micro SD, about 3 mm out
]
PINS = [(7.1 + 1.27 + 2.54 * i, y) for i in range(20) for y in (2.23 + 0.04, 4.77)]
HOLES = [(3.5, 3.5), (61.5, 3.5), (3.5, 52.5), (61.5, 52.5)]
# The mini-DIN has no 3D model in its footprint: a plain body under the HAT
MINIDIN = ("mini-din", 73.6, -22.0, -HAT - 12.5, 87.5, -7.0, -HAT, BLACK)


def vrml(boxes, cylinders):
    """VRML 2 in KiCad's units (0.1 inch), x right, y up (the board's -y), z up."""
    u = 1 / 2.54
    out = ["#VRML V2.0 utf8"]
    for name, x1, y1, z1, x2, y2, z2, (r, g, b) in boxes:
        cx, cy, cz = (x1 + x2) / 2, -(y1 + y2) / 2, (z1 + z2) / 2
        out.append(f"Transform {{ translation {cx*u:.4f} {cy*u:.4f} {cz*u:.4f} children Shape {{"
                   f" appearance Appearance {{ material Material {{ diffuseColor {r} {g} {b} specularColor 0.2 0.2 0.2 }} }}"
                   f" geometry Box {{ size {abs(x2-x1)*u:.4f} {abs(y2-y1)*u:.4f} {abs(z2-z1)*u:.4f} }} }} }}")
    for x, y, z1, z2, radius, (r, g, b) in cylinders:
        out.append(f"Transform {{ translation {x*u:.4f} {-y*u:.4f} {(z1+z2)/2*u:.4f} rotation 1 0 0 1.5708 children Shape {{"
                   f" appearance Appearance {{ material Material {{ diffuseColor {r} {g} {b} specularColor 0.4 0.4 0.4 }} }}"
                   f" geometry Cylinder {{ radius {radius*u:.4f} height {(z2-z1)*u:.4f} }} }} }}")
    return "\n".join(out) + "\n"


def main():
    # The Pi, its parts raised to their place under the HAT
    shift = lambda b: (b[0], b[1], b[2], b[3] + PI_TOP, b[4], b[5], b[6] + PI_TOP, b[7])
    boxes = [shift(b) for b in BOXES] + [MINIDIN]
    cylinders = [(x, y, PI_TOP + 2.5, PI_TOP + 8.5 + 2.5, 0.32, GOLD) for x, y in PINS]
    cylinders += [(x, y, PI_TOP, -HAT, 2.4, BRASS) for x, y in HOLES]  # standoffs
    model = BUILD + "pi5.wrl"
    open(model, "w", encoding="utf-8").write(vrml(boxes, cylinders))

    board = pcbnew.LoadBoard(OUT + PROJECT + ".kicad_pcb")
    fp = pcbnew.FOOTPRINT(board)
    fp.SetReference("PI"); fp.Reference().SetVisible(False); fp.Value().SetVisible(False)
    fp.SetAttributes(pcbnew.FP_BOARD_ONLY | pcbnew.FP_EXCLUDE_FROM_BOM | pcbnew.FP_EXCLUDE_FROM_POS_FILES)
    m = pcbnew.FP_3DMODEL()
    m.m_Filename = model
    fp.Models().append(m)
    fp.SetPosition(VECTOR2I(MM(OX), MM(OY)))
    board.Add(fp)
    copy = OUT + "render-tmp.kicad_pcb"  # beside the board: ${KIPRJMOD}/3d must find the models
    pcbnew.SaveBoard(copy, board)

    views = {
        "voor": ["--rotate", "302,0,230", "--zoom", "0.7"],   # from above, the ports and connectors in front
        "zij": ["--rotate", "280,0,270", "--zoom", "0.85"],    # low, at the ports and the mini-DIN
        "achter": ["--rotate", "255,0,50", "--zoom", "1.0"],   # from below, the SD card and the light guide
    }
    for name, args in views.items():
        png = OUT + f"render-met-pi-{name}.png"
        subprocess.run([CLI, "pcb", "render", "--quality", "high", "--perspective", "--floor",
                        "--width", "1600", "--height", "1100", *args, "-o", png, copy],
                       check=True, capture_output=True)
        print("saved", png)
    for ext in (".kicad_pcb", ".kicad_prl", ".kicad_pro"):
        if os.path.exists(OUT + "render-tmp" + ext):
            os.remove(OUT + "render-tmp" + ext)


if __name__ == "__main__":
    main()
