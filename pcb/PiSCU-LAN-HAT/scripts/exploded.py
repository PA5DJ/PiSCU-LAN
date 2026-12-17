"""Exploded view: the fan lifted off the HAT, the Pi below it, rendered with kicad-cli.
Works on a copy of the board in build/, with absolute model paths; the real board is left as it is.
Run with KiCad's python, after make.sh."""
import os, subprocess, sys
import pcbnew
from paths import OUT, BUILD

FAN_UP = 12.0          # mm the fan is lifted above its place on the board
PI_DOWN = 13.0 + 22.0  # Pi top 13 mm under the top of the HAT when assembled, plus the gap of the view

src = OUT + "PiSCU-LAN-HAT.kicad_pcb"
dst = BUILD + "exploded.kicad_pcb"
board = pcbnew.LoadBoard(src)
pi = pcbnew.FOOTPRINT(board)
pi.SetReference("PI"); pi.Reference().SetVisible(False); pi.Value().SetVisible(False)
pi.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(100.0), pcbnew.FromMM(100.0)))
m = pcbnew.FP_3DMODEL(); m.m_Filename = OUT + "3d/RPi_block.wrl"
m.m_Offset = pcbnew.VECTOR3D(0, 0, -PI_DOWN)
pi.Add3DModel(m)
pi.SetAttributes(pcbnew.FP_BOARD_ONLY | pcbnew.FP_EXCLUDE_FROM_BOM | pcbnew.FP_EXCLUDE_FROM_POS_FILES)
board.Add(pi)
board.Save(dst)
# the model paths and the fan's lift in the saved text: the python API hands out copies of the models
import re
t = open(dst, encoding="utf-8").read().replace("${KIPRJMOD}/", OUT)
t, n = re.subn(r'(\(model "[^"]*Fan_40mm\.wrl"\s*\(offset\s*\(xyz) 0 0 0\)', rf'\1 0 0 {FAN_UP})', t)
assert n == 1, n
open(dst, "w", encoding="utf-8", newline="\n").write(t)
cli = os.environ.get("KICAD_BIN", "C:/Program Files/KiCad/10.0/bin") + "/kicad-cli.exe"
rot = sys.argv[1] if len(sys.argv) > 1 else "278,0,40"
subprocess.run([cli, "pcb", "render", "--side", "top", "--rotate", rot, "--zoom", "0.8", "--width", "1600",
                "--height", "1300", "--quality", "high", "--background", "opaque", "--floor", "-o", OUT + "render-exploded.png", dst],
               check=True, stdout=subprocess.DEVNULL)
print("render-exploded.png ok")
