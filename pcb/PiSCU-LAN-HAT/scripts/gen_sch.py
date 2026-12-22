import uuid, json, math
from sexp import lib_symbol, pins, dump
from design import PARTS, PROJECT, DNP

from paths import OUT, BUILD
EXTRA = {"PiSCU": OUT + "PiSCU.kicad_sym"}
U = lambda: str(uuid.uuid4())
ROOT = U()
G = 1.27
mm = lambda k: round(k * G, 4)      # the drawn blocks are laid out in grid units of 1.27 mm

def snap(v):
    return round(round(v / G) * G, 4)

# Parts with only stubs and net labels: the Pi header and the mini-DIN (x, y in mm, rotation)
POS = {
 "J1": (70, 120, 0),
 "J2": (142.24, 83.82, 0),
 "LP1": (285, 115, 0),
 "H1": (300, 115, 0), "H2": (312, 115, 0), "H3": (324, 115, 0), "H4": (336, 115, 0),
 "H5": (348, 115, 0), "H6": (360, 115, 0), "FAN1": (380, 115, 0),
}
# Parts drawn with real wires (x, y in grid units, rotation). Rotation 0 of a 2-pin R, C, L, fuse or
# ferrite is vertical with pin 1 on top, 90 horizontal with pin 1 left; a diode 270 is vertical with
# pin 1 (cathode, or A1 of a TVS) on top, an LED 90 vertical with the anode on top.
DRAW = {}

POWER_NETS = {"GND": "power:GND", "+5V": "power:+5V"}

lib_syms = {}
items = []      # schematic items (strings)
sym_uuid = {}
pwr_n = [0]

def rot(px, py, r):
    # symbol coords (y up) -> schematic offset (y down), rotation r CCW
    a = math.radians(r)
    x = px * math.cos(a) - py * math.sin(a)
    y = px * math.sin(a) + py * math.cos(a)
    return x, -y

def dirvec(angle, r):
    # pin angle points from connection point toward body; stub goes opposite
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
  (property "Value" "{val}" (at {x + (8.5 if (dx>0.5) else -4.5 if dx<-0.5 else 0)} {y + (0 if abs(dx)>0.5 else (3.81 if lid=='power:GND' else -3.81))} {90 if abs(dx)>0.5 else 0}) (effects (font (size 1.27 1.27)){" (justify right)" if abs(dx)>0.5 else ""}{" hide" if lid == "power:PWR_FLAG" else ""}))
  (property "Footprint" "" (at {x} {y} 0) (effects (font (size 1.27 1.27)) hide))
  (property "Datasheet" "" (at {x} {y} 0) (effects (font (size 1.27 1.27)) hide))
  (pin "1" (uuid {U()}))
  (instances (project "{PROJECT}" (path "/{ROOT}" (reference "{ref}") (unit 1)))))''')

def wire(x1, y1, x2, y2):
    items.append(f'(wire (pts (xy {x1} {y1}) (xy {x2} {y2})) (stroke (width 0) (type default)) (uuid {U()}))')

def noconnect(x, y):
    items.append(f'(no_connect (at {x} {y}) (uuid {U()}))')

# ======================= drawing helpers (grid units) =======================
def place(ref, x, y, r=0):
    DRAW[ref] = (x, y, r)

def symbol_of(ref):
    lid = PARTS[ref][0]
    if lid not in lib_syms:
        lib_syms[lid] = lib_symbol(lid, EXTRA)
    return lib_syms[lid]

def P(ref, num):
    """Connection point of pin num of a drawn part, in grid units."""
    x, y, r = DRAW[ref]
    for n, px, py, ang, nm, hid in pins(symbol_of(ref)):
        if n == num:
            ox, oy = rot(px, py, r)
            return (x + round(ox / G), y + round(oy / G))
    raise KeyError(ref + "." + num)

WIRES = []       # (a, b) in grid units
DOTS = set()

def W(*pts):
    for a, b in zip(pts, pts[1:]):
        assert a[0] == b[0] or a[1] == b[1], ("not orthogonal", a, b)
        WIRES.append((a, b))

def dot(p):
    DOTS.add(p)

def gnd(p, d=(0, 1)):
    power("GND", mm(p[0]), mm(p[1]), *d)

def p5v(p, d=(0, -1)):
    power("+5V", mm(p[0]), mm(p[1]), *d)

def flag(p):
    power("PWR_FLAG", mm(p[0]), mm(p[1]))

def lbl(net, p, d=(1, 0)):
    label(net, mm(p[0]), mm(p[1]), *d)

def rail(y, xs, dots=()):
    """A horizontal wire through the points xs, split at each so every tap is a wire end."""
    xs = sorted(xs)
    for a, b in zip(xs, xs[1:]):
        W((a, y), (b, y))
    for x in dots:
        dot((x, y))

# ======================= power: 13.8 V -> 5.1 V =======================
Y = 150                                   # the input line
place("J3", 24, Y + 2)                    # pin 1 (centre pin, +) on the line, pin 2 to GND
place("F1", 40, Y, 90)
place("Q1", 56, Y + 2, 90)                # reverse polarity: drain to the input, source on, gate down
place("D1", 66, Y + 3, 270)               # zener source -> gate
place("R4", 56, Y + 11)                   # gate -> GND
place("D2", 74, Y + 3, 270)               # TVS
place("FB1", 84, Y, 90)
for i, c in enumerate(["C1", "C2", "C3", "C4"]):
    place(c, 96 + 12 * i, Y + 3)
place("R5", 142, Y + 3); place("R6", 142, Y + 15)       # EN divider
place("U1", 168, Y + 4)                   # VIN on the line
place("R10", 156, Y + 16)                 # RT
place("C5", 182, Y + 1)                   # BOOT -> SW
place("D7", 192, Y + 7, 270)              # catch diode SW -> GND
place("L1", 212, Y + 4, 90)
place("C17", 188, Y + 21); place("R11", 196, Y + 18, 90); place("C16", 204, Y + 21)   # compensation
place("R7", 224, Y + 7); place("R8", 224, Y + 33); place("C11", 234, Y + 7)          # feedback
for i, c in enumerate(["C7", "C8", "C9", "C10", "C18"]):
    place(c, 246 + 12 * i, Y + 7)

def draw_power():
    j1, j2 = P("J3", "1"), P("J3", "2")
    noconnect(mm(P("J3", "3")[0]), mm(P("J3", "3")[1]))
    W(j2, (j2[0] + 2, j2[1]), (j2[0] + 2, j2[1] + 4)); gnd((j2[0] + 2, j2[1] + 4))
    d1k, d1a, g = P("D1", "1"), P("D1", "2"), P("Q1", "1")
    caps = [P(c, "1")[0] for c in ("C1", "C2", "C3", "C4")]
    # input line: J3 -> F1 -> Q1 -> (zener, TVS) -> FB1 -> input capacitors, EN divider, U1 VIN
    rail(Y, [j1[0], 31, 36, P("F1", "1")[0]]); lbl("VIN_RAW", (31, Y))
    rail(Y, [P("F1", "2")[0], 44, P("Q1", "3")[0]]); lbl("VIN_F", (44, Y))
    rail(Y, [P("Q1", "2")[0], d1k[0], 70, P("D2", "1")[0], P("FB1", "1")[0]], dots=[d1k[0], P("D2", "1")[0]])
    lbl("VIN_P", (70, Y))
    vin = P("U1", "2")
    rail(Y, [P("FB1", "2")[0], 90, 102] + caps + [P("R5", "1")[0], vin[0]], dots=caps + [P("R5", "1")[0]])
    lbl("VIN", (90, Y))
    # gate: Q1 gate, zener anode and R4 to GND
    W(d1a, (61, d1a[1]), g); W(g, P("R4", "1")); dot(g); lbl("GATE", (61, d1a[1]))
    for ref in ("R4", "D2", "C1", "C2", "C3", "C4", "R6", "R10", "D7", "C17", "C16", "R8",
                "C7", "C8", "C9", "C10", "C18"):
        gnd(P(ref, "2"))
    # EN divider, the tap to EN
    en, tap = P("U1", "3"), (P("R5", "2")[0], P("U1", "3")[1])
    W(P("R5", "2"), tap, P("R6", "1")); dot(tap)
    W(tap, (146, tap[1]), en); lbl("EN", (146, tap[1]))
    # RT to R10 (crosses the EN wire without a connection)
    rt = P("U1", "4")
    W(rt, (P("R10", "1")[0], rt[1]), P("R10", "1")); lbl("RT", (P("R10", "1")[0], rt[1]))
    gnd(P("U1", "7")); gnd(P("U1", "9"))
    # BOOT capacitor and the switch node: C5, catch diode D7, inductor L1
    boot, sw = P("U1", "1"), P("U1", "8")
    W(boot, (boot[0] + 2, boot[1]), (boot[0] + 2, P("C5", "1")[1]), (180, P("C5", "1")[1]), P("C5", "1"))
    lbl("BOOT", (boot[0] + 2, P("C5", "1")[1]))
    rail(sw[1], [sw[0], P("C5", "2")[0], P("D7", "1")[0], 202, P("L1", "1")[0]],
         dots=[P("C5", "2")[0], P("D7", "1")[0]])
    lbl("SW", (202, sw[1]))
    # compensation: COMP -> C17 to GND, R11 + C16 to GND
    comp, node = P("U1", "6"), P("C17", "1")
    W(comp, (180, comp[1]), (node[0], comp[1]), node); lbl("COMP", (180, comp[1]))
    W(node, P("R11", "1")); dot(node)
    W(P("R11", "2"), (200, node[1]), P("C16", "1")); lbl("COMP_RC", (200, node[1]))
    # +5V: L1 -> divider R7/R8 (+ C11) -> output capacitors, to the header
    out = P("L1", "2")
    ocaps = [P(c, "1")[0] for c in ("R7", "C11", "C7", "C8", "C9", "C10", "C18")]
    end = 318
    rail(out[1], [out[0]] + ocaps + [312, end], dots=ocaps + [312])
    p5v((end, out[1])); flag((312, out[1]))
    fb, r8 = P("U1", "5"), P("R8", "1")
    mid = (P("R7", "2")[0], 172)
    W(P("R7", "2"), mid, r8); dot(mid); dot(r8)
    W(P("C11", "2"), (P("C11", "2")[0], 172), mid)
    W(fb, (fb[0] + 2, fb[1]), (fb[0] + 2, r8[1]), (200, r8[1]), r8); lbl("FB", (200, r8[1]))
    # PWR_FLAGs: on the input, after the ferrite, and GND
    flag((36, Y)); flag((102, Y))
    gflag = (16, 168); flag(gflag); W(gflag, (16, 170)); gnd((16, 170))

# ======================= scope lines: ESD, 47p, ferrite, 470R, 33p, jumper =======================
LINES = [  # row y, (TVS, 47p, ferrite, R, 33p), connector net, nets between, jumper
 (48, ("D5", "C12", "FB2", "R2", "C14"), "ACC_CLK", "CLK_F", "CLK_PI", "JP5"),
 (66, ("D6", "C13", "FB3", "R1", "C15"), "ACC_DATA2", "DATA2_F", "DATA2_PI", "JP6"),
 (84, ("D11", "C19", "FB4", "R15", "C20"), "ACC_CS", "CS_F", "CS_PI", "JP7"),
]
for y, (d, c1, fb, r, c2), *_ , jp in LINES:
    place(d, 142, y + 3, 270); place(c1, 158, y + 3); place(fb, 170, y, 90)
    place(r, 182, y, 90); place(c2, 194, y + 3)
    place(jp, 208, y, 270 if jp != "JP7" else 0)

def draw_lines():
    for y, (d, c1, fb, r, c2), acc, mid, pi, jp in LINES:
        x0 = 134
        jin = P(jp, "2") if jp != "JP7" else P(jp, "1")
        rail(y, [x0, P(d, "1")[0], P(c1, "1")[0], P(fb, "1")[0]], dots=[P(d, "1")[0]])
        lbl(acc, (x0, y))
        rail(y, [P(fb, "2")[0], 176, P(r, "1")[0]]); lbl(mid, (176, y))
        rail(y, [P(r, "2")[0], P(c2, "1")[0], 199, jin[0]], dots=[P(c2, "1")[0]]); lbl(pi, (199, y))
        for ref in (d, c1, c2):
            gnd(P(ref, "2"))
        dot(P(c1, "1"))
        if jp == "JP7":
            o = P(jp, "2")
            W(o, (o[0] + 3, o[1])); lbl(PARTS[jp][3]["2"], (o[0] + 3, o[1]))
        else:
            a, b = P(jp, "1"), P(jp, "3")
            W(a, (a[0], a[1] - 2), (a[0] + 3, a[1] - 2)); lbl(PARTS[jp][3]["1"], (a[0] + 3, a[1] - 2))
            W(b, (b[0], b[1] + 2), (b[0] + 3, b[1] + 2)); lbl(PARTS[jp][3]["3"], (b[0] + 3, b[1] + 2))

# ======================= status LEDs =======================
LEDS = [("R9", "D4"), ("R12", "D8"), ("R13", "D9"), ("R14", "D10")]
for i, (r, d) in enumerate(LEDS):
    place(r, 252 + 15 * i, 56); place(d, 252 + 15 * i, 66, 90)

def draw_leds():
    for r, d in LEDS:
        top, a = P(r, "1"), P(r, "2")
        W(a, (a[0], a[1] + 2), P(d, "2")); lbl(PARTS[r][3]["2"], (a[0], a[1] + 2))
        gnd(P(d, "1"))
        net = PARTS[r][3]["1"]
        if net == "+5V":
            p5v(top)
        else:
            W(top, (top[0], top[1] - 2)); lbl(net, (top[0], top[1] - 2), (0, -1))

# ======================= fan =======================
place("J4", 306, 120)
place("Q2", 288, 128)
place("R16", 274, 128, 90); place("R17", 281, 131)
place("R18", 280, 122, 270)   # pin 1 (fan side) right

def draw_fan():
    j = {n: P("J4", n) for n in "1234"}
    W(j["1"], (j["1"][0] - 2, j["1"][1])); gnd((j["1"][0] - 2, j["1"][1]), (-1, 0))
    W(j["2"], (j["2"][0] - 6, j["2"][1])); p5v((j["2"][0] - 6, j["2"][1]), (-1, 0))
    d, s, g = P("Q2", "3"), P("Q2", "2"), P("Q2", "1")
    W(d, (293, j["4"][1]), j["4"]); lbl("FAN_PWM", (293, j["4"][1]))
    gnd(s)
    node = P("R17", "1")
    W(P("R16", "2"), (279, g[1]), node, g); dot(node); lbl("FAN_G", (279, g[1]))
    gnd(P("R17", "2"))
    W(P("R16", "1"), (268, g[1])); lbl("FAN_PWM_PI", (268, g[1]), (-1, 0))
    W(P("R18", "1"), (286, j["3"][1]), j["3"]); lbl("FAN_TACH", (286, j["3"][1]))
    W(P("R18", "2"), (274, j["3"][1])); lbl("FAN_TACH_PI", (274, j["3"][1]), (-1, 0))

# ======================= symbols =======================
def text_pos(ref, x0, y0, r, plist):
    """Reference and Value positions (mm, justify) for a drawn part: beside a vertical one, above and
    below a horizontal one."""
    pts = [rot(px, py, r) for _, px, py, *_ in plist]
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    if ref == "U1":
        return (x0, y0 - 12.7, None), (x0, y0 - 10.16, None)
    if ref == "Q1":
        return (x0, y0 - 8.89, None), (x0, y0 - 6.35, None)
    if ref == "Q2":
        return (x0 + 5.08, y0 - 1.27, "left"), (x0 + 5.08, y0 + 1.27, "left")
    if ref == "J3":
        return (x0 - 2.54, y0 - 6.35, None), (x0 - 5.08, y0 + 10.16, None)
    if ref == "J4":
        return (x0 - 1.27, y0 - 5.08, None), (x0 - 1.27, y0 + 8.89, None)
    if ref.startswith("JP"):
        if r == 0:
            return (x0, y0 - 2.54, None), (x0 + 6.35, y0 + 2.54, "left")
        return (x0 + 2.54, y0 - 1.27, "left"), (x0 + 2.54, y0 + 1.27, "left")
    if h >= w:
        return (x0 + 2.54, y0 - 1.27, "left"), (x0 + 2.54, y0 + 1.27, "left")
    return (x0, y0 - 6.35, None), (x0, y0 - 3.81, None)     # both above the line

for ref, (lid, val, fp, pmap, extra) in PARTS.items():
    sym = symbol_of(ref)
    drawn = ref in DRAW
    if drawn:
        kx, ky, r = DRAW[ref]
        x0, y0 = mm(kx), mm(ky)
    else:
        x0, y0, r = POS[ref]
        x0, y0 = snap(x0), snap(y0)
    u = U(); sym_uuid[ref] = u
    plist = pins(sym)
    props = [("Reference", ref), ("Value", val), ("Footprint", fp), ("Datasheet", "~")]
    for k, v in extra.items():
        props.append((k, v))
    tp = text_pos(ref, x0, y0, r, plist) if drawn else None
    ptxt = ""
    for k, v in props:
        hide = "" if k in ("Reference", "Value") else " hide"
        just = None
        if tp and k in ("Reference", "Value"):
            tx, ty, just = tp[0] if k == "Reference" else tp[1]
        else:
            dy = -5.08 if k == "Reference" else (5.08 if k == "Value" else 0)
            if ref == "J1":
                dy = {"Reference": -30, "Value": 30}.get(k, 0)
            tx, ty = x0 + (3.81 if r in (0, 180) and ref not in ("J1", "J2") else 0), y0 + dy
        j = f" (justify {just})" if just else ""
        fa = 90 if (drawn and r in (90, 270)) else 0
        if drawn and r == 90 and just == "left":
            just = "right"      # turned back over 180 degrees: KiCad mirrors the justification
        j = f" (justify {just})" if just else ""
        ptxt += f'\n  (property "{k}" "{v}" (at {round(tx, 4)} {round(ty, 4)} {fa}) (effects (font (size 1.27 1.27)){j}{hide}))'
    pintxt = "".join(f'\n  (pin "{p[0]}" (uuid {U()}))' for p in plist)
    dnp = "yes" if ref in DNP else "no"
    items.append(f'(symbol (lib_id "{lid}") (at {x0} {y0} {r}) (unit 1) (in_bom {"no" if ref.startswith("H") else "yes"}) (on_board yes) (dnp {dnp}) (uuid {u}){ptxt}{pintxt}\n  (instances (project "{PROJECT}" (path "/{ROOT}" (reference "{ref}") (unit 1)))))')
    if drawn:
        continue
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
            power(net, ex, ey, dx, dy)
        else:
            label(net, ex, ey, dx, dy)

draw_power(); draw_lines(); draw_leds(); draw_fan()
for a, b in WIRES:
    wire(mm(a[0]), mm(a[1]), mm(b[0]), mm(b[1]))
for p in sorted(DOTS):
    items.append(f'(junction (at {mm(p[0])} {mm(p[1])}) (diameter 0) (color 0 0 0 0) (uuid {U()}))')

notes = [
 (20, 20, "PiSCU-LAN HAT  -  scope-kabel FTDX10/FTDX101 (ACC) + 13.8V -> 5V voeding voor Raspberry Pi 3B+/4/5"),
 (20, 26, "Mini-DIN-6 J2, echte pinnen (datablad): 1=DATA2(ACC4) 2=GND(ACC2) 3=CS(ACC6, alleen via JP7) 4=CLOCK(ACC5) 5/6 = niet aangesloten. Padnummers hier gespiegeld: pad 1/2, 3/4, 5/6 verwisseld. ACC pin 8 (13.8V) NOOIT aansluiten."),
 (20, 32, "Scope op elke Pi (3B+, 4, 5, Zero 2 W) dezelfde pinnen: CLOCK -> pin 12 (GPIO18), DATA2 -> pin 38 (GPIO20), GND. Geen jumpers."),
 (20, 38, "De heartbeat-lus ACC11<->ACC12 zit in de ACC-stekker; mini-DIN pin 5 en 6 zijn op de print niet aangesloten. Pi-pinnen 35 en 40 blijven vrij (PCM)."),
 (20, 44, "Voeding via GPIO pin 2/4 (5.1V): NIET tegelijk de USB-C voeding van de Pi gebruiken. Pi 5: USB-stroom beperkt tot 600 mA zonder PD."),
 (20, 50, "Pi 5 met CS (bedrading van voor dec. 2026): JP5 en JP6 op 2-3 (in plaats van 1-2) en JP7 dicht -> CLOCK pin 22 (GPIO25), DATA pin 16 (GPIO23), CS pin 18 (GPIO24)."),
 (165, 124, "Per scope-lijn tegen RF: ESD-diode en 47p bij de connector, ferriet, 470R en 33p bij de Pi."),
 (300, 36, "Status-LED's onder lichtleider LP1:"),
 (300, 40, "D4 PWR (+5V), D8 SCOPE (GPIO22), D9 LAN/WIFI (GPIO27), D10 BT (GPIO17)."),
 (270, 134, "Fan 40 mm (4-draads, 5 V) op het afbreekdeel: PWM pin 33 (GPIO13) via Q2 open-drain,"),
 (270, 138, "dus omgekeerd: GPIO laag = vol toeren. Tacho pin 31 (GPIO6), interne pull-up."),
 (20, 172, "Voeding: 13.8V in -> zekering F1 -> ompoolbeveiliging Q1 -> TVS D2 -> ferriet FB1 -> TPS54340 buck ~640 kHz (RT 150k), 3.5 A -> 5.16 V naar J1 pin 2/4."),
 (20, 178, "EN-deler R5/R6 220k/33k: aan boven ~8,9 V, uit onder ~8,0 V. Compensatie R11/C16/C17: kantelfrequentie ~25 kHz. Terugkoppeling R7/R8: 0.8 V x (1 + 120k/22k) = 5,16 V. Alle onderdelen op de onderkant."),
]
for x, y, t in notes:
    items.append(f'(text "{t}" (at {x} {y} 0) (effects (font (size 1.6 1.6)) (justify left bottom)) (uuid {U()}))')

libtxt = "\n".join(dump(s, 1) for s in lib_syms.values())
sch = f'''(kicad_sch (version 20230121) (generator eeschema)
  (uuid {ROOT})
  (paper "A3")
  (title_block (title "PiSCU-LAN HAT") (date "2026-12-17") (rev "1.2") (comment 1 "Scope (ACC) + 13.8V->5V voor PiSCU-LAN (PA5DJ)"))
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
