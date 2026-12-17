import json
from paths import BUILD
# ref: [x, y, rotation, side], in the Pi's frame (mm, seen from the top; y < 0 is beyond the header edge).
# Every part is on the bottom ("B"), like the connectors; only the solder jumpers JP5..JP7 are on top,
# where it can be cut. Two-pin parts keep their pads where they would be on top (gen_pcb.py).
PL = {
 "J1": [8.37, 4.77, 90, "B"],
 "J2": [80.55, -14.5, 270, "B"],   # 6 mm further from the Pi's USB/LAN ports than v1.0
 "J3": [73.7, -29.0, 180, "B"],    # DC-005: front 13.8 mm from pin 1, as far out as the mini-DIN
 "H1": [3.5, 3.5, 0, "F"], "H2": [61.5, 3.5, 0, "F"],
 # M3, at the far edge, to fix the board in a case on 7 mm standoffs: 4 mm around each is kept free
 "H3": [4.0, -31.5, 0, "F"], "H4": [66.5, -31.5, 0, "F"],
 # input: fuse, reverse-polarity FET, TVS, ferrite, bulk capacitor
 "F1": [68.5, -24.3, 180, "B"],
 "Q1": [63.0, -24.3, 0, "B"],
 "D1": [59.0, -21.6, 0, "B"],
 "R4": [63.6, -21.4, 0, "B"],
 "FB1": [52.5, -26.0, 180, "B"],   # Fair-Rite ferrite choke
 "D2": [57.0, -32.0, 180, "B"],
 "C1": [39.8, -29.5, 90, "B"],
 # TPS54340: BOOT/VIN/EN/RT on the right, SW/GND/COMP/FB on the left
 "U1": [40.0, -17.0, 180, "B"],
 "C4": [46.1, -17.635, 0, "B"], "C2": [46.1, -20.2, 0, "B"], "C3": [46.1, -22.2, 0, "B"],
 "R5": [49.8, -19.0, 270, "B"], "R6": [52.0, -16.365, 0, "B"],
 "R10": [45.5, -14.0, 0, "B"],
 "C5": [40.0, -21.0, 180, "B"],
 "D7": [31.0, -18.905, 180, "B"],    # cathode level with U1 pin 8
 "L1": [28.5, -29.5, 180, "B"],
 "R8": [39.5, -13.0, 0, "B"], "R7": [39.5, -11.05, 180, "B"], "C11": [39.54, -9.1, 180, "B"],  # FB pads in one column
 "R11": [31.5, -13.6, 180, "B"], "C17": [31.46, -11.6, 180, "B"], "C16": [27.9, -13.6, 180, "B"],
 # 5.1 V
 "C7": [18.5, -33.2, 0, "B"], "C8": [18.5, -30.8, 0, "B"], "C9": [18.5, -28.4, 0, "B"],
 "C10": [18.5, -26.2, 0, "B"], "C18": [18.5, -23.6, 0, "B"],
 "D3": [12.0, -31.0, 0, "B"],
 # status LEDs: light guide LP1 at the far end (the Pi's SD card side), the light out at -x. It sits 2 mm
 # from the board edge (x -2), like it did before the board grew 2 mm; its heads reach x -6.0, 3 mm past a
 # micro SD card in the Pi (out to about x -3), so they go through the wall of a case that has room for the card. R9 beside it; R12..R14 by header pins 11, 13 and 15.
 "LP1": [8.14, -25.4, 180, "B"],
 "D4": [8.14, -25.4, 0, "B"], "D8": [5.6, -25.4, 0, "B"], "D9": [3.06, -25.4, 0, "B"], "D10": [0.52, -25.4, 0, "B"],
 "R9": [13.6, -26.2, 180, "B"],
 "R14": [12.5, -4.9, 90, "B"], "R13": [14.5, -4.9, 90, "B"], "R12": [16.5, -4.9, 90, "B"],
 # RF filter per line, from the connector: ESD, 47p, ferrite, 470R, 33p. CLOCK at y -19.3, DATA2 at y -7.5;
 # pad 1 of every part on the line
 "D5": [71.6, -18.25, 270, "B"], "C12": [69.5, -18.35, 270, "B"], "FB2": [66.6, -19.3, 180, "B"],
 "R2": [62.9, -19.3, 180, "B"], "C14": [60.2, -18.35, 270, "B"],
 "D6": [71.6, -6.45, 270, "B"], "C13": [69.5, -6.55, 270, "B"], "FB3": [66.6, -7.5, 180, "B"],
 "R1": [62.9, -7.5, 180, "B"], "C15": [60.2, -6.55, 270, "B"],
 # CS filter, a row between the two (y -12.5)
 "D11": [71.6, -11.45, 270, "B"], "C19": [69.5, -11.55, 270, "B"], "FB4": [66.6, -12.5, 180, "B"],
 "R15": [62.9, -12.5, 180, "B"], "C20": [60.2, -11.55, 270, "B"],
 # Pi 5 CS jumpers on top, above the header
 # break-off part over the Pi: the Pi's far holes and the 40 mm fan over the SoC
 "H5": [3.5, 52.5, 0, "F"], "H6": [61.5, 52.5, 0, "F"], "FAN1": [29.5, 32.0, 0, "F"],
 # fan connector on top at the left of the header (pins up from y -4: GND, +5V, TACH, PWM), drive below it
 "J4": [4.0, -4.0, 90, "F"],
 # lined up with the connector: J4 pin 3 -> R18 and pin 4 -> Q2 drain straight across; the gate, R17 and R16
 # in one column
 "R18": [7.0, -8.09, 270, "B"], "Q2": [6.7, -12.44, 90, "B"], "R17": [6.66, -15.84, 0, "B"], "R16": [5.75, -18.71, 270, "B"],
 "JP5": [46.4, -6.3, 90, "F"], "JP7": [50.6, -6.95, 90, "F"], "JP6": [54.8, -6.3, 90, "F"],
}
json.dump(PL, open(BUILD + "placement.json", "w"))
