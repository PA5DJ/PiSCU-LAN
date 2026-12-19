import pcbnew, json, math, sys, os
from pcbnew import VECTOR2I, FromMM as MM, ToMM
from design import PARTS, PROJECT, DNP

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from paths import OUT, BUILD, FOOTPRINTS as FPLIB
OX, OY = 100.0, 100.0          # Pi frame origin -> board coords
uu = json.load(open(BUILD + "uuids.json"))

def P(x, y):
    return VECTOR2I(MM(OX + x), MM(OY + y))

board = pcbnew.BOARD()
ds = board.GetDesignSettings()
ds.SetCopperLayerCount(2)
ds.m_TrackMinWidth = MM(0.2)
ds.m_ViasMinSize = MM(0.6)
ds.m_MinThroughDrill = MM(0.3)
ds.m_HoleClearance = MM(0.25)
ds.m_CopperEdgeClearance = MM(0.3)
ds.m_MinClearance = MM(0.2)
ds.SetBoardThickness(MM(1.6))
nc = ds.m_NetSettings.GetDefaultNetclass()
nc.SetClearance(MM(0.2)); nc.SetTrackWidth(MM(0.25)); nc.SetViaDiameter(MM(0.7)); nc.SetViaDrill(MM(0.35))

# ---- nets
nets = {}
def net(name):
    if name not in nets:
        n = pcbnew.NETINFO_ITEM(board, name)
        board.Add(n)
        nets[name] = n
    return nets[name]
for ref, (lid, val, fp, pm, ex) in PARTS.items():
    for p, nn in pm.items():
        if nn: net(nn if nn in ("GND", "+5V") else "/" + nn)
def N(name):
    return nets[name if name in ("GND", "+5V") else "/" + name]

# Names KiCad gives the unconnected pins, from the schematic's netlist (build/net.net),
# so that the board matches the schematic exactly.
from sexp import parse, find, first
NC_NAMES = {}
if os.path.exists(BUILD + "net.net"):
    for n in find(first(parse(open(BUILD + "net.net", encoding="utf-8").read())[0], "nets"), "net"):
        name = first(n, "name")[1].strip('"')
        if name.startswith("unconnected-"):
            for nd in find(n, "node"):
                NC_NAMES[(first(nd, "ref")[1].strip('"'), first(nd, "pin")[1].strip('"'))] = name

# ---- placement: ref -> (x, y, rot_deg, side)   (Pi frame, mm)
PL = json.load(open(BUILD + "placement.json"))

fps = {}
for ref, (lid, val, fpid, pm, ex) in PARTS.items():
    lib, name = fpid.split(":")
    path = OUT + "PiSCU.pretty" if lib == "PiSCU" else FPLIB + lib + ".pretty"
    fp = pcbnew.FootprintLoad(path, name)
    fp.SetReference(ref); fp.SetValue(val)
    fp.SetFPID(pcbnew.LIB_ID(lib, name))
    fp.SetPath(pcbnew.KIID_PATH("/" + uu["sym"][ref]))
    fp.SetSheetfile(PROJECT + ".kicad_sch"); fp.SetSheetname("")
    if not ref.startswith("H"):  # as in the schematic: on the BOM (C11 marked DNP)
        fp.SetAttributes(fp.GetAttributes() & ~pcbnew.FP_EXCLUDE_FROM_BOM)
    for k, v in ex.items():
        fp.SetField(k, v)
        (fp.GetFieldByName(k) if hasattr(fp, 'GetFieldByName') else fp.GetField(k)).SetVisible(False)  # KiCad 9 / 10
    if ref in DNP:
        fp.SetAttributes(fp.GetAttributes() | pcbnew.FP_EXCLUDE_FROM_POS_FILES)
        fp.SetDNP(True)
    x, y, r, side = PL[ref]
    fp.SetPosition(P(x, y))
    fp.SetOrientationDegrees(r)
    board.Add(fp)
    if side == "B":
        pad1 = [p.GetPosition() for p in fp.Pads() if p.GetNumber() == "1"]
        fp.Flip(P(x, y), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)  # KiCad 7: Flip(pos, False)
        # A two-pin part keeps its pads where they would be on top: pad 1 on the same spot.
        if len(fp.Pads()) == 2 and pad1:
            now = [p.GetPosition() for p in fp.Pads() if p.GetNumber() == "1"][0]
            if (now - pad1[0]).EuclideanNorm() > MM(0.01):
                fp.SetOrientationDegrees(fp.GetOrientationDegrees() + 180)
    for pad in fp.Pads():
        nn = pm.get(pad.GetNumber())
        if nn:
            pad.SetNet(N(nn))
        elif (ref, pad.GetNumber()) in NC_NAMES:
            name = NC_NAMES[(ref, pad.GetNumber())]
            if name not in nets:
                nets[name] = pcbnew.NETINFO_ITEM(board, name); board.Add(nets[name])
            pad.SetNet(nets[name])
    fps[ref] = fp

def padpos(ref, num):
    out = []
    for p in fps[ref].Pads():
        if p.GetNumber() == num:
            v = p.GetPosition(); out.append((round(ToMM(v.x) - OX, 3), round(ToMM(v.y) - OY, 3)))
    return out

if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "probe":
    for ref in sys.argv[2:]:
        for p in fps[ref].Pads():
            v = p.GetPosition()
            print(ref, repr(p.GetNumber()), round(ToMM(v.x) - OX, 2), round(ToMM(v.y) - OY, 2))
        bb = fps[ref].GetCourtyard(pcbnew.B_CrtYd if fps[ref].IsFlipped() else pcbnew.F_CrtYd).BBox()
        print(ref, "courtyard", round(ToMM(bb.GetX()) - OX, 2), round(ToMM(bb.GetY()) - OY, 2),
              round(ToMM(bb.GetRight()) - OX, 2), round(ToMM(bb.GetBottom()) - OY, 2))
    sys.exit()

# ======================= outline =======================
def seg(a, b, layer=pcbnew.Edge_Cuts, w=0.1):
    s = pcbnew.PCB_SHAPE(board); s.SetShape(pcbnew.SHAPE_T_SEGMENT)
    s.SetStart(P(*a)); s.SetEnd(P(*b)); s.SetLayer(layer); s.SetWidth(MM(w)); board.Add(s)
def arc(a, m, b, layer=pcbnew.Edge_Cuts, w=0.1):
    s = pcbnew.PCB_SHAPE(board); s.SetShape(pcbnew.SHAPE_T_ARC)
    s.SetArcGeometry(P(*a), P(*m), P(*b)); s.SetLayer(layer); s.SetWidth(MM(w)); board.Add(s)

def rounded_poly(pts, radii):
    n = len(pts)
    tp = []
    for i in range(n):
        p0, p1, p2 = pts[i-1], pts[i], pts[(i+1) % n]
        r = radii[i]
        if r == 0:
            tp.append((p1, p1, None)); continue
        d1 = (p0[0]-p1[0], p0[1]-p1[1]); l1 = math.hypot(*d1); d1 = (d1[0]/l1, d1[1]/l1)
        d2 = (p2[0]-p1[0], p2[1]-p1[1]); l2 = math.hypot(*d2); d2 = (d2[0]/l2, d2[1]/l2)
        a = (p1[0]+d1[0]*r, p1[1]+d1[1]*r); b = (p1[0]+d2[0]*r, p1[1]+d2[1]*r)
        bis = (d1[0]+d2[0], d1[1]+d2[1]); lb = math.hypot(*bis); bis = (bis[0]/lb, bis[1]/lb)
        c = (p1[0]+(d1[0]+d2[0])*r, p1[1]+(d1[1]+d2[1])*r)
        m = (c[0]-bis[0]*r, c[1]-bis[1]*r)
        tp.append((a, b, m))
    for i in range(n):
        a, b, m = tp[i]
        if m: arc(a, m, b)
        nxt = tp[(i+1) % n][0]
        seg(b, nxt)

# The board proper ends at the 2x20 header (y = 7). The break-off part follows straight on, up to the
# far edge of the Pi, with a 40 mm fan over the SoC; a row of mouse bites over the full width is the break line.
EDGE, EXT1 = 7.0, 56.0
# X0: the board proper runs 2 mm past the Pi at the light guide (LP1) end; the break-off part stays
# within the Pi (x = 0), so the mouse bites still cross its full width.
X0 = -2.0
OUTLINE = [(X0, -35.5), (86.5, -35.5), (86.5, -0.5), (65, -0.5), (65, EXT1), (0, EXT1), (0, EDGE), (X0, EDGE)]
rounded_poly(OUTLINE, [3, 2, 1, 0, 3, 3, 0, 0])
mb = pcbnew.FootprintLoad(OUT + "PiSCU.pretty", "MouseBite_Line_65mm")
mb.SetReference("MB1"); mb.Reference().SetVisible(False); mb.Value().SetVisible(False)
mb.SetPosition(P(32.5, EDGE)); board.Add(mb)
# break line on the silkscreen, both sides, between the holes of the Pi
for lay in (pcbnew.F_SilkS, pcbnew.B_SilkS):
    for x0, x1 in ((1.0, 64.0),):
        seg((x0, EDGE + 0.6), (x1, EDGE + 0.6), lay, 0.12)

# ======================= helpers =======================
def chamfer(pts, c=0.8):
    """Every right-angled corner becomes two 45-degree bends."""
    out = [pts[0]]
    for a, b, n in zip(pts, pts[1:], pts[2:]):
        d1 = (b[0]-a[0], b[1]-a[1]); d2 = (n[0]-b[0], n[1]-b[1])
        l1, l2 = math.hypot(*d1), math.hypot(*d2)
        if l1 and l2 and abs(d1[0]*d2[0] + d1[1]*d2[1]) / (l1*l2) < 0.05:
            L = min(c, l1/2, l2/2)
            out.append((b[0]-d1[0]/l1*L, b[1]-d1[1]/l1*L))
            out.append((b[0]+d2[0]/l2*L, b[1]+d2[1]/l2*L))
        else:
            out.append(b)
    out.append(pts[-1])
    return out

def track(pts, netname, w, layer=pcbnew.B_Cu):
    pts = chamfer(pts)
    for a, b in zip(pts[:-1], pts[1:]):
        if math.hypot(b[0]-a[0], b[1]-a[1]) < 1e-3: continue
        t = pcbnew.PCB_TRACK(board); t.SetStart(P(*a)); t.SetEnd(P(*b))
        t.SetWidth(MM(w)); t.SetLayer(layer); t.SetNet(N(netname)); board.Add(t)
def via(x, y, netname, d=0.7, drill=0.35):
    v = pcbnew.PCB_VIA(board); v.SetPosition(P(x, y)); v.SetWidth(MM(d)); v.SetDrill(MM(drill))
    v.SetNet(N(netname)); board.Add(v); return v

ZONES = {}   # net -> list of outlines (B.Cu), for the stitching
def poly_zone(pts, netname, layer, prio=0, conn=pcbnew.ZONE_CONNECTION_FULL):
    z = pcbnew.ZONE(board)
    z.SetLayer(layer)
    z.SetNet(N(netname))
    z.SetAssignedPriority(prio)
    z.SetPadConnection(conn)
    z.SetLocalClearance(MM(0.25))
    z.SetMinThickness(MM(0.25))
    z.SetThermalReliefGap(MM(0.4)); z.SetThermalReliefSpokeWidth(MM(0.5))
    z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
    ol = z.Outline(); ol.NewOutline()
    for x, y in pts:
        ol.Append(MM(OX + x), MM(OY + y))
    board.Add(z)
    if netname != "GND": ZONES.setdefault(netname, []).append(pts)
    return z

def pad(ref, num):
    (x, y), = padpos(ref, num)[:1]
    return (x, y)

F, B = pcbnew.F_Cu, pcbnew.B_Cu

# ======================= input chain (bottom) =======================
# Every track ends on a pad centre or on a vertex of another track; bends are 45 degrees.
j3, f1 = pad("J3", "1"), pad("F1", "1")
track([j3, (j3[0], f1[1] - (j3[0] - f1[0] - 1.0)), (f1[0] + 1.0, f1[1]), f1], "VIN_RAW", 1.2)
track([pad("F1", "2"), pad("Q1", "3")], "VIN_F", 1.0)
q1s, d2p, d1k, fb1 = pad("Q1", "2"), pad("D2", "1"), pad("D1", "1"), pad("FB1", "1")
dy = fb1[1] - q1s[1]
track([q1s, (fb1[0] - dy, q1s[1]), fb1], "VIN_P", 0.8)                      # source -> ferrite
track([d2p, (d2p[0], fb1[1] - (d2p[0] - fb1[0])), fb1], "VIN_P", 0.8)       # TVS -> ferrite
track([d1k, (d1k[0], fb1[1] + (d1k[0] - fb1[0])), fb1], "VIN_P", 0.6)       # zener cathode -> ferrite
q1g, d1a, r4g = pad("Q1", "1"), pad("D1", "2"), pad("R4", "1")
gn = (q1g[0], r4g[1] - (r4g[0] - q1g[0]))                                   # gate node
track([q1g, gn, r4g], "GATE", 0.4)
track([d1a, (gn[0] - (d1a[1] - gn[1]), d1a[1]), gn], "GATE", 0.4)

# ======================= TPS54340 (bottom) =======================
u = {n: pad("U1", n) for n in "12345678"}
# Only GND is a plane; the supply nets are tracks, so that nothing but GND lies near the holes.
# VIN: ferrite -> C1, a column through the input capacitors to pin 2, R5 on its own track
fb2, c1v = pad("FB1", "2"), pad("C1", "1")
col = pad("C3", "1")[0]
track([fb2, (col, fb2[1]), (c1v[0] + (fb2[1] - c1v[1]), fb2[1]), c1v], "VIN", 1.2)
track([(col, fb2[1]), pad("C3", "1"), pad("C2", "1"), pad("C4", "1")], "VIN", 1.0)
track([pad("C4", "1"), u["2"]], "VIN", 0.6)
r5v = pad("R5", "1")
track([r5v, (r5v[0], fb2[1] + (r5v[0] - fb2[0])), fb2], "VIN", 0.4)
# SW: pin 8 -> diode -> inductor; C5 from below
d7k, l1a = pad("D7", "1"), pad("L1", "1")
track([u["8"], d7k], "SW", 0.8)
track([d7k, (d7k[0], l1a[1] + (d7k[0] - l1a[0])), l1a], "SW", 1.5)
c5s = pad("C5", "2")
track([c5s, (c5s[0], u["8"][1] - (c5s[0] - u["8"][0])), u["8"]], "SW", 0.5)
# BOOT: pin 1 down and 45 degrees to C5
c5b = pad("C5", "1")
track([u["1"], (u["1"][0], c5b[1] + (u["1"][0] - c5b[0])), c5b], "BOOT", 0.4)
# 5.1 V: inductor -> node -> a column through the output capacitors; the trunk to Pi pins 2 and 4
l1b, c7p = pad("L1", "2"), pad("C7", "1")
TRUNK_X, ROW5 = 9.64, -21.4
node5 = (c7p[0], ROW5)
track([l1b, (l1b[0], ROW5), node5], "+5V", 1.5)
track([node5] + [pad(c, "1") for c in ("C18", "C10", "C9", "C8", "C7")], "+5V", 1.2)
SENSE_Y, FAN5_Y = -8.0, pad("J4", "2")[1]
p2, p4 = pad("J1", "2"), pad("J1", "4")
fork = (TRUNK_X, p2[1] - (TRUNK_X - p2[0]))
track([node5, (TRUNK_X, ROW5), (TRUNK_X, SENSE_Y), (TRUNK_X, FAN5_Y), fork], "+5V", 2.0)
track([fork, p2], "+5V", 1.2); track([fork, p4], "+5V", 1.2)
# EN divider
r5e, r6e = pad("R5", "2"), pad("R6", "1")
track([u["3"], (r5e[0], u["3"][1]), r6e], "EN", 0.3)
track([(r5e[0], u["3"][1]), r5e], "EN", 0.3)
r10 = pad("R10", "1")
track([u["4"], (r10[0] - (r10[1] - u["4"][1]), u["4"][1]), r10], "RT", 0.3)
# feedback: R8, R7 and C11 in a column below the IC
r8f = pad("R8", "1")
track([u["5"], (u["5"][0], r8f[1] - (r8f[0] - u["5"][0])), r8f, pad("R7", "2"), pad("C11", "2")], "FB", 0.3)
r7v, c11v = pad("R7", "1"), pad("C11", "1")
track([r7v, (r7v[0], c11v[1] - (c11v[0] - r7v[0])), c11v], "+5V", 0.3)
track([c11v, (c11v[0] - (SENSE_Y - c11v[1]), SENSE_Y), (TRUNK_X, SENSE_Y)], "+5V", 0.3)   # sense from the trunk
# compensation, left of the IC under the diode
r11c = pad("R11", "1")
track([u["6"], (r11c[0], u["6"][1]), r11c, pad("C17", "1")], "COMP", 0.3)
track([pad("R11", "2"), pad("C16", "1")], "COMP_RC", 0.3)
# GND pin 7 to the exposed pad
track([u["7"], (39.35, u["7"][1])], "GND", 0.5)

# GND: every pad gets a via to the top plane next to it
def gvia(ref, num, dx, dy, w=0.6):
    x, y = pad(ref, num)
    via(x + dx, y + dy, "GND")
    track([(x, y), (x + dx, y + dy)], "GND", w)
for ref, dx, dy in [("C4", 1.0, 0), ("C2", 1.0, 0), ("C3", 1.0, 0), ("R10", 0.9, 0), ("R6", 0.9, 0),
                    ("R8", 0.9, 0), ("C16", -0.9, 0), ("C17", -0.9, 0), ("R4", 0.9, 0)]:
    gvia(ref, "2", dx, dy, 0.4)
for ref in ("C7", "C8", "C9", "C10", "C18"):
    gvia(ref, "2", 1.3, 0)
ax, ay = pad("D7", "2")
for dx, dy in [(-1.9, 0), (-1.9, -1.2), (-1.9, 1.2), (0, -2.3), (0, 2.3)]:
    via(ax + dx, ay + dy, "GND")
cx, cy = pad("C1", "2")
for dx in (-2.3, 2.3):
    via(cx + dx, cy, "GND")
track([(cx - 2.3, cy), (cx, cy), (cx + 2.3, cy)], "GND", 1.0)
tx, ty = pad("D2", "2")
via(tx - 1.95, ty, "GND"); via(tx - 2.95, ty, "GND")
track([(tx, ty), (tx - 1.95, ty), (tx - 2.95, ty)], "GND", 1.0)

# ======================= status LEDs =======================
# Light guide at the far end. Anodes through a via beside each LED and up on top, nested so that
# nothing crosses (past the light guide's pegs), down again by the resistors near the header, and
# from there on the bottom between the header's pads to pins 11, 13 and 15.
LEDS = [("D10", "R14", "LED_BT_A", "LED_BT", -0.75, -22.2, "11", 19.8, -1.6),
        ("D9", "R13", "LED_NET_A", "LED_NET", 4.33, -24.6, "13", 22.34, -2.2),
        ("D8", "R12", "LED_SCOPE_A", "LED_SCOPE", 6.87, -26.2, "15", 24.88, -2.85)]
for d, r, anode, gpio_net, vx, row, pin, gx, grow in LEDS:
    ax_, ay_ = pad(d, "2")
    rx, ry = pad(r, "2")
    track([(ax_, ay_), (vx, ay_)], anode, 0.3)
    via(vx, ay_, anode)
    track([(vx, ay_), (vx, row), (rx, row), (rx, ry - 1.2)], anode, 0.3, F)
    via(rx, ry - 1.2, anode)
    track([(rx, ry - 1.2), (rx, ry)], anode, 0.3)
    gx0, gy0 = pad(r, "1")
    px, py = pad("J1", pin)
    track([(gx0, gy0), (gx0, grow), (gx, grow), (gx, py - (px - gx)), (px, py)], gpio_net, 0.25)
# PWR: R9 beside the light guide, from the 5.1 V column at C10
track([pad("D4", "2"), pad("R9", "2")], "LED_A", 0.3)
track([pad("R9", "1"), pad("C10", "1")], "+5V", 0.3)

# ---- fan: J4 on top left of the header, pins up from y -4: GND, +5V, TACH, PWM; drive on the bottom,
# lined up so that pin 3 (TACH) and pin 4 (PWM) run straight across to R18 and the drain of Q2
track([pad("J4", "4"), pad("Q2", "3")], "FAN_PWM", 0.4)
track([pad("J4", "3"), pad("R18", "1")], "FAN_TACH", 0.3)
via(TRUNK_X, FAN5_Y, "+5V")                               # onto the middle of the +5 V trunk
track([pad("J4", "2"), (TRUNK_X, FAN5_Y)], "+5V", 0.6, F)
track([pad("Q2", "1"), pad("R17", "1"), pad("R16", "2")], "FAN_G", 0.3)   # gate, R17, R16 in a column
qs, r17g = pad("Q2", "2"), pad("R17", "2")
via(qs[0] + 0.35, qs[1] - 1.52, "GND")
track([qs, (qs[0], qs[1] - 1.17), (qs[0] + 0.35, qs[1] - 1.52)], "GND", 0.4)
via(r17g[0], r17g[1] - 1.06, "GND"); track([r17g, (r17g[0], r17g[1] - 1.06)], "GND", 0.4)
# GPIO13 (pin 33): through a via below R16 up on top, past the header between pins 1/2 and 3/4,
# along under the header to pin 33
r16a = pad("R16", "1")
pv = (r16a[0], r16a[1] - 1.08)
via(*pv, "FAN_PWM_PI"); track([r16a, pv], "FAN_PWM_PI", 0.3)
p31, p33 = pad("J1", "31"), pad("J1", "33")
FX, UNDER = 11.0, 6.1
track([pv, (FX, pv[1]), (FX, -0.2 - (FX - TRUNK_X)), (TRUNK_X, -0.2),
       (TRUNK_X, UNDER), (p33[0], UNDER), p33], "FAN_PWM_PI", 0.25, F)
# tacho (pin 31, GPIO6) on the bottom, past the hole H1 and under the header
r18b = pad("R18", "2")
track([r18b, (r18b[0], UNDER - 0.35), (r18b[0] + 0.35, UNDER), (p31[0], UNDER), p31], "FAN_TACH_PI", 0.25)   # tight bend: pin 1 is close

# ======================= keep-outs at the mounting holes =======================
# The standoffs (M3: 7 mm across) and the Pi's stand on bare board: no copper at all, also no GND.
HOLES = {"H1": 3.2, "H2": 3.2, "H3": 4.0, "H4": 4.0, "H5": 3.2, "H6": 3.2}  # all M3 holes; 3.2 clears an M3 head (5.5 mm)
for ref, rad in HOLES.items():
    x, y, _, _ = PL[ref]
    z = pcbnew.ZONE(board)
    z.SetIsRuleArea(True)
    z.SetLayerSet(pcbnew.LSET.AllCuMask())
    z.SetDoNotAllowTracks(True); z.SetDoNotAllowVias(True); z.SetDoNotAllowPads(False)
    (z.SetDoNotAllowZoneFills if hasattr(z, "SetDoNotAllowZoneFills") else z.SetDoNotAllowCopperPour)(True)
    z.SetDoNotAllowFootprints(False)
    ol = z.Outline(); ol.NewOutline()
    for k in range(48):
        a = 2 * math.pi * k / 48
        ol.Append(MM(OX + x + rad * math.cos(a)), MM(OY + y + rad * math.sin(a)))
    board.Add(z)

# ======================= GND planes =======================
FULL = [(X0 + 0.2, -35.3), (86.3, -35.3), (86.3, -0.7), (64.8, -0.7), (64.8, EDGE - 0.6), (X0 + 0.2, EDGE - 0.6)]
poly_zone(FULL, "GND", F, prio=0, conn=pcbnew.ZONE_CONNECTION_THT_THERMAL)
poly_zone(FULL, "GND", B, prio=0, conn=pcbnew.ZONE_CONNECTION_THT_THERMAL)

# ======================= signals =======================
# J2 (bottom) pins: 1 GND(78.5,-13.8) 2 DATA2(78.5,-11.2) 3 CLK(78.5,-15.9) 4 CS, unused (78.5,-9.1)
#                  5 and 6 (76,-15.9 / -9.1) not connected: the heartbeat loop is in the ACC plug
CLK_Y, DATA_Y, CS_Y = -19.3, -7.5, -12.5
CLK_X, DATA_X, CS_X = 57.4, 59.0, 58.2   # where each line goes towards its jumper
# Each line is one row on the bottom through the pad centres: pad 1 of the ESD diode and the capacitors
# lies on the row. From the connector: ESD, 47p, ferrite | 470R | 33p, then on to the jumper.
j2c, j2d, j2s = pad("J2", "3"), pad("J2", "2"), pad("J2", "4")
CS_TOP, CS_UNDER = -8.8, -7.3
# CS on top, under pin 6 to the via
track([j2s, (j2s[0], CS_UNDER - 0.8), (j2s[0] - 0.8, CS_UNDER), (74.7, CS_UNDER), (73.2, CS_TOP)], "ACC_CS", 0.3, F)
via(73.2, CS_TOP, "ACC_CS")
p12, p38 = pad("J1", "12"), pad("J1", "38")
JP = {"JP5": {n: pad("JP5", n) for n in "123"}, "JP6": {n: pad("JP6", n) for n in "123"},
      "JP7": {n: pad("JP7", n) for n in "12"}}
for y, lead, viax, turn, jin, acc, f, pi, D, Cc, FBd, R, Cp in (
        (CLK_Y, [j2c, (j2c[0], CLK_Y + 1.4), (j2c[0] - 1.4, CLK_Y)], CLK_X, -9.5, JP["JP5"]["2"],
         "ACC_CLK", "CLK_F", "CLK_PI", "D5", "C12", "FB2", "R2", "C14"),
        (CS_Y, [(73.2, CS_TOP), (73.2, CS_Y)], CS_X, -8.7, JP["JP7"]["1"],
         "ACC_CS", "CS_F", "CS_PI", "D11", "C19", "FB4", "R15", "C20"),
        (DATA_Y, [j2d, (74.6, j2d[1]), (74.6, DATA_Y)], DATA_X, DATA_Y, JP["JP6"]["2"],
         "ACC_DATA2", "DATA2_F", "DATA2_PI", "D6", "C13", "FB3", "R1", "C15")):
    track(lead + [pad(D, "1"), pad(Cc, "1"), pad(FBd, "1")], acc, 0.3)
    track([pad(FBd, "2"), pad(R, "1")], f, 0.3)
    vx = jin[0] + 1.4
    pts = [pad(R, "2"), pad(Cp, "1"), (viax, y)] + ([(viax, turn)] if turn != y else []) + [(vx, turn), (vx, jin[1])]
    track(pts, pi, 0.3)
    via(vx, jin[1], pi)
    track([(vx, jin[1]), jin], pi, 0.3, F)
    for ref in ((D, Cc, Cp) if acc != "ACC_DATA2" else (Cp,)):
        x, py = pad(ref, "2")
        via(x, py + 0.9, "GND"); track([(x, py), (x, py + 0.9)], "GND", 0.3)
# The jumpers JP5 (CLK), JP7 (CS), JP6 (DATA) sit side by side on top above the header. From their
# pads 1 to pins 12 and 38; the Pi 5 CS pins from the pads 3 through vias by the header.
j5, j6, j7 = JP["JP5"], JP["JP6"], JP["JP7"]
track([j5["1"], (j5["1"][0], -4.0), (p12[0], -4.0), p12], "CLK_GPIO18", 0.3, F)
track([j6["1"], (j6["1"][0], p38[1] - (j6["1"][0] - p38[0])), p38], "DATA_GPIO20", 0.3, F)
for (jx, jy), row, pin, netname in ((j5["3"], -9.0, "22", "CLK_GPIO25"),
                                   (j7["2"], -9.8, "18", "CS_GPIO24"),
                                   (j6["3"], -10.6, "16", "DATA_GPIO23")):
    px, py = pad("J1", pin)
    track([(jx, jy), (jx, row), (px, row), (px, -7.0)], netname, 0.3, F)
    via(px, -7.0, netname)
    track([(px, -7.0), (px, py)], netname, 0.3)

def add_texts():
    def txt(s, x, y, size=1.0, layer=pcbnew.F_SilkS, rot=0):
        t = pcbnew.PCB_TEXT(board); t.SetText(s); t.SetPosition(P(x, y)); t.SetLayer(layer)
        t.SetTextSize(VECTOR2I(MM(size), MM(size))); t.SetTextThickness(MM(size * 0.15))
        t.SetTextAngleDegrees(rot)
        board.Add(t)
    # Top: no parts, only text, on the free part above the 5.1 V plane
    for i, (line_, size) in enumerate([("PiSCU-LAN HAT v1.2", 1.3), ("ACC scope FTDX10/101", 0.9),
                                       ("CLOCK pin 12, DATA2 pin 38", 0.9), ("13.8V -> 5.1V (TPS54340)", 0.9),
                                       ("Do NOT power the Pi", 0.9), ("via USB-C at the same time", 0.9),
                                       ("Loop ACC 11-12 in the plug", 0.9), ("Components on bottom side", 0.9)]):
        txt(line_, 18.2, -19.0 + i * 2.0 + (0 if i == 0 else 0.5), size if i == 0 else 0.8)
    txt("13.8V", 84.0, -32.0, 1.0, rot=90)
    txt("ACC", 84.5, -12.5, 1.0, rot=90)
    txt("LEDs, from the board:", 16.0, -22.1, 0.8)
    txt("BT NET SCOPE PWR", 16.0, -20.9, 0.8)
    # jumper legend: name above, the pins beside the pads
    txt("Pi 3/4/5: JP5 JP6 1-2, JP7 open", 40.0, -14.6, 0.8)
    txt("Pi 5 with CS: JP5 JP6 2-3, JP7 closed", 40.0, -13.2, 0.8)
    txt("FAN", 4.5, -15.6, 0.8)
    txt("PWM pin 33 (inv.), TACH pin 31", 32.5, 11.0, 0.8)
    txt("Fan 40x40 5V PWM - break off if not used", 32.5, 53.5, 0.8)
    for x, name, top, bottom in ((46.4, "JP5 CLK", "22", "12"), (50.6, "JP7 CS", "18", ""), (54.8, "JP6 DATA", "16", "38")):
        txt(name.split()[0], x, -12.0, 0.8)
        txt(name.split()[1], x, -10.8, 0.8)
        txt(top, x, -9.1, 0.8)
        if bottom: txt(bottom, x, -3.5, 0.8)    # light guide heads, from far below the board to close to it
def keep_texts():
    """The texts as they were placed by hand in KiCad: taken from the board this replaces.
    Only a board without texts (or none at all) gets the ones of add_texts."""
    import os
    fn = OUT + PROJECT + ".kicad_pcb"
    if not os.path.exists(fn):
        return False
    old = pcbnew.LoadBoard(fn)
    texts = [d for d in old.GetDrawings() if d.GetClass() == "PCB_TEXT"]
    for d in texts:
        c = pcbnew.Cast_to_PCB_TEXT(d.Duplicate())
        c.SetParent(board)
        board.Add(c)
    print("texts kept from the board:", len(texts))
    return bool(texts)

if not keep_texts():
    add_texts()
TEXT_BOX = (7.5, -20.5, 29.0, -2.0)

def inside(pt, poly):
    x, y = pt; c = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            c = not c
    return c

def stitch():
    """GND vias wherever both layers are GND, to join the two planes."""
    items = []
    for t in board.GetTracks():
        if t.GetClass() == "PCB_TRACK":
            items.append(("seg", ToMM(t.GetStart().x)-OX, ToMM(t.GetStart().y)-OY, ToMM(t.GetEnd().x)-OX, ToMM(t.GetEnd().y)-OY, ToMM(t.GetWidth())/2))
        else:
            items.append(("pt", ToMM(t.GetPosition().x)-OX, ToMM(t.GetPosition().y)-OY, 0, 0, 0.5))
    for fp in board.GetFootprints():
        bb = fp.GetBoundingBox(False)
        items.append(("box", ToMM(bb.GetX())-OX, ToMM(bb.GetY())-OY, ToMM(bb.GetRight())-OX, ToMM(bb.GetBottom())-OY, 0))
    def dseg(px, py, x1, y1, x2, y2):
        dx, dy = x2-x1, y2-y1; L = dx*dx+dy*dy
        u_ = 0 if L == 0 else max(0, min(1, ((px-x1)*dx+(py-y1)*dy)/L))
        return math.hypot(px-(x1+u_*dx), py-(y1+u_*dy))
    n = 0
    cands = [(x, y) for x in range(2, 86, 4) for y in range(-34, 7, 4)] + [(x + 2, y + 2) for x in range(2, 84, 4) for y in range(-34, 4, 4)]
    for (x, y) in cands:
        ok = X0 + 1.2 < x < 85.3 and -34.3 < y < EDGE - 1.2 and not (x > 63.8 and y > -1.7)
        for it in items:
            if not ok: break
            k = it[0]
            if k == "seg" and dseg(x, y, *it[1:5]) < it[5] + 0.35 + 0.3: ok = False
            if k == "pt" and math.hypot(x-it[1], y-it[2]) < 1.3: ok = False
            if k == "box" and it[1]-0.5 < x < it[3]+0.5 and it[2]-0.5 < y < it[4]+0.5: ok = False
        for polys in ZONES.values():
            for poly in polys:
                if inside((x, y), poly) or any(math.hypot(x-a, y-b) < 1.0 for a, b in poly): ok = False
        if TEXT_BOX[0] < x < TEXT_BOX[2] and TEXT_BOX[1] < y < TEXT_BOX[3]: ok = False
        for ref, rad in HOLES.items():
            if math.hypot(x - PL[ref][0], y - PL[ref][1]) < rad + 0.6: ok = False
        if ok:
            via(x, y, "GND"); n += 1
    print("stitching vias", n)

def place_refs():
    """Reference designators on the silkscreen of the side the part is on."""
    def bb(it):
        b = it.GetBoundingBox(); return (ToMM(b.GetX())-OX, ToMM(b.GetY())-OY, ToMM(b.GetRight())-OX, ToMM(b.GetBottom())-OY)
    def ov(a, b, m=0.15):
        return not (a[2] + m <= b[0] or b[2] + m <= a[0] or a[3] + m <= b[1] or b[3] + m <= a[1])
    for side, silk, crt in ((False, pcbnew.F_SilkS, pcbnew.F_CrtYd), (True, pcbnew.B_SilkS, pcbnew.B_CrtYd)):
        obst = []
        for fp in board.GetFootprints():
            for p in fp.Pads(): obst.append(bb(p))
            for g in fp.GraphicalItems():
                if g.GetLayer() == silk and g.GetClass() not in ("PCB_TEXT", "FP_TEXT"):
                    obst.append(bb(g))
        for d in board.GetDrawings():
            if d.GetLayer() == silk: obst.append(bb(d))
        for t in board.GetTracks():
            if t.GetClass() == "PCB_VIA": obst.append(bb(t))
        big = {"J1", "J2", "J3", "H1", "H2", "H3", "H4", "LP1", "JP5", "JP6", "JP7"}
        for fp in sorted(board.GetFootprints(), key=lambda f: f.GetReference()):
            if fp.IsFlipped() != side: continue
            if fp.GetReference() in big:
                # J1: its label would sit on the M3 hole H1 beside it; the header needs no label
                if fp.GetReference()[:1] == "H" or fp.GetReference().startswith("JP") or fp.GetReference() == "J1":
                    fp.Reference().SetVisible(False)
                continue
            r = fp.Reference(); r.SetTextSize(VECTOR2I(MM(0.8), MM(0.8))); r.SetTextThickness(MM(0.12))
            r.SetTextAngleDegrees(0)
            cy = fp.GetCourtyard(crt).BBox()
            x1, y1, x2, y2 = ToMM(cy.GetX())-OX, ToMM(cy.GetY())-OY, ToMM(cy.GetRight())-OX, ToMM(cy.GetBottom())-OY
            cx, cyy = (x1+x2)/2, (y1+y2)/2
            cands = [(cx, y1-0.6), (cx, y2+0.6), (x1-1.4, cyy), (x2+1.4, cyy), (x1-1.0, y1-0.6), (x2+1.0, y1-0.6),
                     (x1-1.0, y2+0.6), (x2+1.0, y2+0.6), (cx, y1-1.6), (cx, y2+1.6), (x1-2.6, cyy), (x2+2.6, cyy)]
            placed = False
            for (x, y) in cands:
                r.SetPosition(P(x, y))
                b = bb(r)
                if b[0] < X0 + 0.4 or b[1] < -35.1 or (b[2] > 64.6 and b[3] > -0.9) or b[2] > 86.1 or b[3] > EDGE - 0.4: continue
                if any(ov(b, o) for o in obst): continue
                obst.append(b); placed = True; break
            if not placed:
                r.SetLayer(pcbnew.B_Fab if side else pcbnew.F_Fab); r.SetPosition(P(cx, cyy))
                print("ref to Fab:", fp.GetReference())

if __name__ == "__main__":
    for p in fps["J1"].Pads(): p.SetLocalZoneConnection(pcbnew.ZONE_CONNECTION_FULL)
    place_refs()
    stitch()
    fn = OUT + PROJECT + ".kicad_pcb"
    import json, os
    pro_old = OUT + PROJECT + ".kicad_pro"
    KEEP_PRO = json.load(open(pro_old, encoding="utf-8")) if os.path.exists(pro_old) else None
    board.SetFileName(fn)
    pcbnew.SaveBoard(fn, board)
    b2 = pcbnew.LoadBoard(fn)
    b2.BuildConnectivity()
    filler = pcbnew.ZONE_FILLER(b2)
    filler.Fill(b2.Zones())
    pcbnew.SaveBoard(fn, b2)
    # The stock TPS54340DDA footprint names a model that KiCad 9/10 ship as ..._P1.27mm (the SWIG copies
    # from fp.Models() cannot be changed in place)
    t = open(fn, encoding="utf-8").read()
    open(fn, "w", encoding="utf-8", newline="\n").write(
        t.replace("HTSOP-8-1EP_3.9x4.9mm_Pitch1.27mm", "HTSOP-8-1EP_3.9x4.9mm_P1.27mm"))
    # DRC severities that SaveBoard resets to KiCad's defaults. npth_inside_courtyard: the light guide LP1
    # lies over the LEDs on purpose, and the mouse bites run 0.2 mm into the courtyard of the M3 holes
    # H1/H2 (3.45 mm) but far from the screw head (2.75 mm).
    import json
    pro = OUT + PROJECT + ".kicad_pro"
    with open(pro, encoding="utf-8") as f:
        settings = json.load(f)
    # What was set by hand in KiCad (rules, severities, ERC) stays
    if KEEP_PRO:
        settings["board"]["design_settings"] = KEEP_PRO["board"]["design_settings"]
        for key in ("erc", "schematic"):
            if key in KEEP_PRO: settings[key] = KEEP_PRO[key]
    settings["board"]["design_settings"]["rule_severities"]["npth_inside_courtyard"] = "ignore"
    with open(pro, "w", encoding="utf-8", newline="\n") as f:
        json.dump(settings, f, indent=2)
        f.write("\n")
    print("saved", fn)
