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
        fp.GetField(k).SetVisible(False)
    if ref in DNP:
        fp.SetAttributes(fp.GetAttributes() | pcbnew.FP_EXCLUDE_FROM_POS_FILES)
        fp.SetDNP(True)
    x, y, r, side = PL[ref]
    fp.SetPosition(P(x, y))
    fp.SetOrientationDegrees(r)
    board.Add(fp)
    if side == "B":
        fp.Flip(P(x, y), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)  # KiCad 7: Flip(pos, False)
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
    segs = []
    tp = []
    for i in range(n):
        p0, p1, p2 = pts[i-1], pts[i], pts[(i+1) % n]
        r = radii[i]
        if r == 0:
            tp.append((p1, p1, None)); continue
        import math
        d1 = (p0[0]-p1[0], p0[1]-p1[1]); l1 = math.hypot(*d1); d1 = (d1[0]/l1, d1[1]/l1)
        d2 = (p2[0]-p1[0], p2[1]-p1[1]); l2 = math.hypot(*d2); d2 = (d2[0]/l2, d2[1]/l2)
        a = (p1[0]+d1[0]*r, p1[1]+d1[1]*r); b = (p1[0]+d2[0]*r, p1[1]+d2[1]*r)
        bis = (d1[0]+d2[0], d1[1]+d2[1]); lb = math.hypot(*bis); bis = (bis[0]/lb, bis[1]/lb)
        # corner (90deg): center at p1 + (d1+d2)*r ; mid = center - bis*r
        c = (p1[0]+(d1[0]+d2[0])*r, p1[1]+(d1[1]+d2[1])*r)
        m = (c[0]-bis[0]*r, c[1]-bis[1]*r)
        tp.append((a, b, m))
    for i in range(n):
        a, b, m = tp[i]
        if m: arc(a, m, b)
        nxt = tp[(i+1) % n][0]
        seg(b, nxt)

OUTLINE = [(0, -35.5), (86.5, -35.5), (86.5, -0.5), (65, -0.5), (65, 56), (0, 56)]
rounded_poly(OUTLINE, [3, 2, 1, 0, 3, 3])
# Window over the SoC, beside the header: room and air for a cooler
WINDOW = (8.0, 10.0, 57.0, 47.0)
wx1, wy1, wx2, wy2 = WINDOW
rounded_poly([(wx1, wy1), (wx2, wy1), (wx2, wy2), (wx1, wy2)], [2, 2, 2, 2])

# ======================= helpers =======================
def track(pts, netname, w, layer=pcbnew.F_Cu):
    for a, b in zip(pts[:-1], pts[1:]):
        t = pcbnew.PCB_TRACK(board); t.SetStart(P(*a)); t.SetEnd(P(*b))
        t.SetWidth(MM(w)); t.SetLayer(layer); t.SetNet(N(netname)); board.Add(t)
def via(x, y, netname, d=0.7, drill=0.35):
    v = pcbnew.PCB_VIA(board); v.SetPosition(P(x, y)); v.SetWidth(MM(d)); v.SetDrill(MM(drill))
    v.SetNet(N(netname)); board.Add(v); return v

def poly_zone(pts, netname, layer, prio=0, conn=pcbnew.ZONE_CONNECTION_FULL, keepout=False, name=""):
    z = pcbnew.ZONE(board)
    z.SetLayer(layer)
    if keepout:
        z.SetIsRuleArea(True); z.SetDoNotAllowTracks(True); z.SetDoNotAllowVias(True)
        z.SetDoNotAllowCopperPour(False); z.SetDoNotAllowPads(False); z.SetDoNotAllowFootprints(False)
        z.SetZoneName(name)
    else:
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
    return z

F, B = pcbnew.F_Cu, pcbnew.B_Cu

# ======================= hand routing: buck =======================
# U1 pins: 1 GND(28.09,-11.3) 2 VIN(29.37,-11.3) 3 EN=VIN(30.63,-11.3) 4 PG
#          8 SW(28.09,-16.7) 7 BOOT(29.37,-16.7) 6 VCC(30.63,-16.7) 5 FB(31.91,-16.7)
track([(29.37, -11.3), (30.63, -11.3)], "VIN", 0.5)                    # EN tied to VIN
track([(29.37, -11.3), (29.37, -10.2), (29.68, -9.9)], "VIN", 0.5)     # to C4
track([(28.09, -11.3), (28.09, -12.9)], "GND", 0.5)                    # PGND -> EP
track([(28.09, -11.3), (27.78, -10.6), (27.78, -9.6)], "GND", 0.5)     # PGND -> C4
track([(29.37, -16.7), (29.37, -19.35)], "BOOT", 0.4)
track([(30.63, -16.7), (30.63, -18.2), (31.4, -18.9), (31.4, -19.35)], "VCC", 0.4)
track([(31.91, -16.7), (33.69, -16.7), (33.69, -20.9)], "FB", 0.3)
track([(35.51, -18.8), (35.53, -18.8), (35.53, -23.6), (21.0, -23.6)], "+5V", 0.3)  # Vout sense
track([(35.51, -18.8), (35.53, -18.8)], "+5V", 0.3)
track([(35.53, -20.9), (35.55, -20.9)], "+5V", 0.3)
via(31.4, -22.6, "GND"); track([(31.4, -21.25), (31.4, -22.6)], "GND", 0.5)
via(36.9, -16.7, "GND"); track([(35.51, -16.7), (36.9, -16.7)], "GND", 0.5)
# LED
track([(4.0, -19.09), (4.0, -17.44)], "LED_A", 0.3)
track([(4.0, -15.56), (4.0, -14.0)], "GND", 0.4); via(4.0, -14.0, "GND")
# D3 TVS gnd
track([(6.0, -6.0), (6.0, -3.6)], "GND", 0.6); via(6.0, -3.6, "GND"); via(6.0, -6.0, "GND")
# input caps GND vias
for (x, y) in [(26.4, -9.6), (25.3, -6.6), (25.3, -3.4), (25.3, -5.0), (25.3, -8.2)]:
    via(x, y, "GND")
track([(27.78, -9.6), (26.4, -9.6)], "GND", 0.5)
track([(26.825, -6.6), (25.3, -6.6)], "GND", 0.8)
track([(26.825, -3.4), (25.3, -3.4)], "GND", 0.8)
# output caps GND vias
for x in (13.6, 17.0, 20.4, 23.8):
    via(x - 0.8, -9.2, "GND"); via(x + 0.8, -9.2, "GND")
    track([(x, -10.525), (x - 0.8, -9.2)], "GND", 0.6); track([(x, -10.525), (x + 0.8, -9.2)], "GND", 0.6)
# C1 / D2 GND
for (x, y) in [(45.3, -5.3), (48.7, -5.3), (47.0, -2.6)]:
    via(x, y, "GND")
track([(47.0, -5.3), (45.3, -5.3)], "GND", 0.8); track([(47.0, -5.3), (48.7, -5.3)], "GND", 0.8)
track([(47.0, -5.3), (47.0, -2.6)], "GND", 0.8)
for (x, y) in [(48.5, -26.8), (48.5, -28.2)]:
    via(x, y, "GND"); track([(50.35, -27.5), (x, y)], "GND", 0.8)

# ======================= input chain =======================
# (6 mm further out than in v1.0, to keep the mini-DIN away from the Pi's ports)
track([(73.3, -29.0), (67.9, -29.0)], "VIN_RAW", 1.2)
track([(65.1, -29.0), (62.44, -29.0)], "VIN_F", 1.0)
track([(60.56, -28.05), (59.6, -28.05), (58.3, -27.35), (57.5, -27.35)], "VIN_P", 1.0)
track([(57.5, -27.35), (55.9, -27.35), (54.65, -27.5)], "VIN_P", 1.0)
track([(54.65, -27.5), (54.65, -17.0), (54.0, -16.35), (54.0, -15.575)], "VIN_P", 1.0)
track([(60.56, -29.95), (59.3, -29.95), (58.6, -30.65), (57.5, -30.65)], "GATE", 0.4)
track([(57.5, -30.65), (57.5, -32.19)], "GATE", 0.4)
via(59.0, -34.0, "GND"); track([(57.5, -34.01), (59.0, -34.0)], "GND", 0.5)

# ======================= power zones (top) =======================
poly_zone([(29.0, -12.2), (36.0, -12.2), (36.0, -13.2), (57.5, -13.2), (57.5, -8.6),
           (31.2, -8.6), (31.2, -1.8), (29.0, -1.8)], "VIN", F, prio=2)
poly_zone([(22.9, -15.6), (28.7, -15.6), (28.7, -20.6), (30.3, -20.6), (30.3, -22.1), (22.9, -22.1)],
          "SW", F, prio=2)
poly_zone([(1.0, -29.0), (21.6, -29.0), (21.6, -14.6), (25.6, -14.6), (25.6, -12.4), (12.2, -12.4),
           (12.2, 3.4), (1.0, 3.4)], "+5V", F, prio=2)
# GND planes
FULLB = [(0.2, -35.3), (86.3, -35.3), (86.3, -0.7), (64.8, -0.7), (64.8, 55.8), (0.2, 55.8)]
poly_zone(FULLB, "GND", F, prio=0, conn=pcbnew.ZONE_CONNECTION_THT_THERMAL)
poly_zone(FULLB, "GND", B, prio=0, conn=pcbnew.ZONE_CONNECTION_THT_THERMAL)

SIGNAL_NETS_ = ["ACC_DATA2", "ACC_CLK", "ACC_CNT_TX", "ACC_CNT_RX", "DATA2_PI", "CLK_PI"]
KEEPOUTS = [
    [(0, -29.5), (58.5, -29.5), (58.5, -0.3), (0, -0.3)],
    [(50, -29.5), (76, -29.5), (76, -19.6), (50, -19.6)],
]

def add_texts():
    def txt(s, x, y, size=1.0, layer=pcbnew.F_SilkS, rot=0, just=None):
        t = pcbnew.PCB_TEXT(board); t.SetText(s); t.SetPosition(P(x, y)); t.SetLayer(layer)
        t.SetTextSize(VECTOR2I(MM(size), MM(size))); t.SetTextThickness(MM(size * 0.15))
        t.SetTextAngleDegrees(rot)
        if just == "L": t.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_LEFT)
        board.Add(t)
    # On the rim below the cooling window
    txt("PiSCU-LAN HAT v1.1", 32.5, 49.3, 1.2)
    txt("ACC-scope FTDX10/101: CLOCK pin 12, DATA2 pin 38, elke Pi", 32.5, 51.1, 0.9)
    txt("13.8V -> 5.1V: NIET tegelijk de USB-C voeding van de Pi gebruiken", 32.5, 52.9, 0.9)
    txt("JP4 (dicht) = heartbeat-lus ACC 11-12", 32.5, 54.7, 0.9)
    txt("13.8V", 84.0, -32.0, 1.0, rot=90)
    txt("ACC", 84.5, -14.5, 1.0, rot=90)
add_texts()


# ======================= signal routing =======================
# J2 (bottom) pins: 1 GND(78.5,-15.8) 2 DATA2(78.5,-13.2) 3 CLK(78.5,-17.9) 4 CS, unused (78.5,-11.1)
#                  5 CNT_TX(76,-17.9) 6 CNT_RX(76,-11.1)
track([(76.0, -17.9), (76.0, -15.15)], "ACC_CNT_TX", 0.4)
track([(76.0, -11.1), (76.0, -13.85)], "ACC_CNT_RX", 0.4)
track([(78.5, -17.9), (77.1, -19.3), (75.0, -19.3)], "ACC_CLK", 0.3, B); via(75.0, -19.3, "ACC_CLK")
track([(78.5, -13.2), (74.6, -13.2), (74.6, -7.5)], "ACC_DATA2", 0.3, B); via(74.6, -7.5, "ACC_DATA2")

def line(y, nets_along, shunts, w=0.3):
    """A row at height y on top: series pads and shunt pads joined in order of x, right to left."""
    for ref, num, netname in shunts:
        (x, py), = padpos(ref, num)
        track([(x, py), (x, y)], netname, w)
    pts = {}
    for x, netname in nets_along:
        pts.setdefault(netname, []).append(x)
    for netname, xs in pts.items():
        xs = sorted(xs)
        track([(xs[0], y), (xs[-1], y)], netname, w)

def at(ref, num):
    (x, y), = padpos(ref, num)
    return x

for y, via_x, acc, f, pi, D, Cc, FB, R, Cp in ((-19.3, 75.0, "ACC_CLK", "CLK_F", "CLK_PI", "D5", "C12", "FB2", "R2", "C14"),
                                               (-7.5, 74.6, "ACC_DATA2", "DATA2_F", "DATA2_PI", "D6", "C13", "FB3", "R1", "C15")):
    line(y, [(via_x, acc), (at(D, "1"), acc), (at(Cc, "1"), acc), (at(FB, "1"), acc),
             (at(FB, "2"), f), (at(R, "1"), f),
             (at(R, "2"), pi), (at(Cp, "1"), pi)],
         [(D, "1", acc), (Cc, "1", acc), (Cp, "1", pi)])
# CLOCK to Pi pin 12 (GPIO 18), DATA2 to Pi pin 38 (GPIO 20): the same on every Pi
# Both in the strip between the header and the cooling window
track([(at("C14", "1"), -19.3), (58.1, -19.3), (58.1, 7.4), (22.34, 7.4), (22.34, 3.5), (21.07, 2.23)], "CLK_PI", 0.3)
track([(at("C15", "1"), -7.5), (59.4, -7.5), (59.4, 8.6)], "DATA2_PI", 0.3); via(59.4, 8.6, "DATA2_PI")
track([(59.4, 8.6), (55.36, 8.6), (55.36, 3.5), (54.09, 2.23)], "DATA2_PI", 0.3, B)

def stitch():
    import itertools
    items = []
    for t in board.GetTracks():
        if t.GetClass() == "PCB_TRACK":
            items.append(("seg", ToMM(t.GetStart().x)-OX, ToMM(t.GetStart().y)-OY, ToMM(t.GetEnd().x)-OX, ToMM(t.GetEnd().y)-OY, ToMM(t.GetWidth())/2))
        else:
            items.append(("pt", ToMM(t.GetPosition().x)-OX, ToMM(t.GetPosition().y)-OY, 0, 0, 0.5))
    for fp in board.GetFootprints():
        bb = fp.GetBoundingBox(False, False)
        items.append(("box", ToMM(bb.GetX())-OX, ToMM(bb.GetY())-OY, ToMM(bb.GetRight())-OX, ToMM(bb.GetBottom())-OY, 0))
    def dseg(px, py, x1, y1, x2, y2):
        dx, dy = x2-x1, y2-y1; L = dx*dx+dy*dy
        u = 0 if L == 0 else max(0, min(1, ((px-x1)*dx+(py-y1)*dy)/L))
        return math.hypot(px-(x1+u*dx), py-(y1+u*dy))
    zones_avoid = [(29.0,-13.2,57.5,-1.8),(22.9,-22.1,30.3,-15.6),(1.0,-29.0,25.6,-12.4),(1.0,-12.4,12.2,3.4)]
    n = 0
    cands = [(x, y) for x in range(3, 64, 5) for y in range(8, 55, 5)] + \
            [(x, y) for x in range(4, 86, 6) for y in (-34, -28, -1.5)] + [(x, -18) for x in range(40, 56, 6)]
    for (x, y) in cands:
        ok = True
        for it in items:
            k = it[0]
            if k == "seg" and dseg(x, y, *it[1:5]) < it[5] + 0.35 + 0.35: ok = False; break
            if k == "pt" and math.hypot(x-it[1], y-it[2]) < 1.2: ok = False; break
            if k == "box" and it[1]-0.6 < x < it[3]+0.6 and it[2]-0.6 < y < it[4]+0.6: ok = False; break
        for (a, b, c, d) in zones_avoid:
            if a-0.6 < x < c+0.6 and b-0.6 < y < d+0.6: ok = False
        # board outline margins
        if not (1.0 < x < 85.5): ok = False
        if x > 64 and y > -1.2: ok = False
        if y < -34.6 or y > 55: ok = False
        if wx1 - 1 < x < wx2 + 1 and wy1 - 1 < y < wy2 + 1: ok = False   # cooling window
        if 6 < x < 59 and wy2 < y: ok = False   # silkscreen text below it
        if ok:
            via(x, y, "GND"); n += 1
    print("stitching vias", n)

def place_refs():
    def bb(it):
        b = it.GetBoundingBox(); return (ToMM(b.GetX())-OX, ToMM(b.GetY())-OY, ToMM(b.GetRight())-OX, ToMM(b.GetBottom())-OY)
    def ov(a, b, m=0.15):
        return not (a[2] + m <= b[0] or b[2] + m <= a[0] or a[3] + m <= b[1] or b[3] + m <= a[1])
    obst = []
    for fp in board.GetFootprints():
        for p in fp.Pads(): obst.append(bb(p))
        for g in fp.GraphicalItems():
            if g.GetLayer() in (pcbnew.F_SilkS,) and g.GetClass() != "PCB_TEXT" and g.GetClass() != "FP_TEXT":
                obst.append(bb(g))
    for d in board.GetDrawings():
        if d.GetLayer() == pcbnew.F_SilkS: obst.append(bb(d))
    for t in board.GetTracks():
        if t.GetClass() == "PCB_VIA": obst.append(bb(t))
    big = {"J1", "J2", "J3", "H1", "H2", "H3", "H4"}
    for fp in sorted(board.GetFootprints(), key=lambda f: f.GetReference()):
        if fp.GetReference() in big or fp.IsFlipped():
            if fp.GetReference().startswith("H"): fp.Reference().SetVisible(False)
            continue
        r = fp.Reference(); r.SetTextSize(VECTOR2I(MM(0.8), MM(0.8))); r.SetTextThickness(MM(0.12))
        r.SetTextAngleDegrees(0)
        cy = fp.GetCourtyard(pcbnew.F_CrtYd).BBox()
        x1, y1, x2, y2 = ToMM(cy.GetX())-OX, ToMM(cy.GetY())-OY, ToMM(cy.GetRight())-OX, ToMM(cy.GetBottom())-OY
        cx, cyy = (x1+x2)/2, (y1+y2)/2
        cands = [(cx, y1-0.6), (cx, y2+0.6), (x1-1.4, cyy), (x2+1.4, cyy), (x1-1.0, y1-0.6), (x2+1.0, y1-0.6), (x1-1.0, y2+0.6), (x2+1.0, y2+0.6),
                 (cx, y1-1.6), (cx, y2+1.6), (x1-2.6, cyy), (x2+2.6, cyy)]
        placed = False
        for (x, y) in cands:
            r.SetPosition(P(x, y))
            b = bb(r)
            if b[0] < 0.4 or b[1] < -35.1 or (b[2] > 64.6 and b[3] > -0.9) or b[2] > 86.1: continue
            if b[3] > 55.6: continue
            if any(ov(b, o) for o in obst): continue
            obst.append(b); placed = True; break
        if not placed:
            r.SetLayer(pcbnew.F_Fab); r.SetPosition(P(cx, cyy)); print("ref to Fab:", fp.GetReference())

if __name__ == "__main__":
    for p in fps["J1"].Pads(): p.SetLocalZoneConnection(pcbnew.ZONE_CONNECTION_FULL)
    place_refs()
    stitch()
    fn = OUT + PROJECT + ".kicad_pcb"
    board.SetFileName(fn)
    pcbnew.SaveBoard(fn, board)
    b2 = pcbnew.LoadBoard(fn)
    b2.BuildConnectivity()
    filler = pcbnew.ZONE_FILLER(b2)
    filler.Fill(b2.Zones())
    pcbnew.SaveBoard(fn, b2)
    print("saved", fn)
