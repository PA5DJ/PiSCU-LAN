"""PiSCU-LAN-HAT-print.step: the bare board as a solid, to 3D-print a dummy for a case or a test fit.

A printer makes holes smaller than drawn, and small ones not at all. So on a copy of the board
(build/print.kicad_pcb, the board itself is not touched):
- every pad hole and mounting hole is GROW mm wider (slots too, in both directions);
- the vias and the thermal vias in U1's pad are left out: 0.3 mm holes only print as dents;
- the mouse bites are left out: the break-off part prints as one with the board.
Run with KiCad's Python: "C:/Program Files/KiCad/10.0/bin/python.exe" print_step.py [GROW]
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pcbnew
from pcbnew import VECTOR2I, FromMM as MM, ToMM

from paths import BUILD, OUT

PROJECT = "PiSCU-LAN-HAT"
CLI = os.path.join(os.path.dirname(sys.executable), "kicad-cli.exe")
GROW = float(sys.argv[1]) if len(sys.argv) > 1 else 0.6  # mm on the diameter
VIA_LIKE = 0.5  # mm: pad holes smaller than this are left out, as the vias


def main():
    board = pcbnew.LoadBoard(OUT + PROJECT + ".kicad_pcb")
    # Vias first: once a footprint is removed, KiCad 10's Python can no longer list the tracks.
    vias = [t for t in board.GetTracks() if t.GetClass() == "PCB_VIA"]
    for v in vias:
        board.Remove(v)
    for fp in [f for f in board.GetFootprints() if f.GetReference().startswith("MB")]:
        board.Remove(fp)
    sizes = {}
    for pad in board.GetPads():
        dx, dy = pad.GetDrillSize().x, pad.GetDrillSize().y  # copies: the vector changes with the pad
        if dx <= 0:
            continue
        key = f"{ToMM(dx):.2f}" + (f"x{ToMM(dy):.2f}" if dy != dx else "")
        if max(dx, dy) < MM(VIA_LIKE):  # thermal vias in a pad: closed, like the vias
            pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
            pad.SetDrillSize(VECTOR2I(0, 0))
            to = "dicht"
        else:
            pad.SetDrillSize(VECTOR2I(dx + MM(GROW), dy + MM(GROW)))
            to = f"{ToMM(dx + MM(GROW)):.2f}" + (f"x{ToMM(dy + MM(GROW)):.2f}" if dy != dx else "")
        sizes.setdefault((key, to), []).append(pad.GetParentFootprint().GetReference())
    copy = BUILD + "print.kicad_pcb"
    pcbnew.SaveBoard(copy, board)

    step = OUT + PROJECT + "-print.step"
    subprocess.run([CLI, "pcb", "export", "step", "--board-only", "--force", "-o", step, copy],
                   check=True, capture_output=True)
    print(f"{len(vias)} vias left out; holes {GROW} mm wider (in mm):")
    for (a, b), refs in sorted(sizes.items(), key=lambda kv: float(kv[0][0].split("x")[0])):
        print(f"  {a:>10} -> {b:<10} {len(refs):3d}x  {' '.join(sorted(set(refs)))}")
    print("saved", step)


if __name__ == "__main__":
    main()
