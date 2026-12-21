# Bridge hardware: adapter board (perfboard and PCB)

The adapter sits between the spa controller (connector J7) and the control panel. It passes the bus through and lets a Raspberry Pi Pico 2 W read every frame. Through an OR gate in the KEYS line, the Pico can also press panel keys. The firmware is described in [../firmware/README.md](../firmware/README.md) and the bus in [protocol.md](protocol.md).

There are two builds of the same circuit:

| Build | State |
|---|---|
| **Perfboard**, 70 × 90 mm, 31 × 26 holes, hand-wired | built, installed in the reference spa since 2026-12-19, runs continuously (measured) |
| **PCB Rev 1**, 84 × 76 mm, 2 layers, through-hole only | designed, KiCad DRC clean (0 violations, 0 unconnected), Gerber files ready; **not manufactured or tested yet** |

Confidence levels as in [protocol.md](protocol.md): **measured** / **plausible** / **open**.

> [!WARNING]
> The spa controller carries mains voltage, and J7 carries 12 V. Plug and unplug anything on J7 only with the spa switched off at the breaker. This is a hobby design without any certification. You use it at your own risk, and modifying your spa may void its warranty.

![PCB Rev 1, top view](images/pcb_top.png)

## 1. Circuit

```mermaid
flowchart LR
    Ctrl["Spa controller<br/>J7 (2×5)"] -- "ribbon" --> J1["J1 SPA CTRL"]
    subgraph Adapter["Adapter board"]
        J1 -- "CLK, STB, DATA, GND, 5 V, 12 V: 1:1" --> J2["J2 SPA PANEL"]
        J2 -- "KEYS from panel" --> OR["U2 74HCT32<br/>OR gate, 5 V"]
        OR -- "R6 → JP1 G-C" --> J1
        J2 -. "JP1 C-P: KEYS direct" .-> J1
        BUF["U1 CD4050B<br/>buffer, 3.3 V"]
        PICO["U3 Pico 2 W"]
        PSU["F1 → PS1 R-78E5.0<br/>12 V → 5 V"]
        LAN["U4 W5500 module<br/>optional, own 3.3 V from PS2"]
        J3["J3 ANALYZER"]
    end
    J2 -- "original panel cable" --> Panel["Control panel"]
    J1 -. "CLK, STB, DATA, KEYS panel, KEYS ctrl<br/>via R1–R5 (100 Ω)" .-> BUF --> PICO
    PICO -- "GP7 INJECT → R8 1 kΩ" --> OR
    PSU -- "JP2 → D1 → VSYS" --> PICO
    PICO -- "SPI0" --> LAN
    J1 -. "same signals, 5 V level" .-> J3
```

- **Listening:** CLK, STB, DATA and both sides of KEYS (panel side and controller side) go through 100 Ω series resistors into the CD4050B buffer. The buffer runs at 3.3 V and accepts 5 V inputs. A PIO on the Pico clocks in the 96 bits of every frame.
- **Pressing keys:** on the board the KEYS line is split. Panel KEYS and the Pico output INJECT (GP7) feed an OR gate. Its output goes through R6 and jumper JP1 (G-C) to the controller. A press means INJECT is high during key bit n for 25 frames, timed like the panel (timing in [protocol.md](protocol.md) 4.3). The real panel keys keep working.
- **Readback:** the Pico also reads KEYS behind the gate (GP4). This checks that its key bit arrived and nothing else changed, and it detects the JP1 position.
- **Supply:** 12 V from J7 goes through polyfuse F1 into PS1 (R-78E5.0-0.5). The 5 V feed U2, and through JP2 and Schottky diode D1 they reach the Pico's VSYS. The optional LAN module gets its own 3.3 V from PS2 (R-78E3.3-0.5).
- **Analyzer port J3:** a 2×5 box header with the same pin order as J7, but only signals and GND (4 KEYS panel, 5 KEYS controller, 6 DATA, 7 STB, 8 CLK, 10 GND; pins 1–3 and 9 unconnected). A logic analyzer can be plugged in 1:1 with a ribbon cable, because J3 carries no 12 V.

### 1.1 Pico pins

| Pico pin | GPIO | Signal |
|---|---|---|
| 4 | GP2 | DATA (U1) |
| 5 | GP3 | KEYS panel side (U1) |
| 6 | GP4 | KEYS controller side, behind the gate (U1) |
| 7 | GP5 | CLK (U1) |
| 9 | GP6 | STB (U1) |
| 10 | GP7 | INJECT → R8 1 kΩ → U2 input, R7 10 kΩ pull-down |
| 21, 22, 24, 25, 26, 27 | GP16–GP21 | W5500 MISO, CS, SCK, MOSI, RST, INT (optional U4) |
| 36 | 3V3(OUT) | VDD of U1 |
| 39 | VSYS | 5 V from PS1 through JP2 and D1 |
| GND pins | GND | ground |

GP2–GP4 are consecutive so the PIO reads DATA, KEYS panel and KEYS controller with one instruction. Unused inputs of U1 and U2 are tied to GND.

### 1.2 Jumpers

| Jumper | Position | Effect |
|---|---|---|
| JP1 | **C-P** | panel KEYS go directly to the controller; the bridge only reads (*read-only*). Use this for the first start. |
| JP1 | **G-C** | KEYS pass through the OR gate; the bridge can press keys (*read/write*). |
| JP2 | **on** | the Pico is powered from the spa (12 V → PS1 → D1). |
| JP2 | **off** | the Pico runs only from its USB port (e.g. a USB power supply or a computer). U2 and the panel keys stay powered by PS1, so the panel keeps working. The LAN module still depends on PS2 and the spa's 12 V. |

The firmware detects the JP1 position by itself every 5 s and shows *Read/write* or *Read-only* (since firmware 0.6.0). The JP1 jumper is the only switch for pressing keys; the firmware has no extra switch for it.

### 1.3 Fail-safe

- **Pico off, in reset or crashed:** R7 pulls INJECT low, so the gate passes only the panel KEYS and the panel works normally.
- **Pico on USB while the spa is off:** R8 limits the current from GP7 into U2's input clamp diode to below 1 mA. The bus taps go only to high-impedance CD4050B inputs, so nothing is fed back into the panel.
- **Firmware stuck:** INJECT is only driven inside the key window of a frame, a press lasts 25 frames, and the firmware allows at most 60 presses per 10 minutes. A hardware watchdog restarts the Pico.
- **Adapter faulty:** set JP1 to C-P, or plug the original panel cable straight back into J7.
- The controller's own protection (overheat, flow) is untouched, because the bridge only presses keys like a person would.

## 2. Bill of materials

Through-hole parts only. **Purchase links are only given for the German distributor reichelt**; any equivalent part from another shop works. Links, prices (incl. 19 % VAT, without shipping) and availability checked on 2026-12-21.

| Ref | Qty | Part | reichelt | Price |
|---|---|---|---|---|
| U3 | 1 | Raspberry Pi Pico 2 WH (Pico 2 W with headers) | [RASP PI PICO 2WH](https://www.reichelt.de/de/de/shop/produkt/-398576) | 8.80 € |
| U1 | 1 | CD4050B hex buffer, DIP-16 | [MOS 4050](https://www.reichelt.de/de/de/shop/produkt/-12609) | 0.67 € |
| U1 | 1 | IC socket 16 pins, turned | [GS 16P](https://www.reichelt.de/de/de/shop/produkt/-8209) | 0.25 € |
| U2 | 1 | 74HCT32 quad OR, DIP-14 | [74HCT 32](https://www.reichelt.de/de/de/shop/produkt/-3369) | 0.92 € |
| U2 | 1 | IC socket 14 pins, turned | [GS 14P](https://www.reichelt.de/de/de/shop/produkt/-8207) | 0.25 € |
| PS1 | 1 | DC/DC converter R-78E5.0-0.5 (12 V → 5 V), SIP-3 | [R-78E50-05](https://www.reichelt.de/de/de/shop/produkt/-159161) | 3.35 € |
| F1 | 1 | polyfuse, radial, 0.2 A hold, ≥ 30 V (Littelfuse RXEF020) | [LITT RXEF020](https://www.reichelt.de/de/de/shop/produkt/-242419) | 0.30 € |
| D1 | 1 | Schottky diode 1N5817, DO-41 | [1N 5817](https://www.reichelt.de/de/de/shop/produkt/-41848) | 0.05 € |
| R1–R6 | 6 | resistor 100 Ω, 0207, 1 % | [METALL 100](https://www.reichelt.de/de/de/shop/produkt/-11457) | 6 × 0.09 € |
| R7 | 1 | resistor 10 kΩ, 0207, 1 % | [METALL 10,0K](https://www.reichelt.de/de/de/shop/produkt/-11449) | 0.07 € |
| R8 | 1 | resistor 1 kΩ, 0207, 1 % | [METALL 1,00K](https://www.reichelt.de/de/de/shop/produkt/-11403) | 0.08 € |
| C1–C2 | 2 | ceramic capacitor 100 nF, 2.5 mm pitch | [Z5U-2,5 100N](https://www.reichelt.de/de/de/shop/produkt/-22977) | 2 × 0.05 € |
| C3–C4 | 2 | electrolytic capacitor 10 µF / 35 V, radial, 2.0 mm pitch | [RAD 10/35](https://www.reichelt.de/de/de/shop/produkt/-23716) | 2 × 0.06 € |
| J1–J2 | 2 | box header 2×5, 2.54 mm, straight | [WSL 10G](https://www.reichelt.de/de/de/shop/produkt/-22816) | 2 × 0.14 € |
| JP1–JP2 | 1 | pin header 1×40 (break off 1×3 and 1×2) | [ECON SL40G1](https://www.reichelt.de/de/de/shop/produkt/-404316) | 0.75 € |
| JP1–JP2 | 2 | jumper, 2.54 mm | [JUMPER 2,54 SW](https://www.reichelt.de/de/de/shop/produkt/-9017) | 2 × 0.02 € |

Sum: 16.57 € (without board). Cables spa ↔ J1 and J2 ↔ panel:

| Qty | Part | reichelt | Price |
|---|---|---|---|
| 4 | IDC socket 2×5 with strain relief (2 cables, 2 sockets each) | [PFL 10](https://www.reichelt.de/de/de/shop/produkt/-14571) | 4 × 0.10 € |
| 1 | ribbon cable AWG 28, 10 wires, 3 m | [AWG 28-10G 3M](https://www.reichelt.de/de/de/shop/produkt/-47637) | 3.59 € |

**Options**

| Option | Ref | Qty | Part | reichelt | Price |
|---|---|---|---|---|---|
| Pico socketed | U3 | 2 | female header 1×20, 2.54 mm, straight | [BL 1X20G 2,54](https://www.reichelt.de/de/de/shop/produkt/-6072) | 2 × 0.99 € |
| LAN | U4 | 1 | W5500 SPI Ethernet module (Joy-IT SBC-USR-ES1 / USR-ES1) | [DEBO SPI RJ45](https://www.reichelt.de/de/de/shop/produkt/-305766) | 12.30 € |
| LAN | PS2 | 1 | DC/DC converter R-78E3.3-0.5 (12 V → 3.3 V) | [R-78E33-05](https://www.reichelt.de/de/de/shop/produkt/-177267) | 3.55 € |
| LAN | C5 | 1 | electrolytic capacitor 10 µF / 35 V | [RAD 10/35](https://www.reichelt.de/de/de/shop/produkt/-23716) | 0.06 € |
| LAN socketed | U4 | 1 | female header 1×20, cut into 2 × 1×6 | [BL 1X20G 2,54](https://www.reichelt.de/de/de/shop/produkt/-6072) | 0.99 € |
| Analyzer port | J3 | 1 | box header 2×5, 2.54 mm, straight | [WSL 10G](https://www.reichelt.de/de/de/shop/produkt/-22816) | 0.14 € |
| Enclosure | – | 1 | Hammond 1554F, ABS, IP65, 120 × 90 × 60.5 mm, grey | [1554FGY](https://www.reichelt.de/de/de/shop/produkt/-293389) | 14.00 € |

Availability at reichelt on 2026-12-21: everything in stock except WSL 10G (from 2027-02-08), DEBO SPI RJ45 (from 2026-12-22) and BL 1X20G 2,54 (from 2026-12-21); RAD 10/35 limited stock.

Without LAN, leave U4, PS2 and C5 out; the firmware then uses Wi-Fi. The module needs up to about 200 mA at 3.3 V (reichelt specification), more than the Pico's 3.3 V output should deliver, hence the separate regulator PS2. The W5500 module pinout is taken from its datasheet; **LAN mode has not been tested on the device yet** (open; planned together with firmware support for the Pico 2 without Wi-Fi).

**Board and enclosure:** the PCB from section 4 (made from the Gerber files, e.g. at JLCPCB), or a double-sided perfboard 70 × 90 mm (31 × 26 holes) for section 3. Enclosures that fit the PCB: Hammond **1554F** (above) or Gainta **G212** (115 × 90 × 55 mm). Both have M3 brass inserts on a 77 × 68 mm pattern. You also need two or three cable glands (M16) for the ribbon cables and, with LAN, the patch cable.

## 3. Perfboard build

![Perfboard build, KiCad model](images/perfboard_angled.png)

The reference spa runs with this build. It uses the same parts and nets as the PCB.

- Double-sided perfboard 70 × 90 mm, 31 × 26 holes. All positions use the board's own labels: rows A–Z (A at the bottom) and columns 1–31, e.g. `K12`.
- The parts sit on the labeled side. Insulated wires on the back are routed at right angles (78 wires; several GND pins of one part, e.g. the Pico, count as connected internally and are wired only once).
- Box headers J1/J2/J3: pin 1 is top right, pin 2 below it, pin 3 to the left of pin 1. Align the notch like on the original J7 connector.

Files in `hardware/` (see also [../hardware/README.md](../hardware/README.md)):

| File | Content |
|---|---|
| `j7_pinout.json` | J7 pin → signal (measured 2026-12-12) |
| `perfboard.py` | generator for all files below; part list (`PARTS`) and order numbers (`ART`) |
| [`perfboard.svg`](../hardware/perfboard.svg) | board plan with all parts and numbered wires |
| [`perfboard.md`](../hardware/perfboard.md) | part list with positions, order list, wire list, jumpers, assembly and test steps |
| `perfboard.html` | interactive plan: click wires and parts to mark them as soldered (stored in the browser), mirrored view of the solder side, net filter, order list |
| `kicad_perfboard.py` → `kicad/sundance_adapter.kicad_pcb` | KiCad view of the perfboard: footprints on the exact hole positions, wires drawn on user layers. No tracks, for viewing and 3D only |

```bash
python3 hardware/perfboard.py
# KiCad's bundled Python, e.g. on macOS:
/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 hardware/kicad_perfboard.py
```

### 3.1 Test steps (perfboard and PCB)

1. **Without ICs and Pico:** check continuity J1 pin k ↔ J2 pin k for every pin except KEYS (pin 5). KEYS must be open between J1 and J2, and closed with JP1 on C-P.
2. No short between 12 V, fused 12 V, 5 V, 3.3 V and GND. F1 reads a few ohms.
3. Plug JP2 on. Feed 12 V into J1 from a current-limited bench supply: 5 V at PS1's output and at U2 pin 14.
4. Insert the Pico (still without U1/U2): 3.3 V at U1 pin 1.
5. Insert U1/U2, set JP1 to **C-P**, spa off, connect the adapter between controller and panel. The panel must work normally. Optionally check with a logic analyzer on J3 (before plugging it in, check with a multimeter that no J3 pin is above 5 V).
6. Flash the firmware and set it up ([../firmware/README.md](../firmware/README.md)). The status page must show about 124 frames/s and the panel display.
7. Only then switch the spa off, set JP1 to **G-C**, and test pressing keys with harmless keys first (Display, Invert).

## 4. PCB Rev 1

![PCB Rev 1, angled view](images/pcb_angled.png)

- **84 × 76 mm**, 2 layers, through-hole only, four M3 holes on a **77 × 68 mm** pattern for the Hammond 1554F / Gainta G212 enclosures (a 3D-printed enclosure gets the same pattern).
- The circuit is the perfboard circuit: the nets come from `perfboard.py`.
- Top edge: SPA CTRL (J1) and SPA PANEL (J2) stacked on the left, so both ribbon cables leave on the same side; ANALYZER (J3), which is only needed for debugging, on the right.
- Nothing is placed under the Pico or the LAN module, so both can be soldered in directly without sockets. The resistors, C1/C2 and D1 sit in two rows below the Pico. There are about 16.5 mm free under the RJ45 jack for the plug and cable.
- The silkscreen has only reference designators and connector names. A short jumper legend sits under the resistors, where a LAN plug does not cover it. Part values are in the BOM (section 2), not on the board.
- Copper: own grid router plus GND planes on both layers, power tracks 0.4 mm, no tracks under the Pico's Wi-Fi antenna (keep-out area of the Pico footprint).
- Checked against the working perfboard netlist, the chip pinouts (CD4050B, 74HCT32, R-78E) and the firmware pin definitions (`bus.h`, `net.cpp`): all nets match.

Files:

| File | Content |
|---|---|
| `hardware/kicad_jlc.py` | generator (runs with KiCad's Python, `STAGE=route`): places footprints, routes, fills zones, writes the board |
| `hardware/kicad_jlc/sundance_bridge.kicad_pcb`, `.kicad_pro` | KiCad 10 project |
| `hardware/kicad_jlc/export_manufacturing.sh` | DRC, Gerber/drill export, ZIP, renders |
| `hardware/kicad_jlc/manufacturing/sundance_bridge_rev1_gerber.zip` | Gerber and drill files for PCB manufacturers (e.g. JLCPCB: 2 layers, 1.6 mm, 1 oz) |
| `hardware/kicad_jlc/render_top.png`, `render_angled.png` | 3D renders |

Open before building the PCB (open):

- The PCB has not been manufactured or tested; the perfboard build is the tested reference.
- The height of the Pico female headers is assumed to be at least 8.5 mm (not measured).
- The 12 V current drawn from J7 has not been measured. The perfboard build has been running from J7 with Wi-Fi since 2026-12-19 (measured), so the supply is sufficient for that setup.

## 5. Installation

- Work on the controller only with mains power off.
- Short ribbon cable from J7 to SPA CTRL (J1); the original panel cable into SPA PANEL (J2). Pin 1 of all box headers is marked with ▽ on the PCB.
- Mount the enclosure outside the mains section of the control box, not on the heater. For Wi-Fi use a plastic enclosure and keep the Pico antenna away from metal. At the reference spa the signal is about −75 to −84 dBm, which works but caused two short outages that the firmware recovers from by itself (measured).
- Start with JP1 on C-P (read-only), switch to G-C once reading works.
