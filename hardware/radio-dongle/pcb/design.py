"""Radio dongle v1: the single source of truth for parts, nets and placement.

A plug-on box for ScoreBridge's DB9: a scoreboard-compatible radio module (Digi XBee-PRO XSC for Fair-Play MP-80,
Ezurio RM024 for Daktronics All Sport, ...) in an XBee socket, with its serial output turned into RS-232 on DB9 pin 2.
USB-C powers it and gives a computer the radio's serial port for the one-time set-up.

make_pcb.py (KiCad's own Python, /usr/bin/python3) builds the board from this file and make_sch.py builds the
schematic. Coordinates are millimetres from the board's top-left corner: DB9 along the top edge (y = 0), USB-C and the
LEDs along the bottom edge.
"""

BOARD_W = 44.0
BOARD_H = 66.0
CORNER_R = 3.0
TITLE = "Radio Dongle"
REVISION = "1.0"

# DB9 (female, mates straight onto ScoreBridge's male DB9). ScoreBridge reads RS-232 on pin 2, ground on pin 5.
DB9_PINS = {2: "RS232_OUT", 5: "GND"}

# Mounting / case-screw holes (M3)
HOLES = [(4.5, 40.0), (39.5, 40.0)]

# No antenna on the board itself: the module's U.FL goes to a bulkhead connector on the case.
ANTENNA_KEEPOUT = None

# Radio socket (the courtyard is only the two socket rows: low SMD parts sit under the module, which stands about
# 4.5 mm above the board on its sockets). Pin 1 of the module sits here; the second row is 22 mm to the right.
XBEE_X, XBEE_Y = 11.0, 27.0

# ref: (value, footprint, symbol, (x, y, rotation), {pad: net}, mpn, note)
LIB = "radiodongle"
P = {}


def part(ref, value, fp, sym, pos, pads, mpn="", note=""):
    P[ref] = dict(value=value, fp=fp, sym=sym, pos=pos, pads=pads, mpn=mpn, note=note)


R0805 = "Resistor_SMD:R_0805_2012Metric"
C0805 = "Capacitor_SMD:C_0805_2012Metric"

# --- radio module socket (XBee 20-pin through-hole footprint)
# Pin use is common to the XBee-PRO XSC / 900HP / 802.15.4 and the RM024 pluggable:
#   1 VCC, 2 radio serial out, 3 radio serial in, 10 GND
#   9  XBee DTR/SLEEP_RQ (low = awake) | RM024 "force 9600" (low at power-up)  -> JP1 to GND, open
#   11 RM024 CMD/Data (low = command mode)                                     -> 10k pull-up
#   15 XBee Associate | RM024 In Range (low = in sync)                         -> LINK LED sinks into it
#   16 RTS into the radio (low = the host is ready)                            -> 10k pull-down
part("U1", "Radio socket", f"{LIB}:Digi_XBee_TH", f"{LIB}:XBee_Socket", (XBEE_X, XBEE_Y, 0), {
    1: "+3V3", 2: "RADIO_OUT", 3: "RADIO_IN", 9: "SLEEP_9600", 10: "GND", 11: "CMD", 15: "ASSOC", 16: "RTS_IN"},
    "NPPN101BFCN-RC", "2 x 1x10 2.00 mm female socket (Sullins NPPN101BFCN-RC or any 2 mm 1x10 socket); "
    "the radio module plugs in")
part("C1", "22u", C0805, "Device:C", (7.5, 28.0, 90), {1: "+3V3", 2: "GND"}, note="bulk at the radio's supply pin")
part("C2", "100n", C0805, "Device:C", (7.5, 31.6, 90), {1: "+3V3", 2: "GND"})
part("R1", "10k", R0805, "Device:R", (30.0, 43.0, 90), {1: "+3V3", 2: "CMD"}, note="RM024 CMD/Data high = data")
part("R2", "10k", R0805, "Device:R", (30.0, 36.5, 90), {1: "RTS_IN", 2: "GND"}, note="RTS low = ready")
part("JP1", "9600", "Jumper:SolderJumper-2_P1.3mm_Open_RoundedPad1.0x1.5mm", "Jumper:SolderJumper_2_Open",
     (14.0, 43.0, 90), {1: "SLEEP_9600", 2: "GND"},
     note="open; bridge to force an RM024 to 9600 baud at power-up (recovery)")

# --- USB-C: power in + USB serial for the radio set-up
part("J1", "USB-C", "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12", "Connector:USB_C_Receptacle_USB2.0_16P",
     (22.0, BOARD_H - 3.1, 0), {
    "A1": "GND", "A12": "GND", "B1": "GND", "B12": "GND",
    "A4": "VBUS", "A9": "VBUS", "B4": "VBUS", "B9": "VBUS",
    "A5": "CC1", "B5": "CC2", "A6": "USB_DP", "B6": "USB_DP", "A7": "USB_DM", "B7": "USB_DM",
    "S1": "GND"}, "TYPE-C-31-M-12", "HRO (LCSC C165948)")
part("R3", "5.1k", R0805, "Device:R", (17.6, 55.0, 90), {1: "CC1", 2: "GND"})
part("R4", "5.1k", R0805, "Device:R", (26.4, 55.0, 90), {1: "CC2", 2: "GND"})
part("U6", "USBLC6-2SC6", "Package_TO_SOT_SMD:SOT-23-6", "Power_Protection:USBLC6-2SC6", (22.0, 54.0, 90),
     {1: "USB_DP", 6: "USB_DP", 3: "USB_DM", 4: "USB_DM", 2: "GND", 5: "VBUS"}, "USBLC6-2SC6", "USB ESD")
part("F1", "500mA PTC", "Fuse:Fuse_1206_3216Metric", "Device:Polyfuse", (36.0, 55.0, 90), {1: "VBUS", 2: "+5V"},
     "MF-NSMF050-2", "resettable fuse, 0.5 A hold")

# --- 3.3 V regulator (XBee-PRO 900 peaks about 215-265 mA when it transmits; the RM024 about 136 mA)
part("U5", "AP2112K-3.3", "Package_TO_SOT_SMD:SOT-23-5", "Regulator_Linear:AP2112K-3.3", (8.0, 51.0, 0),
     {1: "+5V", 2: "GND", 3: "+5V", 5: "+3V3"}, "AP2112K-3.3TRG1", "600 mA LDO")
part("C3", "10u", C0805, "Device:C", (4.0, 51.0, 90), {1: "+5V", 2: "GND"})
part("C4", "10u", C0805, "Device:C", (12.0, 51.0, 90), {1: "+3V3", 2: "GND"})

# --- USB serial (CH340C): computer <-> radio, for the set-up (XCTU, Ezurio's utility or ScoreReader)
part("U2", "CH340C", "Package_SO:SOIC-16_3.9x9.9mm_P1.27mm", "Interface_USB:CH340C", (22.0, 39.5, 0), {
    1: "GND", 2: "CH_TXD", 3: "RADIO_OUT", 4: "+3V3", 5: "USB_DP", 6: "USB_DM", 16: "+3V3"},
    "CH340C", "USB-UART, internal clock, runs at 3.3 V")
part("C5", "100n", C0805, "Device:C", (26.6, 47.0, 0), {1: "+3V3", 2: "GND"})
part("R5", "470", R0805, "Device:R", (16.0, 36.5, 90), {1: "CH_TXD", 2: "RADIO_IN"})

# --- RS-232 out (MAX3232E): radio serial out -> T1 -> DB9 pin 2
part("U3", "MAX3232E", "Package_SO:SOIC-16_3.9x9.9mm_P1.27mm", "Interface_UART:MAX3232", (22.0, 24.0, 0), {
    1: "C1P", 2: "VP", 3: "C1N", 4: "C2P", 5: "C2N", 6: "VN", 10: "GND", 11: "RADIO_OUT", 14: "RS232_OUT",
    15: "GND", 16: "+3V3"}, "MAX3232EESE+", "RS-232 driver (alt. SP3232EEN)")
part("C6", "100n", C0805, "Device:C", (15.8, 20.6, 90), {1: "C1P", 2: "C1N"})
part("C7", "100n", C0805, "Device:C", (15.8, 24.4, 90), {1: "C2P", 2: "C2N"})
part("C8", "100n", C0805, "Device:C", (15.8, 28.2, 90), {1: "VP", 2: "GND"})
part("C9", "100n", C0805, "Device:C", (15.8, 32.0, 90), {1: "GND", 2: "VN"})
part("C10", "100n", C0805, "Device:C", (28.2, 20.6, 90), {1: "+3V3", 2: "GND"})

# --- DB9 to ScoreBridge
part("J2", "DB9 female", "Connector_Dsub:DSUB-9_Female_Horizontal_P2.77x2.84mm_EdgePinOffset7.70mm_Housed_MountingHolesOffset9.12mm",
     "Connector:DE9_Receptacle_MountingHoles", (22.0, 10.54, 180),
     dict({p: n for p, n in DB9_PINS.items()}, **{"0": "GND"}),
     "", "DE-9 female, right angle, metal bracket with #4-40 inserts (e.g. CONNFLY DS1037-09FNAKT74-0CC)")

# --- LEDs on the bottom edge: PWR, LINK, DATA
part("U4", "74LVC1G04", "Package_TO_SOT_SMD:SOT-23-5", "74xGxx:74LVC1G04", (36.0, 49.0, 0),
     {2: "RADIO_OUT", 3: "GND", 4: "DATA_Y", 5: "+3V3"}, "SN74LVC1G04DBVR", "DATA LED driver (lights on data bits)")
part("C11", "100n", C0805, "Device:C", (39.8, 49.0, 90), {1: "+3V3", 2: "GND"})
LED_FP = "LED_THT:LED_D3.0mm_Horizontal_O1.27mm_Z2.0mm"
for ref, rref, name, x, k, a_net, colour, rval in (
        ("D1", "R6", "PWR", 3.5, "GND", "+3V3", "red", "1k"),
        ("D2", "R7", "LINK", 9.0, "ASSOC", "+3V3", "green", "1k"),
        ("D3", "R8", "DATA", 31.5, "GND", "DATA_Y", "yellow", "330")):
    part(ref, f"{name} {colour}", LED_FP, "Device:LED", (x, BOARD_H - 4.4, 0), {1: k, 2: f"{name}_A"},
         f"3 mm {colour} LED", f"{name} indicator")
    part(rref, rval, R0805, "Device:R", (x + 1.27, BOARD_H - 9.0, 90), {1: a_net, 2: f"{name}_A"})

# --- mounting holes
for i, (x, y) in enumerate(HOLES, 1):
    part(f"H{i}", "M3", "MountingHole:MountingHole_3.2mm_M3", "Mechanical:MountingHole", (x, y, 0), {})

# exact part numbers for the generic passives, so the assembly BOM has no blanks
PASSIVE_MPN = {
    ("R_0805", "5.1k"): "RC0805FR-075K1L", ("R_0805", "470"): "RC0805FR-07470RL",
    ("R_0805", "10k"): "RC0805FR-0710KL", ("R_0805", "1k"): "RC0805FR-071KL",
    ("R_0805", "330"): "RC0805FR-07330RL",
    ("C_0805", "100n"): "CL21B104KBCNNNC", ("C_0805", "10u"): "CL21A106KAYNNNE",
    ("C_0805", "22u"): "CL21A226MAQNNNE",
}
for _ref, _p in P.items():
    for (_fp, _val), _mpn in PASSIVE_MPN.items():
        if f":{_fp}_" in _p["fp"] and _p["value"] == _val and not _p["mpn"]:
            _p["mpn"] = _mpn

MANUFACTURER = {"RC": "Yageo", "CL21": "Samsung", "USBLC6": "STMicroelectronics", "MF-NSMF": "Bourns",
                "TYPE-C-31": "HRO (Korean Hroparts)", "CH340C": "WCH", "MAX3": "Analog Devices", "AP2112": "Diodes Inc",
                "SN74LVC": "Texas Instruments", "NPPN": "Sullins"}


def manufacturer(mpn):
    return next((m for k, m in MANUFACTURER.items() if mpn.startswith(k)), "")


# parts PCBWay should place: SMD only, no solder jumpers (they're just copper), nothing marked do-not-fit
NOT_PLACED = {"JP1"}

POWER_NETS = {"GND", "+5V", "+3V3", "VBUS"}

LED_COLOURS = {"D1": "red", "D2": "green", "D3": "yellow"}
