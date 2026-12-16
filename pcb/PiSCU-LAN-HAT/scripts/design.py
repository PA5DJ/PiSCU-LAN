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
    m["12"] = "CLK_PI"     # GPIO18 PCM_CLK
    m["38"] = "DATA2_PI"   # GPIO20 PCM_DIN
    return m

# ref: (lib_id, value, footprint, {pin: net}, extra fields, side)
PARTS = {
 "J1": ("Connector_Generic:Conn_02x20_Odd_Even", "RPi GPIO 2x20 female",
        "Connector_PinSocket_2.54mm:PinSocket_2x20_P2.54mm_Vertical", header_pins(),
        {"MPN": "Samtec SSW-120-01-T-D (of 2x20 female header 8.5 mm)"}),
 "J2": ("PiSCU:Mini-DIN-6_Shield", "ACC scope (Mini-DIN-6)",
        "PiSCU:MiniDIN-6_Kycon_KMDGX-6S-BS_Horizontal",
        {"1": "GND", "2": "ACC_DATA2", "3": "ACC_CLK", "4": None,  # 4 = CS: not used
         "5": "ACC_CNT_TX", "6": "ACC_CNT_RX", "SH": "GND"},
        {"MPN": "Kycon KMDGX-6S-BS"}),
 # Per scope line, against RF from the transmitter: ESD diode and 47 pF to GND at the connector,
# a ferrite bead, 470 R and 33 pF at the Pi. Together a low-pass of about 10 MHz; the 2 MHz
# signal passes, clock and data delayed alike. C14/C15 can be left out if the edges get too slow.
 "D5": ("Device:D_TVS", "PESD3V3L1BA", "Diode_SMD:D_SOD-323", {"1": "ACC_CLK", "2": "GND"}, {"MPN": "Nexperia PESD3V3L1BA"}),
 "C12": ("Device:C", "47p C0G", "Capacitor_SMD:C_0603_1608Metric", {"1": "ACC_CLK", "2": "GND"}, {}),
 "FB2": ("Device:FerriteBead", "ferriet 0805", "Inductor_SMD:L_0805_2012Metric", {"1": "ACC_CLK", "2": "CLK_F"}, {"MPN": "0805 ferriet, bv. Murata BLM21BD102SN1 (1k@100MHz)"}),
 "R2": ("Device:R", "470", "Resistor_SMD:R_0805_2012Metric", {"1": "CLK_F", "2": "CLK_PI"}, {}),
 "C14": ("Device:C", "33p C0G", "Capacitor_SMD:C_0603_1608Metric", {"1": "CLK_PI", "2": "GND"}, {}),
 "D6": ("Device:D_TVS", "PESD3V3L1BA", "Diode_SMD:D_SOD-323", {"1": "ACC_DATA2", "2": "GND"}, {"MPN": "Nexperia PESD3V3L1BA"}),
 "C13": ("Device:C", "47p C0G", "Capacitor_SMD:C_0603_1608Metric", {"1": "ACC_DATA2", "2": "GND"}, {}),
 "FB3": ("Device:FerriteBead", "ferriet 0805", "Inductor_SMD:L_0805_2012Metric", {"1": "ACC_DATA2", "2": "DATA2_F"}, {"MPN": "0805 ferriet, bv. Murata BLM21BD102SN1 (1k@100MHz)"}),
 "R1": ("Device:R", "470", "Resistor_SMD:R_0805_2012Metric", {"1": "DATA2_F", "2": "DATA2_PI"}, {}),
 "C15": ("Device:C", "33p C0G", "Capacitor_SMD:C_0603_1608Metric", {"1": "DATA2_PI", "2": "GND"}, {}),
 "JP4": ("Jumper:SolderJumper_2_Bridged", "Heartbeat lus ACC11-12",
         "Jumper:SolderJumper-2_P1.3mm_Bridged_RoundedPad1.0x1.5mm",
         {"1": "ACC_CNT_TX", "2": "ACC_CNT_RX"}, {}),
 # ---- power -------------------------------------------------------------
 "J3": ("Connector:Barrel_Jack_Switch", "13.8V DC in (5.5/2.1)",
        "Connector_BarrelJack:BarrelJack_CUI_PJ-102AH_Horizontal",
        {"1": "VIN_RAW", "2": "GND", "3": None}, {"MPN": "CUI PJ-102AH"}),
 "F1": ("Device:Fuse", "3A slow", "Fuse:Fuse_1206_3216Metric",
        {"1": "VIN_RAW", "2": "VIN_F"}, {"MPN": "Bourns SF-1206S300-2"}),
 "Q1": ("Transistor_FET:DMP3099L", "DMP3099L", "Package_TO_SOT_SMD:SOT-23",
        {"1": "GATE", "2": "VIN_P", "3": "VIN_F"}, {"MPN": "Diodes DMP3099L-7"}),
 "R4": ("Device:R", "100k", "Resistor_SMD:R_0805_2012Metric", {"1": "GATE", "2": "GND"}, {}),
 "D1": ("Device:D_Zener", "12V", "Diode_SMD:D_SOD-123", {"1": "VIN_P", "2": "GATE"},
        {"MPN": "BZT52C12"}),
 "D2": ("Device:D_TVS", "SMBJ18CA", "Diode_SMD:D_SMB", {"1": "VIN_P", "2": "GND"}, {}),
 "FB1": ("Device:FerriteBead", "600R@100MHz 6A", "Inductor_SMD:L_1206_3216Metric",
         {"1": "VIN_P", "2": "VIN"}, {"MPN": "Murata BLM31KN601SN1L"}),
 "C1": ("Device:C_Polarized", "47u 35V", "Capacitor_SMD:CP_Elec_6.3x7.7",
        {"1": "VIN", "2": "GND"}, {"MPN": "Panasonic EEE-FK1V470P"}),
 "C2": ("Device:C", "10u/50V", "Capacitor_SMD:C_1210_3225Metric", {"1": "VIN", "2": "GND"}, {}),
 "C3": ("Device:C", "10u/50V", "Capacitor_SMD:C_1210_3225Metric", {"1": "VIN", "2": "GND"}, {}),
 "C4": ("Device:C", "220n 50V", "Capacitor_SMD:C_0805_2012Metric", {"1": "VIN", "2": "GND"}, {}),
  "U1": ("Regulator_Switching:LMR33640ADDA", "LMR33640ADDA",
        "Package_SO:Texas_HSOP-8-1EP_3.9x4.9mm_P1.27mm_ThermalVias",
        {"1": "GND", "2": "VIN", "3": "VIN", "4": None, "5": "FB", "6": "VCC",
         "7": "BOOT", "8": "SW", "9": "GND"}, {}),
 "C5": ("Device:C", "100n", "Capacitor_SMD:C_0805_2012Metric", {"1": "BOOT", "2": "SW"}, {}),
 "C6": ("Device:C", "1u", "Capacitor_SMD:C_0805_2012Metric", {"1": "VCC", "2": "GND"}, {}),
 "L1": ("Device:L", "6.8u", "Inductor_SMD:L_Coilcraft_XAL6060-XXX",
        {"1": "SW", "2": "+5V"}, {"MPN": "Coilcraft XAL6060-682MEC"}),
 "C7": ("Device:C", "22u/16V", "Capacitor_SMD:C_1210_3225Metric", {"1": "+5V", "2": "GND"}, {}),
 "C8": ("Device:C", "22u/16V", "Capacitor_SMD:C_1210_3225Metric", {"1": "+5V", "2": "GND"}, {}),
 "C9": ("Device:C", "22u/16V", "Capacitor_SMD:C_1210_3225Metric", {"1": "+5V", "2": "GND"}, {}),
 "C10": ("Device:C", "22u/16V", "Capacitor_SMD:C_1210_3225Metric", {"1": "+5V", "2": "GND"}, {}),
 "R7": ("Device:R", "100k", "Resistor_SMD:R_0805_2012Metric", {"1": "+5V", "2": "FB"}, {}),
 "R8": ("Device:R", "24k3", "Resistor_SMD:R_0805_2012Metric", {"1": "FB", "2": "GND"}, {}),
 "C11": ("Device:C", "DNP (Cff)", "Capacitor_SMD:C_0805_2012Metric", {"1": "+5V", "2": "FB"}, {}),
 "D3": ("Device:D_TVS", "SMAJ5.0CA", "Diode_SMD:D_SMA", {"1": "+5V", "2": "GND"}, {}),
 "R9": ("Device:R", "1k", "Resistor_SMD:R_0805_2012Metric", {"1": "+5V", "2": "LED_A"}, {}),
 "D4": ("Device:LED", "groen", "LED_SMD:LED_0805_2012Metric", {"1": "GND", "2": "LED_A"}, {}),
 "H1": ("Mechanical:MountingHole", "M2.5", "MountingHole:MountingHole_2.7mm_M2.5", {}, {}),
 "H2": ("Mechanical:MountingHole", "M2.5", "MountingHole:MountingHole_2.7mm_M2.5", {}, {}),
 "H3": ("Mechanical:MountingHole", "M2.5", "MountingHole:MountingHole_2.7mm_M2.5", {}, {}),
 "H4": ("Mechanical:MountingHole", "M2.5", "MountingHole:MountingHole_2.7mm_M2.5", {}, {}),
}
DNP = {"C11"}
