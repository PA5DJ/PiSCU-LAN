#!/bin/sh
# Generates the schematic and board, then checks them. Needs KiCad 10 (KICAD_BIN to override).
set -e
cd "$(dirname "$0")"
BIN=${KICAD_BIN:-"/c/Program Files/KiCad/10.0/bin"}
python gen_sch.py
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
