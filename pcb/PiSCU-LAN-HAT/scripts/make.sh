#!/bin/sh
# Generates the schematic and board, then checks them. Needs KiCad 10 (KICAD_BIN to override).
set -e
cd "$(dirname "$0")"
BIN=${KICAD_BIN:-"/c/Program Files/KiCad/10.0/bin"}
python gen_sch.py
"$BIN/python.exe" mk_fp.py
"$BIN/python.exe" mk_3d.py
python placement.py
"$BIN/kicad-cli.exe" sch export netlist -o build/net.net ../PiSCU-LAN-HAT.kicad_sch > /dev/null
python checknet.py | head -1
"$BIN/python.exe" gen_pcb.py | tail -1
"$BIN/kicad-cli.exe" sch erc --severity-all --format json -o build/erc.json ../PiSCU-LAN-HAT.kicad_sch > /dev/null
"$BIN/kicad-cli.exe" pcb drc --severity-all --schematic-parity --format json -o build/drc.json ../PiSCU-LAN-HAT.kicad_pcb > /dev/null
python report.py
# Fabrication files, BOM, schematic PDF and renders
python bom.py
cd ..
rm -rf fabricage && mkdir fabricage
"$BIN/kicad-cli.exe" pcb export gerbers -o fabricage/ \
  -l F.Cu,B.Cu,F.Paste,B.Paste,F.Silkscreen,B.Silkscreen,F.Mask,B.Mask,Edge.Cuts PiSCU-LAN-HAT.kicad_pcb > /dev/null
"$BIN/kicad-cli.exe" pcb export drill --format excellon -o fabricage/ PiSCU-LAN-HAT.kicad_pcb > /dev/null
"$BIN/kicad-cli.exe" pcb export pos --format csv --units mm --side both -o fabricage/PiSCU-LAN-HAT-pos.csv PiSCU-LAN-HAT.kicad_pcb > /dev/null
rm -f PiSCU-LAN-HAT-gerbers.zip
python -c "import shutil; shutil.make_archive('PiSCU-LAN-HAT-gerbers', 'zip', 'fabricage')"
"$BIN/kicad-cli.exe" sch export pdf -o PiSCU-LAN-HAT-schema.pdf PiSCU-LAN-HAT.kicad_sch > /dev/null
"$BIN/kicad-cli.exe" pcb render --side top --width 1600 --height 1100 --quality high -o render-boven.png PiSCU-LAN-HAT.kicad_pcb > /dev/null
"$BIN/kicad-cli.exe" pcb render --side bottom --width 1600 --height 1100 --quality high -o render-onder.png PiSCU-LAN-HAT.kicad_pcb > /dev/null
ls fabricage
# 3D views: the front with the connectors and the light guide, and from below at an angle
"$BIN/kicad-cli.exe" pcb render --side right --zoom 2.2 --pan " -2.45,-1,0" --width 1600 --height 1000 --quality high -o render-voor.png PiSCU-LAN-HAT.kicad_pcb > /dev/null
"$BIN/kicad-cli.exe" pcb render --side bottom --rotate 50,0,-30 --zoom 1.1 --width 1600 --height 1100 --quality high -o render-schuin.png PiSCU-LAN-HAT.kicad_pcb > /dev/null
"$BIN/kicad-cli.exe" pcb render --side top --rotate 310,0,30 --zoom 1.1 --width 1600 --height 1100 --quality high -o render-fan.png PiSCU-LAN-HAT.kicad_pcb > /dev/null
# exploded view: fan, HAT and a block model of the Pi
cd scripts && "$BIN/python.exe" exploded.py && cd ..
# bare board for 3D printing, holes 0.6 mm wider (print_step.py takes another value)
cd scripts && "$BIN/python.exe" print_step.py 2>&1 | grep -v -i "swig\|leak" && cd ..
# the board with all parts as a mesh (VRML, mm) for drawing an enclosure
"$BIN/kicad-cli.exe" pcb export vrml --units mm -o PiSCU-LAN-HAT-3d.wrl PiSCU-LAN-HAT.kicad_pcb > /dev/null
# the same as STEP, with STEP versions of our models (needs Python with cadquery-ocp: set OCP_PYTHON).
# Origin: the Pi corner by hole H1 (as in placement.py), x along the header
if [ -n "$OCP_PYTHON" ]; then
  cd scripts && "$OCP_PYTHON" mk_step.py > /dev/null && cd ..
  "$BIN/kicad-cli.exe" pcb export step --subst-models --user-origin 100x100mm -f -o PiSCU-LAN-HAT-3d.step PiSCU-LAN-HAT.kicad_pcb 2>&1 | grep -i "could not\|not found" || true
fi
