# Radio dongle (v1.0 board drawn, not built or tested)

A small plug-on box that lets ScoreBridge read a **wireless** scoreboard console. It holds a radio module of the same
kind the scoreboard's own receiver uses, listens to the console like one more scoreboard, and feeds what it hears into
ScoreBridge's DB9 as RS-232. ScoreBridge and its firmware stay as they are.

```
wireless console ~~radio~~► radio dongle ──DB9 (RS-232, pin 2)──► ScoreBridge ──Ethernet / Wi-Fi / USB──► ScoreReader
                             └──USB-C: power, and radio set-up from a computer
```

This is how Sportzcast's wireless ScoreBot works too: no radio decoding, no SDR. The radio module gives out the same
bytes the console sends on its wired output, so ScoreReader's existing decoders read them.

## Which scoreboards

The radio per brand comes from ScoreConnect's catalog (`scoreboards/catalog.json`, set-up commands in
`scoreboards/hardware.py` → `radio_setup`). The board takes any module with the standard XBee 20-pin footprint, so one
board covers every row; only the module changes.

| Scoreboard | Radio module (XBee footprint) | Band | Baud | Set-up |
|---|---|---|---|---|
| Daktronics All Sport (wireless), Electro-Mech V2, All American 8000/9000, Eversan | Ezurio (Laird) **RM024** pluggable, 125 mW, U.FL | 2.4 GHz FHSS | 57600 | system ID + channel = the console's **broadcast group** and **channel** |
| Fair-Play MP-80 Wireless, Major Display | Digi **XBee-PRO 900 XSC** | 900 MHz | 57600 | hopping channel / destination (`ATHP`, `ATDT`) |
| OES | Digi **XBee-PRO 900HP** (firmware 8074 or later) | 900 MHz | 57600 | `ATID`, `ATHP`, `ATCM` |
| Harris Time | Digi **XBee 802.15.4** (S1-type) | 2.4 GHz | 115200 | `ATID` (PAN), `ATCH` (channel) |

Not covered: **Nevco** wireless (ScoreConnect has no wireless set-up for it) and possibly Daktronics **Gen 6** radios
(Daktronics says Gen 6 only talks to Gen 6, and ScoreConnect has a single Daktronics radio set-up). Check the
scoreboard's radio generation before buying a module.

## Radio for a Fair-Play MP-80

The MP-80's radio is a Digi **XBee-PRO XSC** (900 MHz, compatible with the older 9XStream). The current version is
the **S3B** hardware, part numbers `XBP9B-XC…`. Digi marks it "not recommended for new designs" but still sells it
(about $54–57; Digi-Key lists it, LCSC was out of stock in Dec 2026).

| Part | Antenna | Over-the-air rate |
|---|---|---|
| **XBP9B-XCUT-001** (pick this one) | U.FL, to a pigtail on the case | 9600 bps |
| XBP9B-XCST-001 | RP-SMA on the module | 9600 bps |
| XBP9B-XCST-002 / XBP9B-XCWT-002 | RP-SMA / wire | 19200 bps |

The over-the-air rate has to match the MP-80's own radio, and so does its vendor ID (`ATID`, left at the factory
value). The MP-80 uses the **9600** version. Digi's XSC S3B release notes give the firmware versions as 30xx = 9600 and
31xx = 19200 (32xx / 33xx are the 920 MHz versions). ScoreConnect's Fair-Play set-up reads the radio's `ATVR` and only
accepts 2013–3014, which takes in the 9600 firmware (3009–3014) and turns away every 19200 one. The firmware can be
reloaded with Digi's XCTU, so a 19200 module can be flashed to 3014 if needed. The XBee-PRO 900HP is a different radio
and won't hear the MP-80.

Also needed: a U.FL to RP-SMA bulkhead pigtail (about 10 cm) and a 902–928 MHz RP-SMA antenna.

**Daktronics on the same board:** swap in an Ezurio **RM024** pluggable module (125 mW, U.FL; `RM024-P125-C-…`, check
the last digits for the FCC version with Ezurio) and a 2.4 GHz antenna. Nothing on the board changes.

## Board

`pcb/` holds the KiCad 7 project. Like ScoreBridge's, it is generated: `design.py` is the parts, nets and placement,
`./build.sh` places the parts, autoroutes, adds the ground pours, runs DRC and writes `pcb/fab/` (Gerbers zip,
assembly BOM, pick-and-place). `make_sch.py` writes the schematic (`radiodongle.pdf`) and `check_netlist.py` checks it
against the board.

![board, top](images/top.png)

- **Size:** 44 × 66 mm, two layers, DB9 on the top edge, USB-C and three LEDs on the bottom edge, two M3 holes.
- **Radio socket:** XBee footprint, two 1×10 2.00 mm female sockets 22 mm apart. Pin 1 3.3 V, 2 radio out, 3 radio
  in, 10 GND. The module stands on the sockets, so the small SMD parts sit under it. Its antenna end points at the DB9.
- **Power:** USB-C (5.1 k CC resistors, USBLC6 ESD, 500 mA PTC) and an AP2112K-3.3 regulator (600 mA). An XBee-PRO
  draws up to about 265 mA when it transmits; it only listens here (about 26 mA).
- **RS-232 out:** MAX3232E, radio out → T1 → **DB9 pin 2**, ground on pin 5, every other pin unconnected. The DB9 is
  **female** and plugs straight onto ScoreBridge's male DB9 (it also works with a PC serial port).
- **USB serial:** CH340C wired to the radio both ways, for the set-up (XCTU / Ezurio's utility / ScoreReader). A
  computer can also read the radio directly over this port.
- **LEDs:** PWR, LINK (socket pin 15: XBee Associate / RM024 In Range, lit when it's low) and DATA (blinks with the data
  through a 74LVC1G04).
- **Pins for both radio families:** pin 11 pulled up (RM024 CMD/Data = data), pin 16 pulled down (RTS = ready), pin 9
  to GND through solder jumper **JP1**, open (bridge it to force an RM024 back to 9600 baud).
- Power comes from its own USB-C: ScoreBridge's DB9 has no power pin. A two-port USB charger feeds both.

Checked: DRC has no errors (silkscreen warnings only, from the LED lenses that hang over the edge), every net is
routed, and the schematic matches the board. The module outline is drawn from Digi's drawings, not measured.

## Ordering it (PCBWay, like ScoreBridge)

1. Upload `pcb/fab/radiodongle-gerbers.zip`: 2 layers, 1.6 mm, HASL lead-free.
2. Add PCB Assembly, top side only: `radiodongle-bom.csv` and `radiodongle-cpl.csv` (21 SMD parts; JP1 stays empty).
3. Solder the through-hole parts yourself: the two 2 mm sockets, the DB9 (right-angle female with #4-40 screwlocks,
   e.g. CONNFLY DS1037-09FNAKT74-0CC, same footprint family as ScoreBridge's male one) and the three 3 mm LEDs.
4. Buy the radio, pigtail and antenna (above). `radiodongle-bom-full.csv` lists every board part.

## Using it

1. **Set up the radio once**, over the dongle's USB-C, with the console's channel (Fair-Play: the console's radio
   channel, which ScoreConnect turns into `ATHP` + `ATDT`; Daktronics: the All Sport's broadcast group and channel)
   and serial speed 57600 (`ATBD6` on an XBee). The module saves it. ScoreReader will do this (see below); until then,
   Ezurio's configuration utility or Digi's XCTU do the same.
2. Plug the dongle onto ScoreBridge's DB9.
3. On ScoreBridge's page: **Input: RS-232**, **57600** (115200 for Harris Time), not inverted.
4. In ScoreReader: pick the scoreboard as usual (Daktronics wireless uses the same Daktronics decoder as wired).

## What ScoreReader still needs (not built)

- A **radio set-up** command and a wizard step: send `hardware.radio_setup()` (already written, from ScoreConnect) to
  the dongle's USB port with the group and channel the user types.
- The wizard choice "Wireless console (radio dongle)" that sets ScoreBridge to RS-232 at the radio's baud
  (`POST /api/serial`).

## Rules and open questions

- **FCC:** the modules are FCC-certified, the scoreboard data isn't encrypted, and the dongle never sends data, only
  receives. A dongle that is sold needs "Contains FCC ID: …" on its label, plus the usual Part 15 unintentional-radiator
  check for the whole box.
- **MP-80 framing:** the MP-80's radio packets have no start or end bytes; ScoreConnect splits them by the gaps
  between radio reads. ScoreBridge passes the bytes on without the gaps, so ScoreReader's MP-80 decoder finds packets
  by their checksum instead. That has only been tested with made-up data.
- The case isn't drawn yet.
- **Not tested** with a real console. First check: put the module on a USB XBee adapter at the scoreboard, set the
  group and channel, and watch the bytes with `python scorereader.py --port COMx --baud 57600 --sniff 20`.
