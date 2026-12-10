# Wiring the ARTME print head to the Core One

Written for someone with no electronics background. Read the whole page before touching
anything.

**Status: nothing here has been tested on real hardware.** Pin numbers come from the
manufacturers' published schematics, not from a board on a bench. Every place where a
fact could not be confirmed says so, with a measurement to make first. If you know
someone who has wired a 3D printer before, ask them to look over your work before the
first power-up.

## What gets connected to what

There are three separate groups of wires. They do not mix.

| Group | From | To | Wires | Voltage |
| --- | --- | --- | --- | --- |
| A. ARTME's own parts | ARTME board (stays off the carriage) | heater, thermistor and screw motor on the carriage | 8 | 24 V |
| B. Data link | Core One, MMU port | ARTME board | 3 | signal only |
| C. Bed probe | Core One mainboard, toolhead connector | SuperPINDA on the carriage | 3 | 5 V |

The Core One never powers the ARTME and the ARTME never powers the Core One. Each keeps
its own power supply. The only things that cross between them are two data wires and
one ground wire.

## Tools and parts

- A multimeter with a continuity (beep) mode. You need it for several steps below.
- Silicone-insulated stranded wire: 1 mm² for the heater, 0.5 mm² (20 AWG) for the motor,
  0.25 mm² (24 AWG) for the thermistor, data link and probe.
- Ferrules and a ferrule crimper for anything that goes into a screw terminal.
- Pre-crimped "Dupont" jumper leads for the pin headers on the ARTME board.
- Cable sleeve or a drag chain, and cable ties for strain relief at both ends.
- A spare cable with the Prusa MMU plug on it (see group B).

## Rules that prevent damage

1. Unplug both power supplies before connecting or disconnecting anything.
2. Never unplug a stepper motor while its board is powered. It destroys the driver.
3. Never connect a pin marked 5V, 12V or 24V on one machine to the other machine.
4. Before the first power-up, check every new cable with the multimeter's beep mode:
   each wire beeps end to end, and no wire beeps to its neighbour.
5. Take a photo of the ARTME board before you unplug anything, and label each cable.

## Group A: heater, thermistor and screw motor (ARTME side)

These parts stay connected to the ARTME board exactly as they are now. The only change
is longer cables, so the board can sit on the printer's frame while the parts ride on
the carriage. The ARTME runs on 24 V from its external power adapter; there is no mains
voltage anywhere past that adapter.

- **Heater (2 wires).** ARTME's documentation describes two 24 V heating cartridges in
  an aluminium block, with a thermal fuse in series, wired to the board's screw
  terminals; polarity does not matter. Extend with 1 mm² silicone wire. Keep the
  thermal fuse at the barrel, where it is now. It is the last line of defence against
  overheating; do not bypass it.
- **Thermistor (2 wires).** Extend with thin wire. Polarity does not matter. Route it
  away from the motor wires if you can; motor wires create electrical noise that makes
  the temperature reading jump.
- **Screw motor (4 wires).** The ARTME MK3 drives its motor through a separate external
  stepper driver box. Extend the four wires between that driver and the motor one for
  one, keeping each wire on the same terminal. If you swap to a smaller motor, the
  driver's current setting has to be lowered to that motor's rated current before the
  first power-up.

A bad joint in the heater wire gets hot. Use proper crimped butt connectors or solder
with heat-shrink, never twisted wires and tape.

## Group B: the data link (3 wires)

This is how the printer tells the ARTME what temperature and screw speed to use.

| Core One: MMU port on the xBuddy extension board | ARTME: MKS Gen L board |
| --- | --- |
| pin 1 (printer sends) | `D19`, on the connector labelled `Z+` |
| pin 3 (printer receives) | `TX`, on the header labelled `AUX-1` |
| pin 7, 9 or 11 (ground) | `GND`, on the connector labelled `Z+` |

**On the ARTME board.** Makerbase's pinout drawing for the MKS Gen L V1.0 shows the `Z+`
connector as three pins: `5V`, `GND`, `D19`. Leave `5V` empty. The `AUX-1` header has a
pin labelled `TX`. Use the labels printed on your board to find them; ARTME kits ship
with either a V1.0 or a V2.1 board, so check the label on yours.

**On the printer.** The MMU port is a small 12-pin socket with two rows of six. In
Prusa's schematic, pin 5 is 5 V and pins 10 and 12 are 24 V. Touching 24 V to a data pin
will destroy things, so identify the pins by measurement instead of by counting:

1. Printer unplugged. Get a cable that fits the port. An MMU3 cable for the Core One has
   the right plug; cut it in the middle so you have bare wire ends.
2. Plug it in. With the multimeter on beep mode, find the wires that beep to each other.
   Three of them beep together: those are ground (pins 7, 9, 11) and they sit at one end
   of one row. Two others beep together: those are 24 V (pins 10, 12). **Tape those two
   off individually and never use them.**
3. In the same row as the three ground wires, the wire at the far end from them is
   pin 1, and the one beside it is pin 3. The wire between pin 3 and the grounds is
   pin 5 (5 V). **Tape pin 5 off too.**
4. Tape off every other unused wire so no bare end can touch anything.

This assumes the usual numbering for a two-row plug, with the odd-numbered pins in one
row and the even-numbered pins in the other. I could not confirm that for this connector.
If your measurements do not match this pattern, stop. Do not guess.

## Group C: the SuperPINDA bed probe (3 wires)

**This group is not ready to wire yet.** Two facts are missing, and I do not want you to
connect it on a guess:

1. **What the probe's signal wire does electrically.** The SuperPINDA has three wires:
   5 V, ground and signal. Prusa does not publish which colour is which or what voltage
   the signal reaches. One forum page I could not open is quoted as saying brown = 5 V,
   blue = ground, black = signal, which is also the usual convention for this kind of
   sensor, but treat it as unconfirmed.
2. **Where it physically plugs in.** In Prusa's published mainboard schematic, the input
   the firmware reads leaves the board only on pin 11 of the 22-pin toolhead connector.
   On the Nextruder's small circuit board (the "LoveBoard") that same line is the socket
   for the heatsink thermistor. The simplest route is probably to keep the toolhead
   cable and LoveBoard as an adapter and plug the probe's signal and ground into that
   thermistor socket, but I have not confirmed the socket's pin order or a 5 V pin near
   it.

What you can safely do now is the bench test, which gives the missing fact number 1:

1. Power only the probe from a 5 V source such as a USB charger: 5 V to the wire you
   believe is 5 V, ground to ground. Leave the signal wire connected to nothing.
2. Measure the voltage between signal and ground with no metal near the tip. Write it
   down. If the probe's red light is on, it is powered correctly.
3. Hold a steel object under the tip so the light changes. Measure again.
4. Send me both numbers, and a clear photo of the LoveBoard with its cables.

With those I can tell you exactly where each probe wire goes, or whether a small
adapter part is needed.

## First power-up

1. Screw empty, hopper empty, a hand on the ARTME power switch.
2. Power the ARTME alone. Its display should work as before. Heat it from its own
   controls and check the temperature rises smoothly and the screw turns.
3. Power the ARTME down. Connect the data link. Power both.
4. On the printer, send `M951`. It reports whether the link is online.
5. Set a nozzle temperature of 180 °C on the printer. The ARTME barrel should follow.
   Set it to 0 and the barrel should cool.
6. Unplug the data link while hot, as a safety test: the screw must stop within about
   2 seconds, the heater must switch off within about 10 seconds, and the printer must
   show an error.

If any step does not behave as described, switch off and tell me what you saw.
