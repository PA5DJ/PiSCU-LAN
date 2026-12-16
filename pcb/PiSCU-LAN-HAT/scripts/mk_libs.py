import re, uuid
from paths import OUT, SYMBOLS
def U(): return str(uuid.uuid4())
# ---------- footprint ----------
pads=[("1",1.3,2.05),("2",-1.3,2.05),("3",3.4,2.05),("4",-3.4,2.05),("5",3.4,4.55),("6",-3.4,4.55)]
L=[]
L.append('(footprint "MiniDIN-6_Kycon_KMDGX-6S-BS_Horizontal" (version 20221018) (generator pcbnew)')
L.append('  (layer "F.Cu")')
L.append('  (descr "Mini-DIN 6 female, right angle, fully shielded, Kycon KMDGX-6S-BS. Front (plug side) at -Y. Shield tabs plated and tied to pad SH. CHECK against current datasheet before ordering.")')
L.append('  (tags "mini-din ps2 kycon")')
L.append('  (attr through_hole)')
L.append('  (fp_text reference "REF**" (at 0 -8) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))')
L.append('  (fp_text value "KMDGX-6S-BS" (at 0 8) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))')
L.append('  (fp_text user "${REFERENCE}" (at 0 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))')
L.append('  (fp_text user "FRONT" (at 0 -5.4) (layer "F.Fab") (effects (font (size 0.8 0.8) (thickness 0.12))))')
def line(a,b,layer,w):
    L.append(f'  (fp_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (stroke (width {w}) (type solid)) (layer "{layer}"))')
def rect(x1,y1,x2,y2,layer,w):
    for a,b in [((x1,y1),(x2,y1)),((x2,y1),(x2,y2)),((x2,y2),(x1,y2)),((x1,y2),(x1,y1))]: line(a,b,layer,w)
rect(-7,-6.45,7,6.45,"F.Fab",0.1)
rect(-7.5,-6.95,7.5,6.95,"F.CrtYd",0.05)
# silk, avoid pads
line((-7.11,-6.56),(7.11,-6.56),"F.SilkS",0.12); line((-7.11,6.56),(7.11,6.56),"F.SilkS",0.12)
line((-7.11,-6.56),(-7.11,-3.4),"F.SilkS",0.12); line((7.11,-6.56),(7.11,-3.4),"F.SilkS",0.12)
line((-7.11,1.4),(-7.11,6.56),"F.SilkS",0.12); line((7.11,1.4),(7.11,6.56),"F.SilkS",0.12)
for n,x,y in pads:
    shape="rect" if n=="1" else "circle"
    L.append(f'  (pad "{n}" thru_hole {shape} (at {x} {y}) (size 1.6 1.6) (drill 0.9) (layers "*.Cu" "*.Mask"))')
for x in (-7,7):
    L.append(f'  (pad "SH" thru_hole oval (at {x} -1) (size 1.3 4.2) (drill oval 0.7 3.6) (layers "*.Cu" "*.Mask"))')
L.append('  (pad "" np_thru_hole oval (at 0 -1.75 90) (size 0.7 3.6) (drill oval 0.7 3.6) (layers "*.Cu" "*.Mask"))')
L.append(')')
open(OUT+"PiSCU.pretty/MiniDIN-6_Kycon_KMDGX-6S-BS_Horizontal.kicad_mod","w").write("\n".join(L)+"\n")
# ---------- symbol ----------
s=open(SYMBOLS + 'Connector.kicad_sym', encoding='utf-8').read()
i=s.find('(symbol "Mini-DIN-6"'); j=s.find('\n  (symbol "',i+10)
blk=s[i:j]
blk=blk.replace('"Mini-DIN-6','"Mini-DIN-6_Shield')
blk=blk.replace('(property "Footprint" ""','(property "Footprint" "PiSCU:MiniDIN-6_Kycon_KMDGX-6S-BS_Horizontal"')
blk=blk.replace('6-pin Mini-DIN connector','6-pin Mini-DIN connector with shield pin')
# add shield pin in unit _1_1 : put before last closing of the _1_1 sub symbol
k=blk.rfind('(pin ')
endpin=blk.find('\n',blk.find('(number',k))
endpin=blk.find(')',blk.find(')',blk.find('(number',k))+1)
# simpler: insert a new pin right after the "(symbol "Mini-DIN-6_Shield_1_1"" opener
o=blk.find('(symbol "Mini-DIN-6_Shield_1_1"'); o=blk.find('\n',o)
pin='\n      (pin passive line (at 0 -7.62 90) (length 2.54)\n        (name "SH" (effects (font (size 1.27 1.27))))\n        (number "SH" (effects (font (size 1.27 1.27))))\n      )'
blk=blk[:o]+pin+blk[o:]
lib='(kicad_symbol_lib (version 20220914) (generator kicad_symbol_editor)\n  '+blk.rstrip()+'\n)\n'
open(OUT+"PiSCU.kicad_sym","w").write(lib)
open(OUT+"sym-lib-table","w").write('(sym_lib_table\n  (lib (name "PiSCU")(type "KiCad")(uri "${KIPRJMOD}/PiSCU.kicad_sym")(options "")(descr "PiSCU-LAN HAT"))\n)\n')
open(OUT+"fp-lib-table","w").write('(fp_lib_table\n  (lib (name "PiSCU")(type "KiCad")(uri "${KIPRJMOD}/PiSCU.pretty")(options "")(descr "PiSCU-LAN HAT"))\n)\n')
print(blk[:400]); print("...")
