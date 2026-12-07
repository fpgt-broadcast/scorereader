# Radio dongle (spec, not designed yet)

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

## Board

| Block | Parts | Notes |
|---|---|---|
| Radio socket | 2 × 10-pin 2.0 mm female headers (XBee footprint) | pin 1 3V3, 2 radio out, 3 radio in, 10 GND |
| Power | USB-C (same HRO part as ScoreBridge), 5.1 k CC resistors, 500 mA PTC, AP2112K-3.3 LDO (600 mA), 22 µF + 100 nF at the socket | XBee-PRO 900 peaks around 265 mA on transmit; the RM024 about 136 mA |
| USB serial | CH340C (same as ScoreBridge), USBLC6-2SC6 ESD | computer → radio in (set-up), radio out → computer (lets a computer read the radio directly too) |
| RS-232 out | MAX3232E (same as ScoreBridge): radio out → T1IN, T1OUT → DB9 pin 2 | real RS-232 levels, so it also works with any PC serial port |
| DB9 | **female**, right-angle, with screwlocks | plugs straight onto ScoreBridge's male DB9: pin 2 = data, pin 5 = ground, every other pin unconnected |
| LEDs | PWR (3V3), LINK (from socket pin 15: RM024 "In Range" / XBee "Associate", sinks the LED), DATA (radio out through a 74LVC1G04 inverter) | |
| Jumpers | pin 9 to GND (RM024: force 9600 baud at boot, recovery if its baud is unknown), pin 16 (RTS) to GND through 10 k | solder jumpers, open by default except RTS |
| Antenna | module with U.FL + a U.FL → RP-SMA bulkhead pigtail and a band-matched dipole on the case | 2.4 GHz or 900 MHz antenna to match the module |

Size: about 45 × 35 mm, one side, everything SMD except the DB9 and the module headers. Case: a small OpenSCAD box like
ScoreBridge's, DB9 on one end, USB-C on the other, antenna on top. The DB9 shell carries the box's weight, so the case
should rest on the table too.

Power comes from its own USB-C: ScoreBridge's DB9 has no power pin. A two-port USB charger feeds both.

## Using it

1. **Set up the radio once**, over the dongle's USB-C, with the console's broadcast group and channel (Daktronics:
   Menu → radio settings on the All Sport). The module saves it. ScoreReader will do this (see below); until then,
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
- The RM024 order code (pluggable, 125 mW, U.FL; FCC version) must be checked with Ezurio's ordering guide before
  buying.
- **Not tested** with a real console. First check: put the module on a USB XBee adapter at the scoreboard, set the
  group and channel, and watch for `55 AA` frames with `python scorereader.py --port COMx --baud 57600 --sniff 20`.
