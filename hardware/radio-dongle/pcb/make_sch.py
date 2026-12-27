#!/usr/bin/env python3
"""Build radiodongle.kicad_sch from design.py (needs `pip install kiutils==1.4.8` and KiCad 7's symbol libraries).

Every pin gets a net label instead of drawn wires, so the schematic always matches design.py (and therefore the
board). Pins with no net get a no-connect flag. Also writes the project symbol library (the XBee socket symbol).
"""
import copy
import os
import sys
import uuid

from kiutils.items.common import Effects, Fill, Font, Justify, Position, Property, Stroke
from kiutils.items.schitems import (HierarchicalSheetInstance, LocalLabel, NoConnect, SchematicSymbol,
                                    SymbolProjectInstance, SymbolProjectPath, Text)
from kiutils.items.syitems import SyRect
from kiutils.schematic import Schematic
from kiutils.symbol import Symbol, SymbolLib, SymbolPin

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import design as D  # noqa: E402

SYM_ROOT = os.environ.get("KICAD7_SYMBOL_DIR", "/usr/share/kicad/symbols")
PROJECT = "radiodongle"

# where each part goes on the A3 sheet (mm, KiCad schematic coordinates: y down)
PLACE = {
    "J1": (40, 55), "R3": (70, 40), "R4": (80, 40), "U6": (100, 75), "F1": (75, 95),
    "U5": (75, 120), "C3": (60, 125), "C4": (95, 125),
    "U2": (150, 65), "C5": (130, 40), "R5": (180, 45),
    "U1": (260, 75), "C1": (225, 45), "C2": (235, 45), "R1": (300, 45), "R2": (310, 45), "JP1": (225, 105),
    "J2": (40, 190), "U3": (130, 190), "C6": (90, 170), "C7": (170, 170), "C8": (175, 195), "C9": (175, 215),
    "C10": (115, 160),
    "U4": (250, 180), "C11": (250, 160),
    "R6": (300, 175), "R7": (320, 175), "R8": (340, 175),
    "D1": (300, 200), "D2": (320, 200), "D3": (340, 200),
    "H1": (300, 250), "H2": (315, 250),
}
BLOCKS = [
    ("USB-C power, ESD protection, 500 mA fuse, 3.3 V regulator", 20, 22),
    ("USB serial (CH340C): radio set-up from a computer", 125, 22),
    ("Radio module socket (XBee footprint)", 225, 22),
    ("RS-232 out to ScoreBridge (DB9 pin 2)", 20, 150),
    ("Status LEDs (bottom edge)", 240, 145),
]


def new_uuid():
    return str(uuid.uuid4())


_libs = {}


def lib_symbols(lib):
    if lib not in _libs:
        _libs[lib] = SymbolLib.from_file(os.path.join(SYM_ROOT, f"{lib}.kicad_sym"))
    return _libs[lib]


def flatten(lib, name):
    """Library symbol with any `extends` resolved (schematics embed flattened copies)."""
    syms = {s.entryName: s for s in lib_symbols(lib).symbols}
    s = syms[name]
    if s.extends:
        parent = flatten(lib, s.extends)
        out = copy.deepcopy(parent)
        out.entryName = name
        out.extends = None
        out.properties = copy.deepcopy(s.properties)
        for u in out.units:
            u.entryName = name
    else:
        out = copy.deepcopy(s)
    out.libraryNickname = lib
    return out


def xbee_symbol():
    left = [(1, "VCC", "power_in"), (2, "DOUT", "output"), (3, "DIN", "input"), (4, "P4", "passive"),
            (5, "~{RESET}", "input"), (6, "P6", "passive"), (7, "P7", "passive"), (8, "P8", "passive"),
            (9, "SLEEP/FORCE9600", "input"), (10, "GND", "power_in")]
    right = [(20, "P20", "passive"), (19, "P19", "passive"), (18, "P18", "passive"), (17, "P17", "passive"),
             (16, "~{RTS}", "input"), (15, "ASSOC/INRANGE", "output"), (14, "P14", "passive"),
             (13, "P13", "passive"), (12, "~{CTS}", "output"), (11, "CMD", "input")]
    name = "XBee_Socket"
    s = Symbol(entryName=name, libraryNickname=D.LIB, inBom=True, onBoard=True)
    s.pinNamesOffset = 1.016
    eff = Effects(font=Font(height=1.27, width=1.27))
    hid = Effects(font=Font(height=1.27, width=1.27), hide=True)
    s.properties = [
        Property(key="Reference", value="U", id=0, position=Position(0, 16.51, 0), effects=eff),
        Property(key="Value", value=name, id=1, position=Position(0, -16.51, 0), effects=eff),
        Property(key="Footprint", value=f"{D.LIB}:Digi_XBee_TH", id=2, position=Position(0, -19.05, 0), effects=hid),
        Property(key="Datasheet", value="https://www.digi.com/resources/documentation/digidocs/pdfs/90002173.pdf",
                 id=3, position=Position(0, -21.59, 0), effects=hid),
    ]
    g = Symbol(entryName=name, unitId=0, styleId=1)
    g.graphicItems = [SyRect(start=Position(-12.7, 13.97), end=Position(12.7, -13.97),
                             stroke=Stroke(width=0.254), fill=Fill(type="background"))]
    p = Symbol(entryName=name, unitId=1, styleId=1)
    for i, (num, pname, et) in enumerate(left):
        p.pins.append(SymbolPin(electricalType=et, graphicalStyle="line", position=Position(-15.24, 11.43 - i * 2.54, 0),
                                length=2.54, name=pname, number=str(num)))
    for i, (num, pname, et) in enumerate(right):
        p.pins.append(SymbolPin(electricalType=et, graphicalStyle="line", position=Position(15.24, 11.43 - i * 2.54, 180),
                                length=2.54, name=pname, number=str(num)))
    s.units = [g, p]
    return s


def symbol_pins(sym):
    out = []
    for u in [sym] + list(sym.units):
        if u is not sym and (u.unitId not in (0, 1) or u.styleId not in (0, 1)):
            continue
        out.extend(u.pins)
    return out


def label(text, x, y, pin_angle):
    ang = (pin_angle + 180) % 360
    just = "left" if ang in (0, 90) else "right"
    return LocalLabel(text=text, position=Position(round(x, 2), round(y, 2), ang),
                      effects=Effects(font=Font(height=1.27, width=1.27), justify=Justify(horizontally=just)),
                      uuid=new_uuid())


def build(out_path):
    sch = Schematic.create_new()
    sch.version = 20230121
    sch.generator = "radiodongle"
    sch.paper.paperSize = "A3"
    sch.titleBlock = None
    root = sch.uuid = new_uuid()
    sch.sheetInstances = [HierarchicalSheetInstance(instancePath="/", page="1")]

    # project symbol library (XBee socket)
    wt = xbee_symbol()
    plib = SymbolLib(version="20220914", generator="radiodongle")
    plib.symbols = [copy.deepcopy(wt)]
    plib.to_file(os.path.join(HERE, f"{D.LIB}.kicad_sym"))

    embedded = {}

    def get_sym(libid):
        if libid not in embedded:
            lib, name = libid.split(":")
            embedded[libid] = wt if lib == D.LIB else flatten(lib, name)
        return embedded[libid]

    for ref, p in D.P.items():
        sym = get_sym(p["sym"])
        X, Y = PLACE[ref]
        ss = SchematicSymbol(libraryNickname=sym.libraryNickname, entryName=sym.entryName,
                             position=Position(X, Y, 0), unit=1, inBom=not ref.startswith("H"), onBoard=True,
                             uuid=new_uuid())
        props = []
        for prop in sym.properties:
            if prop.key.startswith("ki_"):
                continue
            q = copy.deepcopy(prop)
            q.position = Position(X + prop.position.X, Y - prop.position.Y, prop.position.angle)
            if q.key == "Reference":
                q.value = ref
            elif q.key == "Value":
                q.value = p["value"]
            elif q.key == "Footprint":
                q.value = p["fp"]
            props.append(q)
        nid = max([q.id for q in props if q.id is not None] + [3]) + 1
        if p["mpn"]:
            props.append(Property(key="MPN", value=p["mpn"], id=nid, position=Position(X, Y, 0),
                                  effects=Effects(font=Font(height=1.27, width=1.27), hide=True)))
        ss.properties = props
        pins = symbol_pins(sym)
        ss.pins = {pin.number: new_uuid() for pin in pins}
        ss.instances = [SymbolProjectInstance(name=PROJECT, paths=[
            SymbolProjectPath(sheetInstancePath=f"/{root}", reference=ref, unit=1)])]
        sch.schematicSymbols.append(ss)

        nets = {str(k): v for k, v in p["pads"].items()}
        done = set()
        for pin in pins:
            x, y = X + pin.position.X, Y - pin.position.Y
            key = (round(x, 2), round(y, 2))
            if key in done:
                continue
            done.add(key)
            net = nets.get(pin.number)
            if net:
                sch.labels.append(label(net, x, y, pin.position.angle))
            elif pin.electricalType != "no_connect":
                sch.noConnects.append(NoConnect(position=Position(round(x, 2), round(y, 2)), uuid=new_uuid()))

    # power flags so the supply nets are driven (ERC)
    get_sym("power:PWR_FLAG")  # embed the symbol
    for i, net in enumerate(["VBUS", "+5V", "GND"]):
        X, Y = 20 + i * 15, 118
        ss = SchematicSymbol(libraryNickname="power", entryName="PWR_FLAG", position=Position(X, Y, 0), unit=1,
                             inBom=False, onBoard=True, uuid=new_uuid())
        ss.properties = [Property(key="Reference", value=f"#FLG0{i + 1}", id=0, position=Position(X, Y - 3, 0),
                                  effects=Effects(font=Font(height=1.27, width=1.27), hide=True)),
                         Property(key="Value", value="PWR_FLAG", id=1, position=Position(X, Y - 3.8, 0),
                                  effects=Effects(font=Font(height=1.27, width=1.27)))]
        ss.pins = {"1": new_uuid()}
        ss.instances = [SymbolProjectInstance(name=PROJECT, paths=[
            SymbolProjectPath(sheetInstancePath=f"/{root}", reference=f"#FLG0{i + 1}", unit=1)])]
        sch.schematicSymbols.append(ss)
        sch.labels.append(label(net, X, Y, 90))

    sch.libSymbols = list(embedded.values())
    for title, x, y in BLOCKS:
        sch.texts.append(Text(text=title, position=Position(x, y, 0),
                              effects=Effects(font=Font(height=2.0, width=2.0, bold=True), justify=Justify(horizontally="left")),
                              uuid=new_uuid()))
    notes = [
        f"{D.TITLE} v{D.REVISION}: plug-on box for ScoreBridge's DB9. A scoreboard-compatible radio module listens to a wireless console;",
        "its serial output goes to DB9 pin 2 as RS-232 (MAX3232E T1) and to the CH340C, so a computer can set the radio up over USB-C.",
        "Modules: Digi XBee-PRO XSC (Fair-Play MP-80), Ezurio RM024 pluggable (Daktronics All Sport), other XBee-footprint radios.",
        "JP1 (open): bridge to hold socket pin 9 low (RM024: force 9600 baud at power-up). LINK LED sinks into pin 15 (Associate / In Range).",
        "Generated by make_sch.py from design.py: change design.py and rebuild rather than editing this sheet by hand.",
    ]
    for i, t in enumerate(notes):
        sch.texts.append(Text(text=t, position=Position(20, 268 + i * 4.5, 0),
                              effects=Effects(font=Font(height=1.8, width=1.8), justify=Justify(horizontally="left")),
                              uuid=new_uuid()))
    sch.to_file(out_path)

    with open(os.path.join(HERE, "sym-lib-table"), "w") as f:
        f.write('(sym_lib_table\n  (version 7)\n  (lib (name "radiodongle")(type "KiCad")(uri "${KIPRJMOD}/radiodongle.kicad_sym")(options "")(descr "Radio dongle parts"))\n)\n')


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "radiodongle.kicad_sch"))
    print("schematic written")
