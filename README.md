# sundance-legacy-panel-decoder

Reverse engineering of the control-panel bus of legacy Sundance spas (880 series, before the [RS485 panels](https://github.com/ccutrer/balboa_worldwide_app/blob/main/doc/protocol.md) of about 2016), plus a small bridge that connects such a spa to Home Assistant. A Raspberry Pi Pico 2 W on an adapter board reads the panel's display and keys from the bus and can press panel keys. It reports to Home Assistant via MQTT and has its own web interface.

**Why this exists:** Sundance offered the **SunSmart** Wi-Fi module and app for these spas. The SunSmart module (v1, for pools before 2016) is no longer available, so these spas can only be operated at their panel. This bridge replaces it: built from standard parts, connected locally to Home Assistant, no cloud. More about the module: [docs/sunsmart_app.md](docs/sunsmart_app.md) and its [installation guide](docs/third_party/sundance_sunsmart_installation_guide_6530-516_RevA.pdf).

This project took many experiments at the spa and a fair amount of AI budget. If it helps you, a coffee is welcome – but never expected.

[![Support me on Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/lmaertin)

> [!IMPORTANT]
> **This is an independent hobby project.** It is not a Sundance Spas product and is not affiliated with, endorsed or supported by Sundance Spas or Balboa. Names are used only to describe compatibility.
>
> **No encryption was broken and no firmware was read out.** The bus is not encrypted. The protocol was worked out from raw logic-analyzer data of our own spa: we pressed each panel key and made each display symbol appear and disappear, then looked at which bits changed (see [How the protocol was found](#how-the-protocol-was-found)).
>
> Tested on one spa only (see [Compatible spas](#compatible-spas)). Use at your own risk: a spa controller carries mains voltage, and modifying it may void your warranty.

![Web interface: Monitor & Control page](docs/images/webui.png)

*Web interface of the bridge (page Monitor & Control): live panel display with LCD symbols, target temperature, heat mode, panel keys, bus and network status.*

## Compatible spas

| Spa | Year | State |
|---|---|---|
| Sundance Series 880 **Cameo** | 2014 | tested: protocol, bridge in daily use |

Other Sundance 880 series models from before the RS485 panels (about 2016) probably use the same panel bus (plausible, not tested). If you try it on another model, please open an issue with model and year.

## Status (2026-12-21)

| Area | State |
|---|---|
| Bus: 4 signals on the 10-pin ribbon, 96-bit frames, ≈124 Hz | measured |
| Pinout of controller connector J7 incl. voltages, signal directions | measured |
| 7-segment digits, polarity inversion, rotated display, clock mode | measured |
| All 10 keys on this bus (Light/Light Mode use a separate cable, see below) | measured |
| 16 LCD symbols (heater, pumps, blower, lock, AM/PM, filter-cycle menu, filter, sanitizer, Standard mode, °C …) | measured |
| "filter cycle running" symbol | open |
| Circulation pump | no symbol, not visible on the bus |
| Bridge on perfboard (Pico 2 W): reading, pressing keys, Home Assistant | in daily use since 2026-12-19 |
| Bridge PCB Rev 1 | designed, DRC clean, not manufactured yet |

Quick facts:

- Ribbon cable J7: 1/3 = 5 V, 2/4 = **12 V**, 5 = KEYS, 6 = DATA, 7 = STB, 8 = CLK, 9/10 = GND.
- Frame: STB pulse, 16 key bits on KEYS (one-hot, positions 5–14), ≈7.7 ms pause, 80 display bits on DATA (bytes 0–5 symbols, bytes 6–9 digits, active low), sampled on the rising edge of the 1 MHz clock.
- Every other frame is bitwise inverted (LCD drive); the decimal point is missing in about 20 % of frames.

## How the protocol was found

1. **Capture:** a cheap 8-channel logic analyzer (sigrok, fx2lafw) on a Y cable at J7 recorded CLK, STB, DATA and KEYS at 8–24 MHz. Nothing was sent to the spa in this phase.
2. **Frame structure:** counting clocks between strobes showed 96-bit frames: 16 key bits, then 80 display bits.
3. **Learning keys:** each panel key was pressed several times while the client watched the key bits. Every key sets exactly one bit; its position was recorded.
4. **Learning the display:** known displays (temperature, clock, menu texts) were compared with the bytes to find the 7-segment encoding. For the LCD symbols, the client's guided learning program walks through key sequences from the owner's manual (lock, clock setting, filter-cycle menu …) and records which bits change while a symbol appears or disappears.
5. **Checking:** every result is marked *measured*, *plausible* or *open* and can be repeated with the captures and tools in this repository ([docs/reproducing_measurements.md](docs/reproducing_measurements.md)).

Only after that did the bridge start pressing keys – the same way the panel does, by setting one key bit in the key window of a frame.

## The bridge

A Raspberry Pi Pico 2 W on an adapter board between the spa controller and the panel. Firmware: [firmware/README.md](firmware/README.md). Hardware (perfboard and PCB): [docs/hardware.md](docs/hardware.md).

- **Home Assistant via MQTT discovery:** thermostat with heat mode (comfort/eco), switches for jets 1/2 and blower, buttons for all panel keys, sensors for display, temperatures, LCD symbols and diagnostics.
- **Web interface** on the device: live display with all LCD symbols, panel keys, target temperature and heat mode, network/MQTT/Home Assistant settings, spa clock (manual or NTP), firmware update over the network, settings backup.
- **Safety:** every press is checked behind the OR gate, a wrong bit locks pressing until reboot, presses are rate-limited, and a jumper (JP1) decides in hardware whether the bridge may press keys at all.

| PCB Rev 1 (KiCad render) | Perfboard build (KiCad model) |
|---|---|
| ![PCB Rev 1](docs/images/pcb_top.png) | ![Perfboard build](docs/images/perfboard_angled.png) |

> [!NOTE]
> **Lights are not supported.** The LED lights are driven by a separate LED controller (DCU), connected to the panel with its own mini-DIN cable, not over the panel bus. The current hardware and software do not control the lights, and this is not planned at the moment. Community extensions are always welcome – I am happy to help.

## Documentation

| Document | Content |
|---|---|
| [docs/protocol.md](docs/protocol.md) | the protocol: signals, frame, display encoding, symbol bits, keys, timing, open points |
| [docs/hardware.md](docs/hardware.md) | bridge hardware: circuit, jumpers, BOM, perfboard build, PCB Rev 1, installation |
| [firmware/README.md](firmware/README.md) | bridge firmware: features, building, MQTT, web interface; [changelog](firmware/CHANGELOG.md) |
| [docs/wiring.md](docs/wiring.md) | tapping the J7 ribbon cable; third-party background from [balboa_worldwide_app#97](https://github.com/ccutrer/balboa_worldwide_app/issues/97) |
| [docs/reproducing_measurements.md](docs/reproducing_measurements.md) | **how to repeat every measurement** on your own spa |
| [docs/client.md](docs/client.md) | interactive client, guided learning program, boot logger |
| [docs/learning_programs.md](docs/learning_programs.md) | key sequences per LCD symbol (from the owner's manual) |
| [docs/sunsmart_app.md](docs/sunsmart_app.md) | the discontinued SunSmart Wi-Fi module: where it was connected, what the app offered, mapping to panel keys |
| [decoder/sundance_panel/README.md](decoder/sundance_panel/README.md) | sigrok / PulseView protocol decoder |

## First steps with a logic analyzer

You do not need the bridge to look at your own spa's bus. A cheap 8-channel USB logic analyzer (Saleae clone, sigrok driver `fx2lafw`) and [sigrok-cli](https://sigrok.org/wiki/Sigrok-cli) are enough. Nothing is sent to the spa; the analyzer only listens.

**1. Connect** (spa off at the breaker). Tap the 2×5 ribbon cable between controller (J7) and panel, e.g. with a 2×5 IDC splitter or a third connector crimped onto an extension cable. Connect single Dupont wires:

| Ribbon pin | Signal | Analyzer | sigrok |
|---|---|---|---|
| 10 | GND | GND | – |
| 5 | KEYS | CH5 | D4 |
| 6 | DATA | CH6 | D5 |
| 7 | STB | CH7 | D6 |
| 8 | CLK | CH8 | D7 |

> [!WARNING]
> Pins 2 and 4 carry **12 V**, pins 1 and 3 carry 5 V. Leave pins 1–4 and 9 unconnected and never plug an analyzer 1:1 onto the spa cable – most cheap analyzers tolerate only about 5 V. The bridge's ANALYZER header (J3) is the exception: it carries only the bus signals and GND, so a 1:1 ribbon cable is fine there.

Pin 1 is marked with a triangle on the connector (usually the red wire). More detail and troubleshooting: [docs/reproducing_measurements.md](docs/reproducing_measurements.md) section 2.

**Y cable – easiest way:** take a ready-made 10-pin (2×5) IDC extension cable and press one extra 2×5 IDC connector onto the ribbon somewhere in the middle (a vise or IDC crimp tool is enough). The extension goes between controller and panel, the extra connector is the analyzer tap. Alternatively build it from two 2×5 IDC plugs, one 2×5 IDC socket and 10-wire ribbon cable. Either way, **cut the key (nose) off the 2×5 IDC connector that goes into the spa controller**, otherwise it does not fit into the controller's socket. The notch still lines up with the socket, so the orientation stays the same as with the original panel cable.

**2. Check the analyzer:** spa on, analyzer on USB, `sigrok-cli --scan` should list `fx2lafw`.

**3. Decode.** Both decoders in this repository work live and with the captures in `recordings/`:

```bash
# sigrok protocol decoder (decoder/sundance_panel, no installation needed):
# prints display text and key presses
SIGROKDECODE_DIR=$PWD/decoder sigrok-cli -d fx2lafw --config samplerate=8m --continuous \
  -P sundance_panel:clk=D7:strobe=D6:data=D5:keys=D4 -A sundance_panel=text:key

# the same with a capture from this repository
SIGROKDECODE_DIR=$PWD/decoder sigrok-cli -i recordings/12-00_8-00.zip \
  -P sundance_panel:clk=D7:strobe=D6:data=D5:keys=D4 -A sundance_panel=text:key

# interactive client (also names the LCD symbols and can learn new keys/symbols)
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python tools/sundance_client.py --live          # or --file recordings/12-00_8-00.zip
#   sundance> watch       (display changes and key presses)
#   sundance> status
```

Sample at 8 MHz or more (the bus clock is 1 MHz). The sigrok decoder can also be loaded into PulseView (not tested there yet; [decoder/sundance_panel/README.md](decoder/sundance_panel/README.md)). In the client, type `guide` for a walkthrough and `wizard` for the guided learning program.

## Repository layout

| Path | Content |
|---|---|
| `tools/` | `sundance_client.py` (interactive client), `bootlog.py` (long-term logger), `keys_measure.py` (KEYS timing/direction), `test_decoder.py` |
| `decoder/sundance_panel/` | sigrok protocol decoder |
| `firmware/` | bridge firmware (Arduino-Pico core), host tests, OTA script |
| `hardware/` | perfboard plan generator, KiCad projects, Gerber files |
| `recordings/` | captures (`.sr`/`.zip`) and boot logs |
| `sundance_profile.json` | learned keys and symbol bits of the reference spa |
| `docs/` | documentation and images |

## Safety

A spa controller carries mains voltage and switches heaters and pumps. Work only on the low-voltage panel cable, plug and unplug only with the spa switched off at the breaker, and never connect a 5 V logic analyzer to the 12 V pins of J7. The bridge only presses keys like a person would; it never bypasses the controller's overheat or flow protection.

## License

Apache License 2.0, see [LICENSE](LICENSE).
