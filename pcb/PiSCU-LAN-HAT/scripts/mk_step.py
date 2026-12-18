"""STEP versions of the models mk_3d.py makes, so that a STEP export of the board has the parts too.

mk_3d.py writes each model's shapes as data to build/<name>.json; this script builds them as solids
and writes 3d/<name>.step next to the .wrl. KiCad's STEP export takes them in place of the VRML
models with --subst-models.
Needs the OpenCASCADE bindings, which KiCad's own Python lacks: pip install cadquery-ocp
Footprint frame as in mk_3d.py (mm, y down); STEP is y up."""
import json, os, re, sys
from paths import OUT
from OCP.gp import gp_Pnt, gp_Ax2, gp_Dir, gp_Vec
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon, BRepBuilderAPI_MakeFace
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ColorType
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.Interface import Interface_Static
from OCP.IFSelect import IFSelect_RetDone


def P(x, y, z):            # footprint mm (y down) -> STEP mm (y up)
    return gp_Pnt(x, -y, z)


def solid(kind, a):
    if kind == "box":
        x0, x1, y0, y1, z0, z1 = a
        return BRepPrimAPI_MakeBox(P(min(x0, x1), max(y0, y1), min(z0, z1)),
                                   P(max(x0, x1), min(y0, y1), max(z0, z1))).Shape()
    if kind == "cyl":
        axis, cx, cy, cz, r, length = a
        d = {"x": (1, 0, 0), "y": (0, -1, 0), "z": (0, 0, 1)}[axis]
        h = length / 2
        base = P(cx, cy, cz).Translated(gp_Vec(*d).Multiplied(-h))
        return BRepPrimAPI_MakeCylinder(gp_Ax2(base, gp_Dir(*d)), r, length).Shape()
    if kind == "prism_y":
        poly, y0, y1 = a
        w = BRepBuilderAPI_MakePolygon()
        for x, z in poly:
            w.Add(P(x, y0, z))
        w.Close()
        face = BRepBuilderAPI_MakeFace(w.Wire()).Face()
        return BRepPrimAPI_MakePrism(face, gp_Vec(0, -(y1 - y0), 0)).Shape()
    raise ValueError(kind)


def write_step(name, data, solids=None):
    """solids: [(shape, colour name)] instead of data["prims"]"""
    doc = TDocStd_Document(TCollection_ExtendedString("XmlOcaf"))
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    colours = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    for shape, c in solids or [(solid(kind, a), c) for kind, a, c in data["prims"]]:
        lab = shapes.AddShape(shape, False)
        r, g, b = data["colours"][c][:3]
        colours.SetColor(lab, Quantity_Color(r, g, b, Quantity_TOC_RGB), XCAFDoc_ColorType.XCAFDoc_ColorSurf)
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    Interface_Static.SetCVal_s("write.step.schema", "AP214IS")
    w = STEPCAFControl_Writer()
    w.SetColorMode(True)
    w.Transfer(doc, STEPControl_AsIs)
    out = OUT + f"3d/{name}.step"
    if w.Write(out) != IFSelect_RetDone:
        sys.exit(f"could not write {out}")
    # KiCad compares nothing in the header, but a fixed timestamp keeps git quiet on rebuilds
    s = open(out, encoding="utf-8").read()
    s = re.sub(r"FILE_NAME\('([^']*)','[^']*'", r"FILE_NAME('\1','2026-01-01T00:00:00'", s, count=1)
    open(out, "w", encoding="utf-8", newline="\n").write(s)


build = OUT + "scripts/build/"
for fn in sorted(os.listdir(build)):
    name = fn[:-5]
    if fn.endswith(".json") and os.path.exists(OUT + f"3d/{name}.wrl"):
        write_step(name, json.load(open(build + fn)))
        print(name + ".step")

# J2: TE's own model of the 5749265-1 (a mini-DIN-6 with the same outline and pin pattern as the Kycon
# KMDGX-6S-BS: 14.0 x 12.83 x 13.0, pins 3.5 down, side tabs 5.5 and centre fork 4.7 behind the front),
# in place of our block. In TE's file the front is at y -4.7 and the plug goes in towards +y: turned
# 180 degrees and moved so that the front lies at footprint y -6.45 and the tabs on the footprint slots.
# Its pin rows sit 0.16 mm nearer the front than Kycon's (8.34 against 8.5): only the pins, not the body.
TE = OUT + "3d/5749265-1, TE mini DIN 6p.stp"
if os.path.exists(TE):
    from OCP.STEPControl import STEPControl_Reader
    from OCP.gp import gp_Trsf, gp_Ax1
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopAbs import TopAbs_SHELL
    import math
    rd = STEPControl_Reader()
    rd.ReadFile(TE)
    rd.TransferRoots()
    rot, mov = gp_Trsf(), gp_Trsf()
    rot.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), math.pi)
    mov.SetTranslation(gp_Vec(0, 6.45 - 4.7, 0))
    tr = mov.Multiplied(rot)
    parts, e, i = [], TopExp_Explorer(rd.OneShape(), TopAbs_SHELL), 0
    while e.More():   # shells 0 and 1 are the plastic insert, the rest metal
        parts.append((BRepBuilderAPI_Transform(e.Current(), tr, True).Shape(), "black" if i < 2 else "metal"))
        i += 1
        e.Next()
    name = "MiniDIN-6_Kycon_KMDGX-6S-BS_Horizontal"
    write_step(name, json.load(open(build + name + ".json")), parts)
    print(name + ".step from TE 5749265-1")
