"""Single source of truth for the PiSCU-LAN HAT: parts, nets, footprints."""

PROJECT = "PiSCU-LAN-HAT"

GND_PINS = [6, 9, 14, 20, 25, 30, 34, 39]

def header_pins():
    m = {}
    for p in range(1, 41):
        m[str(p)] = None          # NC
    for p in (2, 4):
        m[str(p)] = "+5V"
    for p in GND_PINS:
        m[str(p)] = "GND"
    # The same on every Pi: the audio port of a Pi 3, 4 or Zero 2 W, the PIO of a Pi 5.
    m["12"] = "CLK_GPIO18"   # GPIO18 PCM_CLK, through JP5 1-2
    m["38"] = "DATA_GPIO20"  # GPIO20 PCM_DIN, through JP6 1-2
    # status LEDs, active high (GPIO 19 and 21 stay free: PCM on a Pi 3/4)
    m["15"] = "LED_SCOPE"  # GPIO22
    m["13"] = "LED_NET"    # GPIO27
    m["11"] = "LED_BT"     # GPIO17
    # Pi 5 wiring with CS (as before December 2026): DATA GPIO23, CS GPIO24, CLOCK GPIO25,
    # either/or with JP5 and JP6 (2-3), CS through JP7
    m["16"] = "DATA_GPIO23"
    m["18"] = "CS_GPIO24"
    m["22"] = "CLK_GPIO25"
    # 40 mm fan (4-wire, on the break-off part): PWM on GPIO13 (PWM1), tacho on GPIO6
    m["33"] = "FAN_PWM_PI"
    m["31"] = "FAN_TACH_PI"
    return m

# ref: (lib_id, value, footprint, {pin: net}, extra fields, side)
PARTS = {
 "J1": ("Connector_Generic:Conn_02x20_Odd_Even", "RPi GPIO 2x20 female",
        "Connector_PinSocket_2.54mm:PinSocket_2x20_P2.54mm_Vertical", header_pins(),
        {"MPN": "Samtec SSW-120-01-T-D (of 2x20 female header 8.5 mm)"}),
 "J2": ("PiSCU:Mini-DIN-6_Shield", "ACC scope (Mini-DIN-6)",
        "PiSCU:MiniDIN-6_Kycon_KMDGX-6S-BS_Horizontal",
        {"1": "GND", "2": "ACC_DATA2", "3": "ACC_CLK", "4": "ACC_CS",
         "5": None, "6": None, "SH": "GND"},  # 5/6 CNT: the heartbeat loop ACC 11-12 is in the plug
        {"MPN": "Kycon KMDGX-6S-BS"}),
 # Per scope line, against RF from the transmitter: ESD diode and 47 pF to GND at the connector,
# a ferrite bead, 470 R and 33 pF at the Pi. Together a low-pass of about 10 MHz; the 2 MHz
# signal passes, clock and data delayed alike. C14/C15 can be left out if the edges get too slow.
 "D5": ("Device:D_TVS", "PESD3V3L1BA", "Diode_SMD:D_SOD-323", {"1": "ACC_CLK", "2": "GND"}, {"MPN": "Nexperia PESD3V3L1BA"}),
 "C12": ("Device:C", "47p C0G", "Capacitor_SMD:C_0805_2012Metric", {"1": "ACC_CLK", "2": "GND"}, {}),
 "FB2": ("Device:FerriteBead", "ferriet 0805", "Inductor_SMD:L_0805_2012Metric", {"1": "ACC_CLK", "2": "CLK_F"}, {"MPN": "0805 ferriet, bv. Murata BLM21BD102SN1 (1k@100MHz)"}),
 "R2": ("Device:R", "470", "Resistor_SMD:R_0805_2012Metric", {"1": "CLK_F", "2": "CLK_PI"}, {}),
 "C14": ("Device:C", "33p C0G", "Capacitor_SMD:C_0805_2012Metric", {"1": "CLK_PI", "2": "GND"}, {}),
 "D6": ("Device:D_TVS", "PESD3V3L1BA", "Diode_SMD:D_SOD-323", {"1": "ACC_DATA2", "2": "GND"}, {"MPN": "Nexperia PESD3V3L1BA"}),
 "C13": ("Device:C", "47p C0G", "Capacitor_SMD:C_0805_2012Metric", {"1": "ACC_DATA2", "2": "GND"}, {}),
 "FB3": ("Device:FerriteBead", "ferriet 0805", "Inductor_SMD:L_0805_2012Metric", {"1": "ACC_DATA2", "2": "DATA2_F"}, {"MPN": "0805 ferriet, bv. Murata BLM21BD102SN1 (1k@100MHz)"}),
 "R1": ("Device:R", "470", "Resistor_SMD:R_0805_2012Metric", {"1": "DATA2_F", "2": "DATA2_PI"}, {}),
 "C15": ("Device:C", "33p C0G", "Capacitor_SMD:C_0805_2012Metric", {"1": "DATA2_PI", "2": "GND"}, {}),
 # CS (ACC pin 6) gets the same filter; it reaches the Pi only through JP7
 "D11": ("Device:D_TVS", "PESD3V3L1BA", "Diode_SMD:D_SOD-323", {"1": "ACC_CS", "2": "GND"}, {"MPN": "Nexperia PESD3V3L1BA"}),
 "C19": ("Device:C", "47p C0G", "Capacitor_SMD:C_0805_2012Metric", {"1": "ACC_CS", "2": "GND"}, {}),
 "FB4": ("Device:FerriteBead", "ferriet 0805", "Inductor_SMD:L_0805_2012Metric", {"1": "ACC_CS", "2": "CS_F"}, {"MPN": "0805 ferriet, bv. Murata BLM21BD102SN1 (1k@100MHz)"}),
 "R15": ("Device:R", "470", "Resistor_SMD:R_0805_2012Metric", {"1": "CS_F", "2": "CS_PI"}, {}),
 "C20": ("Device:C", "33p C0G", "Capacitor_SMD:C_0805_2012Metric", {"1": "CS_PI", "2": "GND"}, {}),
 # Either/or: JP5 and JP6 1-2 (as delivered) = pins 12 and 38, every Pi; 2-3 = pins 22 and 16,
 # the Pi 5 wiring with CS, then also close JP7
 "JP5": ("Jumper:SolderJumper_3_Bridged12", "CLK: 1-2 pin 12, 2-3 pin 22", "Jumper:SolderJumper-3_P1.3mm_Bridged12_RoundedPad1.0x1.5mm",
         {"1": "CLK_GPIO18", "2": "CLK_PI", "3": "CLK_GPIO25"}, {}),
 "JP6": ("Jumper:SolderJumper_3_Bridged12", "DATA: 1-2 pin 38, 2-3 pin 16", "Jumper:SolderJumper-3_P1.3mm_Bridged12_RoundedPad1.0x1.5mm",
         {"1": "DATA_GPIO20", "2": "DATA2_PI", "3": "DATA_GPIO23"}, {}),
 "JP7": ("Jumper:SolderJumper_2_Open", "Pi5 CS: CS pin 18", "Jumper:SolderJumper-2_P1.3mm_Open_RoundedPad1.0x1.5mm",
         {"1": "CS_PI", "2": "CS_GPIO24"}, {}),
 # ---- power -------------------------------------------------------------
 "J3": ("Connector:Barrel_Jack_Switch", "13.8V DC in (5.5/2.1)",
        "Connector_BarrelJack:BarrelJack_Horizontal",
        {"1": "VIN_RAW", "2": "GND", "3": None}, {"MPN": "DC-005 (platte pinnen)"}),
 "F1": ("Device:Fuse", "3A slow", "Fuse:Fuse_1206_3216Metric",
        {"1": "VIN_RAW", "2": "VIN_F"}, {"MPN": "Bourns SF-1206S300-2"}),
 "Q1": ("Transistor_FET:DMP3099L", "DMP3099L", "Package_TO_SOT_SMD:SOT-23",
        {"1": "GATE", "2": "VIN_P", "3": "VIN_F"}, {"MPN": "Diodes DMP3099L-7"}),
 "R4": ("Device:R", "100k", "Resistor_SMD:R_0805_2012Metric", {"1": "GATE", "2": "GND"}, {}),
 "D1": ("Device:D_Zener", "12V", "Diode_SMD:D_SOD-123", {"1": "VIN_P", "2": "GATE"},
        {"MPN": "BZT52C12"}),
 "D2": ("Device:D_TVS", "SMBJ18CA", "Diode_SMD:D_SMB", {"1": "VIN_P", "2": "GND"}, {}),
 "FB1": ("Device:FerriteBead", "Fair-Rite 2744555577", "PiSCU:Fair-Rite_2744555577",
         {"1": "VIN_P", "2": "VIN"}, {"MPN": "Fair-Rite 2744555577 (SM bead, 10x5x5 mm)"}),
 "C1": ("Device:C_Polarized", "47u 35V", "Capacitor_SMD:CP_Elec_6.3x7.7",
        {"1": "VIN", "2": "GND"}, {"MPN": "Panasonic EEE-FK1V470P"}),
 # TPS54340 buck, 13.8 V -> 5.1 V, about 620 kHz. Passives 0603, the five output capacitors 0805.
 "C2": ("Device:C", "2u2/50V X5R", "Capacitor_SMD:C_0805_2012Metric", {"1": "VIN", "2": "GND"}, {"MPN": "Murata GRM188R61H225KE11"}),
 "C3": ("Device:C", "2u2/50V X5R", "Capacitor_SMD:C_0805_2012Metric", {"1": "VIN", "2": "GND"}, {"MPN": "Murata GRM188R61H225KE11"}),
 "C4": ("Device:C", "100n/50V", "Capacitor_SMD:C_0805_2012Metric", {"1": "VIN", "2": "GND"}, {}),
 "U1": ("Regulator_Switching:TPS54340DDA", "TPS54340DDA",
        "Package_SO:Texas_HSOP-8-1EP_3.9x4.9mm_P1.27mm_ThermalVias",
        {"1": "BOOT", "2": "VIN", "3": "EN", "4": "RT", "5": "FB", "6": "COMP",
         "7": "GND", "8": "SW", "9": "GND"}, {"MPN": "TI TPS54340DDAR"}),
 # EN divider: starts at about 9 V, stops below about 8 V
 "R5": ("Device:R", "226k", "Resistor_SMD:R_0805_2012Metric", {"1": "VIN", "2": "EN"}, {}),
 "R6": ("Device:R", "33k2", "Resistor_SMD:R_0805_2012Metric", {"1": "EN", "2": "GND"}, {}),
 "R10": ("Device:R", "162k", "Resistor_SMD:R_0805_2012Metric", {"1": "RT", "2": "GND"}, {}),
 "C5": ("Device:C", "100n", "Capacitor_SMD:C_0805_2012Metric", {"1": "BOOT", "2": "SW"}, {}),
 "D7": ("Device:D_Schottky", "MBRS340 (B34)", "Diode_SMD:D_SMC", {"1": "SW", "2": "GND"},
        {"MPN": "onsemi MBRS340T3G"}),
 "L1": ("Device:L", "4.7u", "PiSCU:L_12.7x10mm",
        {"1": "SW", "2": "+5V"}, {"MPN": "PISM 4.7 uH, afgeschermd, footprint 12.7x10 mm"}),
 "C7": ("Device:C", "22u/10V X5R", "Capacitor_SMD:C_0805_2012Metric", {"1": "+5V", "2": "GND"}, {"MPN": "Murata GRM21BR61A226ME44"}),
 "C8": ("Device:C", "22u/10V X5R", "Capacitor_SMD:C_0805_2012Metric", {"1": "+5V", "2": "GND"}, {"MPN": "Murata GRM21BR61A226ME44"}),
 "C9": ("Device:C", "22u/10V X5R", "Capacitor_SMD:C_0805_2012Metric", {"1": "+5V", "2": "GND"}, {"MPN": "Murata GRM21BR61A226ME44"}),
 "C10": ("Device:C", "22u/10V X5R", "Capacitor_SMD:C_0805_2012Metric", {"1": "+5V", "2": "GND"}, {"MPN": "Murata GRM21BR61A226ME44"}),
 "C18": ("Device:C", "22u/10V X5R", "Capacitor_SMD:C_0805_2012Metric", {"1": "+5V", "2": "GND"}, {"MPN": "Murata GRM21BR61A226ME44"}),
 # Feedback: 0.8 V * (1 + 53k6/10k) = 5.09 V
 "R7": ("Device:R", "53k6", "Resistor_SMD:R_0805_2012Metric", {"1": "+5V", "2": "FB"}, {}),
 "R8": ("Device:R", "10k", "Resistor_SMD:R_0805_2012Metric", {"1": "FB", "2": "GND"}, {}),
 "C11": ("Device:C", "DNP (Cff)", "Capacitor_SMD:C_0805_2012Metric", {"1": "+5V", "2": "FB"}, {}),
 # Compensation, crossover about 25 kHz
 "R11": ("Device:R", "12k1", "Resistor_SMD:R_0805_2012Metric", {"1": "COMP", "2": "COMP_RC"}, {}),
 "C16": ("Device:C", "6n8", "Capacitor_SMD:C_0805_2012Metric", {"1": "COMP_RC", "2": "GND"}, {}),
 "C17": ("Device:C", "47p", "Capacitor_SMD:C_0805_2012Metric", {"1": "COMP", "2": "GND"}, {}),
 "D3": ("Device:D_TVS", "SMAJ5.0CA", "Diode_SMD:D_SMA", {"1": "+5V", "2": "GND"}, {}),
 "R9": ("Device:R", "1k", "Resistor_SMD:R_0805_2012Metric", {"1": "+5V", "2": "LED_A"}, {}),
 # Status LEDs under a MENTOR 1296.1004 light guide (4 x 2 mm, SD card side): 0805, max 1.25 mm high.
 # D4 Power on +5V; D8 scope, D9 LAN/WiFi, D10 Bluetooth from the Pi, active high.
 "D4": ("Device:LED", "groen PWR", "PiSCU:LED_0805_Mentor", {"1": "GND", "2": "LED_A"}, {}),
 "R12": ("Device:R", "470", "Resistor_SMD:R_0805_2012Metric", {"1": "LED_SCOPE", "2": "LED_SCOPE_A"}, {}),
 "D8": ("Device:LED", "groen SCOPE", "PiSCU:LED_0805_Mentor", {"1": "GND", "2": "LED_SCOPE_A"}, {}),
 "R13": ("Device:R", "470", "Resistor_SMD:R_0805_2012Metric", {"1": "LED_NET", "2": "LED_NET_A"}, {}),
 "D9": ("Device:LED", "groen LAN/WIFI", "PiSCU:LED_0805_Mentor", {"1": "GND", "2": "LED_NET_A"}, {}),
 "R14": ("Device:R", "470", "Resistor_SMD:R_0805_2012Metric", {"1": "LED_BT", "2": "LED_BT_A"}, {}),
 "D10": ("Device:LED", "groen BT", "PiSCU:LED_0805_Mentor", {"1": "GND", "2": "LED_BT_A"}, {}),
 "LP1": ("Mechanical:MountingHole", "Mentor 1296.1004", "PiSCU:Mentor_1296.1004", {},
         {"MPN": "MENTOR 1296.1004 (lichtleider 4-voudig, liggend, 2 mm)"}),
 "H1": ("Mechanical:MountingHole", "M2.5", "MountingHole:MountingHole_2.7mm_M2.5", {}, {}),
 "H2": ("Mechanical:MountingHole", "M2.5", "MountingHole:MountingHole_2.7mm_M2.5", {}, {}),
 # On the far side, to fix the board in a case: back (x = 0 end) and front (connector end)
 "H3": ("Mechanical:MountingHole", "M3", "MountingHole:MountingHole_3.2mm_M3", {}, {}),
 "H4": ("Mechanical:MountingHole", "M3", "MountingHole:MountingHole_3.2mm_M3", {}, {}),
 # Break-off part over the Pi, with a 40 mm fan over the SoC; the Pi's two far holes
 "H5": ("Mechanical:MountingHole", "M2.5", "MountingHole:MountingHole_2.7mm_M2.5", {}, {}),
 "H6": ("Mechanical:MountingHole", "M2.5", "MountingHole:MountingHole_2.7mm_M2.5", {}, {}),
 "FAN1": ("Mechanical:MountingHole", "Fan 40x40 5V 4-wire PWM", "PiSCU:Fan_40mm", {},
          {"MPN": "40x40x10 mm fan, 5 V, 4-wire PWM (bv. Noctua NF-A4x10 5V PWM)"}),
 # Fan connector (top, fixed part) and its drive: open-drain PWM, so the 5 V pull-up in the fan never
 # reaches the GPIO. Inverted: GPIO low (or the Pi off/booting) = full speed.
 "J4": ("Connector_Generic:Conn_01x04", "Fan (JST-XH 4p)", "Connector_JST:JST_XH_B4B-XH-A_1x04_P2.50mm_Vertical",
        {"1": "GND", "2": "+5V", "3": "FAN_TACH", "4": "FAN_PWM"}, {"MPN": "JST B4B-XH-A"}),
 "Q2": ("Transistor_FET:2N7002", "2N7002", "Package_TO_SOT_SMD:SOT-23",
        {"1": "FAN_G", "2": "GND", "3": "FAN_PWM"}, {"MPN": "2N7002"}),
 "R16": ("Device:R", "100", "Resistor_SMD:R_0805_2012Metric", {"1": "FAN_PWM_PI", "2": "FAN_G"}, {}),
 "R17": ("Device:R", "100k", "Resistor_SMD:R_0805_2012Metric", {"1": "FAN_G", "2": "GND"}, {}),
 "R18": ("Device:R", "1k", "Resistor_SMD:R_0805_2012Metric", {"1": "FAN_TACH", "2": "FAN_TACH_PI"}, {}),
}
DNP = {"C11"}
