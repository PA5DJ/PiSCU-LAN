import uuid, json
from sexp import lib_symbol, pins, dump
from design import PARTS, PROJECT, DNP

from paths import OUT, BUILD
EXTRA = {"PiSCU": OUT + "PiSCU.kicad_sym"}
U = lambda: str(uuid.uuid4())
ROOT = U()
G = 1.27

def snap(v):
    return round(round(v / G) * G, 4)

# placement of symbols on A3 sheet (x, y, rotation)
POS = {
 "J1": (70, 120, 0),
 # signal block
 "J2": (150, 62, 0),
 "D6": (185, 50, 0), "C13": (205, 50, 0), "FB3": (225, 45, 90), "R1": (250, 45, 90), "C15": (275, 50, 0),
 "D5": (185, 80, 0), "C12": (205, 80, 0), "FB2": (225, 75, 90), "R2": (250, 75, 90), "C14": (275, 80, 0),
 "D11": (185, 110, 0), "C19": (205, 110, 0), "FB4": (225, 105, 90), "R15": (250, 105, 90), "C20": (275, 110, 0),
 "JP5": (300, 100, 0), "JP6": (325, 100, 0), "JP7": (350, 100, 0),
 # power block (row at y=200)
 "J3": (40, 200, 0), "F1": (70, 195, 90), "Q1": (95, 195, 270), "R4": (95, 225, 0),
 "D1": (110, 215, 0), "D2": (125, 215, 0), "FB1": (145, 195, 90),
 "C1": (165, 215, 0), "C2": (180, 215, 0), "C3": (195, 215, 0), "C4": (210, 215, 0),
 "R5": (225, 205, 0), "R6": (225, 230, 0), "R10": (240, 245, 0),
 "U1": (265, 215, 0),
 "C5": (300, 195, 0), "D7": (305, 235, 0),
 "L1": (330, 200, 90),
 "R11": (255, 250, 0), "C16": (255, 265, 0), "C17": (270, 255, 0),
 "R7": (345, 215, 0), "R8": (345, 240, 0), "C11": (360, 215, 0),
 "C7": (368, 222, 0), "C8": (384, 222, 0), "C9": (400, 222, 0), "C10": (384, 245, 0), "C18": (400, 245, 0),
 "D3": (372, 265, 0),
 # status LEDs
 "R9": (300, 60, 0), "D4": (300, 78, 90), "R12": (320, 60, 0), "D8": (320, 78, 90),
 "R13": (340, 60, 0), "D9": (340, 78, 90), "R14": (360, 60, 0), "D10": (360, 78, 90), "LP1": (385, 62, 0),
 "H1": (300, 120, 0), "H2": (315, 120, 0), "H3": (330, 120, 0), "H4": (345, 120, 0),
 "H5": (360, 120, 0), "H6": (375, 120, 0), "FAN1": (390, 120, 0),
 # fan
 "J4": (390, 160, 180), "Q2": (355, 165, 0), "R16": (325, 165, 90), "R17": (340, 180, 0), "R18": (355, 145, 90),
}
POWER_NETS = {"GND": "power:GND", "+5V": "power:+5V"}

lib_syms = {}
items = []      # schematic items (strings)
sym_uuid = {}
pwr_n = [0]

def rot(px, py, r):
    # symbol coords (y up) -> schematic offset (y down), rotation r CCW
    import math
    a = math.radians(r)
    x = px * math.cos(a) - py * math.sin(a)
    y = px * math.sin(a) + py * math.cos(a)
    return x, -y

def dirvec(angle, r):
    # pin angle points from connection point toward body; stub goes opposite
    import math
    a = math.radians(angle + r)
    dx, dy = math.cos(a), math.sin(a)
    return -dx, dy   # opposite, and y flipped

def label(net, x, y, dx, dy):
    if dx < -0.5: ang, just = 180, "right"
    elif dx > 0.5: ang, just = 0, "left"
    elif dy < -0.5: ang, just = 90, "left"
    else: ang, just = 270, "right"
    items.append(f'(label "{net}" (at {x} {y} {ang}) (fields_autoplaced) '
                 f'(effects (font (size 1.27 1.27)) (justify {just} bottom)) (uuid {U()}))')

def power(net, x, y, dx=0, dy=1):
    lid = POWER_NETS.get(net, "power:PWR_FLAG")
    if lid not in lib_syms:
        lib_syms[lid] = lib_symbol(lid)
    pwr_n[0] += 1
    ref = f"#PWR{pwr_n[0]:03d}" if lid != "power:PWR_FLAG" else f"#FLG{pwr_n[0]:03d}"
    # GND points down, +5V points up
    r = 0
    if lid == "power:GND":
        r = 90 if dx > 0.5 else 270 if dx < -0.5 else (180 if dy < -0.5 else 0)
    elif lid == "power:+5V":
        r = 270 if dx > 0.5 else 90 if dx < -0.5 else (180 if dy > 0.5 else 0)
    u = U()
    val = net if lid != "power:PWR_FLAG" else "PWR_FLAG"
    items.append(f'''(symbol (lib_id "{lid}") (at {x} {y} {r}) (unit 1) (in_bom no) (on_board yes) (dnp no) (uuid {u})
  (property "Reference" "{ref}" (at {x} {y+3} 0) (effects (font (size 1.27 1.27)) hide))
  (property "Value" "{val}" (at {x + (8.5 if (dx>0.5) else -4.5 if dx<-0.5 else 0)} {y + (0 if abs(dx)>0.5 else (3.81 if lid=='power:GND' else -3.81))} {90 if abs(dx)>0.5 else 0}) (effects (font (size 1.27 1.27)){" (justify right)" if abs(dx)>0.5 else ""}))
  (property "Footprint" "" (at {x} {y} 0) (effects (font (size 1.27 1.27)) hide))
  (property "Datasheet" "" (at {x} {y} 0) (effects (font (size 1.27 1.27)) hide))
  (pin "1" (uuid {U()}))
  (instances (project "{PROJECT}" (path "/{ROOT}" (reference "{ref}") (unit 1)))))''')

def wire(x1, y1, x2, y2):
    items.append(f'(wire (pts (xy {x1} {y1}) (xy {x2} {y2})) (stroke (width 0) (type default)) (uuid {U()}))')

def noconnect(x, y):
    items.append(f'(no_connect (at {x} {y}) (uuid {U()}))')

for ref, (lid, val, fp, pmap, extra) in PARTS.items():
    if lid not in lib_syms:
        lib_syms[lid] = lib_symbol(lid, EXTRA)
    sym = lib_syms[lid]
    x0, y0, r = POS[ref]
    x0, y0 = snap(x0), snap(y0)
    u = U(); sym_uuid[ref] = u
    plist = pins(sym)
    props = [("Reference", ref), ("Value", val), ("Footprint", fp), ("Datasheet", "~")]
    for k, v in extra.items():
        props.append((k, v))
    ptxt = ""
    for i, (k, v) in enumerate(props):
        hide = "" if k in ("Reference", "Value") else " hide"
        dy = -5.08 - 0 if k == "Reference" else (5.08 if k == "Value" else 0)
        if ref == "J1":
            dy = {"Reference": -30, "Value": 30}.get(k, 0)
        if ref == "U1":
            dy = {"Reference": -12.7, "Value": -10.16}.get(k, 0)
        ptxt += f'\n  (property "{k}" "{v}" (at {x0 + (3.81 if r in (0,180) and ref not in ("J1","U1","J2") else 0)} {y0+dy} 0) (effects (font (size 1.27 1.27)){hide}))'
    pintxt = "".join(f'\n  (pin "{p[0]}" (uuid {U()}))' for p in plist)
    dnp = "yes" if ref in DNP else "no"
    items.append(f'(symbol (lib_id "{lid}") (at {x0} {y0} {r}) (unit 1) (in_bom {"no" if ref.startswith("H") else "yes"}) (on_board yes) (dnp {dnp}) (uuid {u}){ptxt}{pintxt}\n  (instances (project "{PROJECT}" (path "/{ROOT}" (reference "{ref}") (unit 1)))))')
    done = set()
    for num, px, py, ang, nm, hidden in plist:
        ox, oy = rot(px, py, r)
        cx, cy = round(x0 + ox, 3), round(y0 + oy, 3)
        if (cx, cy) in done:
            continue
        done.add((cx, cy))
        net = pmap.get(num, None) if pmap else None
        if num not in pmap and lid != "Mechanical:MountingHole":
            raise SystemExit(f"pin {num} of {ref} not in map")
        if net is None:
            if lid != "Mechanical:MountingHole":
                noconnect(cx, cy)
            continue
        dx, dy = dirvec(ang, r)
        L = 2.54
        ex, ey = round(cx + dx * L, 3), round(cy + dy * L, 3)
        wire(cx, cy, ex, ey)
        if net in POWER_NETS:
            if net == "+5V" and dy > 0.5:   # pointing down: extend to put arrow nicely
                pass
            power(net, ex, ey, dx, dy)
        else:
            label(net, ex, ey, dx, dy)

# PWR_FLAGs
for i, net in enumerate(["GND", "+5V", "VIN", "VIN_RAW"]):
    x, y = snap(40 + i * 25), snap(270)
    power("PWR_FLAG", x, y)
    wire(x, y, x, y + 2.54)
    if net in POWER_NETS:
        power(net, x, y + 2.54)
    else:
        label(net, x, y + 2.54, 0, 1)

notes = [
 (20, 20, "PiSCU-LAN HAT  -  scope-kabel FTDX10/FTDX101 (ACC) + 13.8V -> 5V voeding voor Raspberry Pi 3B+/4/5"),
 (20, 26, "Mini-DIN-6 J2: 1=GND(ACC2) 2=DATA2(ACC4) 3=CLOCK(ACC5) 4=CS(ACC6, alleen via JP7) 5/6 = niet aangesloten (lus ACC11-12 in de stekker). ACC pin 8 (13.8V) NOOIT aansluiten."),
 (20, 32, "Scope op elke Pi (3B+, 4, 5, Zero 2 W) dezelfde pinnen: CLOCK -> pin 12 (GPIO18), DATA2 -> pin 38 (GPIO20), GND. Geen jumpers."),
 (295, 140, "Fan 40 mm (4-draads, 5 V) op het afbreekdeel: PWM pin 33 (GPIO13) via Q2 open-drain, dus omgekeerd: GPIO laag = vol toeren. Tacho pin 31 (GPIO6), interne pull-up."),
 (20, 50, "Pi 5 met CS (bedrading van voor dec. 2026): JP5 en JP6 op 2-3 (in plaats van 1-2) en JP7 dicht -> CLOCK pin 22 (GPIO25), DATA pin 16 (GPIO23), CS pin 18 (GPIO24)."),
 (20, 38, "De heartbeat-lus ACC11<->ACC12 zit in de ACC-stekker; mini-DIN pin 5 en 6 zijn op de print niet aangesloten. Pi-pinnen 35 en 40 blijven vrij (PCM)."),
 (20, 44, "Voeding via GPIO pin 2/4 (5.1V): NIET tegelijk de USB-C voeding van de Pi gebruiken. Pi 5: USB-stroom beperkt tot 600 mA zonder PD."),
 (180, 172, "13.8V in -> zekering -> ompoolbeveiliging (Q1) -> TVS -> ferriet -> TPS54340 buck ~620 kHz (RT 162k), 3.5 A -> 5.09 V."),
 (295, 44, "Status-LED's onder lichtleider LP1: D4 PWR (+5V), D8 SCOPE (GPIO22), D9 LAN/WIFI (GPIO27), D10 BT (GPIO17)."),
 (180, 178, "EN-deler R5/R6: aan boven ~9 V, uit onder ~8 V. Compensatie R11/C16/C17: kantelfrequentie ~25 kHz. Alle onderdelen op de onderkant."),
]
for x, y, t in notes:
    items.append(f'(text "{t}" (at {x} {y} 0) (effects (font (size 1.6 1.6)) (justify left bottom)) (uuid {U()}))')

libtxt = "\n".join(dump(s, 1) for s in lib_syms.values())
sch = f'''(kicad_sch (version 20230121) (generator eeschema)
  (uuid {ROOT})
  (paper "A3")
  (title_block (title "PiSCU-LAN HAT") (date "2026-12-16") (rev "1.2") (comment 1 "Scope (ACC) + 13.8V->5V voor PiSCU-LAN (PA5DJ)"))
  (lib_symbols
{libtxt}
  )
''' + "\n".join("  " + i for i in items) + '''
  (sheet_instances (path "/" (page "1")))
)
'''
open(OUT + PROJECT + ".kicad_sch", "w", encoding="utf-8", newline="\n").write(sch)
json.dump({"root": ROOT, "sym": sym_uuid}, open(BUILD + "uuids.json", "w"))
print("ok", len(items))
