"""Footprints for parts that KiCad's library does not have, in PiSCU.pretty.

The sizes come from measuring the parts, not from a datasheet: check them against
the real parts before ordering."""
from paths import OUT

def footprint(name, descr, body, pad, pitch, height):
    """Two SMD pads on the x axis, `pitch` centre to centre; body (length, width) in the middle."""
    bl, bw = body
    pl, pw = pad
    outer_x = max(bl, pitch + pl) / 2
    outer_y = max(bw, pw) / 2
    cx, cy = outer_x + 0.25, outer_y + 0.25
    L = [f'(footprint "{name}" (version 20240108) (generator "piscu_mk_fp")',
         '  (layer "F.Cu")',
         f'  (descr "{descr}")',
         '  (attr smd)',
         f'  (fp_text reference "REF**" (at 0 {-outer_y - 1.2:.2f}) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))',
         f'  (fp_text value "{name}" (at 0 {outer_y + 1.2:.2f}) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))',
         '  (fp_text user "${REFERENCE}" (at 0 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))']
    def rect(x, y, layer, w):
        L.append(f'  (fp_rect (start {-x:.3f} {-y:.3f}) (end {x:.3f} {y:.3f}) (stroke (width {w}) (type solid)) (fill none) (layer "{layer}"))')
    rect(bl / 2, bw / 2, "F.Fab", 0.1)
    rect(cx, cy, "F.CrtYd", 0.05)
    # silkscreen: the long sides of the body, clear of the pads
    sx = pitch / 2 - pl / 2 - 0.3
    sy = bw / 2 + 0.15
    if sx > 0.5:
        for y in (-sy, sy):
            L.append(f'  (fp_line (start {-sx:.3f} {y:.3f}) (end {sx:.3f} {y:.3f}) (stroke (width 0.12) (type solid)) (layer "F.SilkS"))')
    for n, x in (("1", -pitch / 2), ("2", pitch / 2)):
        L.append(f'  (pad "{n}" smd roundrect (at {x:.3f} 0) (size {pl} {pw}) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.1))')
    L.append(')')
    open(OUT + f"PiSCU.pretty/{name}.kicad_mod", "w", encoding="utf-8", newline="\n").write("\n".join(L) + "\n")

# Fair-Rite 2744555577, 2-1/2 turn SM wide band choke (catalogue drawing): 11.00 max long over the
# wire ends, 5.00 +-0.25 wide, 5.00 max high; terminal D = 2.50 +-0.5 at each end, under the body.
# Fair-Rite gives no land pattern. The wire runs lengthwise in the middle groove and is bare near the ends,
# where it bends round the body: pads from 2.2 mm from the centre to 0.5 mm past the bends (checked on a
# 1:1 print with the real part: 0.9 mm stuck out too far).
footprint("Fair-Rite_2744555577", "Fair-Rite 2744555577 SM wide band choke, 11 x 5 x 5 mm; terminals 2.5 mm per end",
          body=(11.0, 5.0), pad=(3.8, 3.0), pitch=8.2, height=5.0)
# L1: shielded power inductor (PISM), body 12.7 x 10 mm, a metal tab about 2.3 x 2 mm at each short side,
# about 10 mm centre to centre (measured from a photo): pads 3.0 x 2.8 mm, 0.55 mm past the body.
footprint("L_12.7x10mm", "Shielded power inductor PISM, 12.7 x 10 mm, tabs on the short sides; CHECK before ordering",
          body=(12.7, 10.0), pad=(3.0, 2.8), pitch=10.8, height=6.0)
print("footprints ok")

def write(name, lines):
    open(OUT + f"PiSCU.pretty/{name}.kicad_mod", "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")

def head(name, descr, attr):
    return [f'(footprint "{name}" (version 20240108) (generator "piscu_mk_fp")', '  (layer "F.Cu")',
            f'  (descr "{descr}")', f'  (attr {attr})']

# 0805 LED with the pads across, as MENTOR draws them under its light guides: pad 1 (K) at +y
L = head("LED_0805_Mentor", "0805 chip LED under a MENTOR light guide (pads 2.6 mm overall)", "smd")
L += ['  (fp_text reference "REF**" (at 0 -2.2) (layer "F.SilkS") (effects (font (size 0.8 0.8) (thickness 0.12))))',
      '  (fp_text value "LED_0805_Mentor" (at 0 2.2) (layer "F.Fab") (effects (font (size 0.8 0.8) (thickness 0.12))))',
      '  (fp_rect (start -0.65 -1.0) (end 0.65 1.0) (stroke (width 0.1) (type solid)) (fill none) (layer "F.Fab"))',
      '  (fp_line (start -0.65 0.6) (end 0.65 0.6) (stroke (width 0.1) (type solid)) (layer "F.Fab"))',
      '  (fp_rect (start -0.85 -1.5) (end 0.85 1.5) (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd"))',
      '  (pad "1" smd roundrect (at 0 0.8) (size 1.2 0.9) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.15))',
      '  (pad "2" smd roundrect (at 0 -0.8) (size 1.2 0.9) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.15))', ')']
write("LED_0805_Mentor", L)

# MENTOR 1296.1004: horizontal 4-way light guide, 2 mm heads at 2.54 mm. Origin on LED 1 (rear);
# the LEDs follow at +2.54 mm in x, the light leaves at +x. Layout suggestion of the datasheet
# (catalogue LL page 30): two press-fit pegs, holes 1.5 mm. Body 4.9 mm wide, head tip 15.7 mm from the back.
L = head("Mentor_1296.1004", "MENTOR 1296.1004 light guide, 4-way, horizontal, 2 mm; LEDs at 0/2.54/5.08/7.62 mm", "through_hole")
L += ['  (fp_text reference "REF**" (at 4 -3.6) (layer "F.Fab") (effects (font (size 0.8 0.8) (thickness 0.12))))',
      '  (fp_text value "Mentor_1296.1004" (at 4 3.6) (layer "F.Fab") (effects (font (size 0.8 0.8) (thickness 0.12))))',
      '  (fp_rect (start -1.56 -2.45) (end 9.1 2.45) (stroke (width 0.1) (type solid)) (fill none) (layer "F.Fab"))']
for i in range(4):
    y = -1.5 + i * 1.0
    L.append(f'  (fp_line (start 9.1 {y:.2f}) (end 14.14 {y:.2f}) (stroke (width 0.1) (type solid)) (layer "F.Fab"))')
for x, y in ((6.35, -2.05), (1.27, 2.05)):
    L.append(f'  (pad "" np_thru_hole circle (at {x} {y}) (size 1.5 1.5) (drill 1.5) (layers "*.Cu" "*.Mask"))')
L.append(')')
write("Mentor_1296.1004", L)
print("light guide footprints ok")

# 40 mm fan on the break-off part: air hole 37 mm, four M3 holes 32 mm apart (fan screws, 3.4 mm)
L = head("Fan_40mm", "40 x 40 mm fan: 37 mm air hole, M3 holes on 32 mm", "through_hole")
L += ['  (fp_text reference "REF**" (at 0 -21.5) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))',
      '  (fp_text value "Fan_40mm" (at 0 21.5) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))',
      '  (fp_rect (start -20 -20) (end 20 20) (stroke (width 0.12) (type solid)) (fill none) (layer "F.SilkS"))',
      '  (fp_circle (center 0 0) (end 18.5 0) (stroke (width 0.1) (type solid)) (fill none) (layer "Edge.Cuts"))']
for x in (-16, 16):
    for y in (-16, 16):
        L.append(f'  (pad "" np_thru_hole circle (at {x} {y}) (size 3.4 3.4) (drill 3.4) (layers "*.Cu" "*.Mask"))')
L.append(')')
write("Fan_40mm", L)

# Mouse bites over the full width of the board (65 mm): one row of 0.5 mm holes at 0.8 mm, on the break line
L = head("MouseBite_Line_65mm", "Mouse bites over 65 mm: 80 holes of 0.5 mm at 0.8 mm", "board_only exclude_from_pos_files exclude_from_bom")
L += ['  (fp_text reference "REF**" (at 0 -1.5) (layer "F.Fab") (hide yes) (effects (font (size 0.8 0.8) (thickness 0.12))))',
      '  (fp_text value "MouseBite_Line_65mm" (at 0 1.5) (layer "F.Fab") (hide yes) (effects (font (size 0.8 0.8) (thickness 0.12))))']
for i in range(80):
    L.append(f'  (pad "" np_thru_hole circle (at {-31.6 + 0.8 * i:.2f} 0) (size 0.5 0.5) (drill 0.5) (layers "*.Cu" "*.Mask"))')
L.append(')')
write("MouseBite_Line_65mm", L)
print("fan and mouse bite footprints ok")
