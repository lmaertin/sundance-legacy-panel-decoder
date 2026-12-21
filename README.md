# sundance-legacy-panel-decoder

Reverse engineering of the control-panel bus of legacy Sundance spas (880 series, before the RS485 panels of about 2016), plus a small bridge that connects such a spa to Home Assistant. A Raspberry Pi Pico 2 W on an adapter board reads the panel's display and keys from the bus and can press panel keys. It reports to Home Assistant via MQTT and has its own web interface.

This project took many experiments at the spa and a fair amount of AI budget. If it helps you, a coffee is welcome – but never expected.

[![Support me on Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/lmaertin)

> [!IMPORTANT]
> **This is an independent hobby project.** It is not a Sundance Spas product and is not affiliated with, endorsed or supported by Sundance Spas or Balboa. Names are used only to describe compatibility.
>
> **No encryption was broken and no firmware was read out.** The bus is not encrypted. The protocol was worked out from raw logic-analyzer data of our own spa: we pressed each panel key and made each display symbol appear and disappear, then looked at which bits changed (see [How the protocol was found](#how-the-protocol-was-found)).
>
> Tested on one Sundance 880 spa built in 2014. Use at your own risk: a spa controller carries mains voltage, and modifying it may void your warranty.

![Panel reference](docs/panel_reference.png)

## Status (2026-12-21)

| Area | State |
|---|---|
| Bus: 4 signals on the 10-pin ribbon, 96-bit frames, ≈124 Hz | measured |
| Pinout of controller connector J7 incl. voltages, signal directions | measured |
| 7-segment digits, polarity inversion, rotated display, clock mode | measured |
| All 10 keys on this bus (Light/Light Mode use a separate cable) | measured |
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

![Web interface: Monitor & Control page](docs/images/webui.png)

*Web interface of the bridge (page Monitor & Control): live panel display with LCD symbols, target temperature, heat mode, panel keys, bus and network status.*

| PCB Rev 1 (KiCad render) | Perfboard build (KiCad model) |
|---|---|
| ![PCB Rev 1](docs/images/pcb_top.png) | ![Perfboard build](docs/images/perfboard_angled.png) |

## Documentation

| Document | Content |
|---|---|
| [docs/protocol.md](docs/protocol.md) | the protocol: signals, frame, display encoding, symbol bits, keys, timing, open points |
| [docs/hardware.md](docs/hardware.md) | bridge hardware: circuit, jumpers, BOM, perfboard build, PCB Rev 1, installation |
| [firmware/README.md](firmware/README.md) | bridge firmware: features, building, MQTT, web interface; [changelog](firmware/CHANGELOG.md) |
| [docs/wiring.md](docs/wiring.md) | tapping the J7 ribbon cable; third-party background from the balboa_worldwide_app issue |
| [docs/reproducing_measurements.md](docs/reproducing_measurements.md) | **how to repeat every measurement** on your own spa |
| [docs/client.md](docs/client.md) | interactive client, guided learning program, boot logger |
| [docs/learning_programs.md](docs/learning_programs.md) | key sequences per LCD symbol (from the owner's manual) |
| [docs/sunsmart_app.md](docs/sunsmart_app.md) | what the SunSmart Wi-Fi app reveals (third-party source) |
| [decoder/sundance_panel/README.md](decoder/sundance_panel/README.md) | sigrok / PulseView protocol decoder |
| [legacy/README.md](legacy/README.md) | superseded early exploration |

## Quick start (logic analyzer)

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

# replay a capture from this repository
.venv/bin/python tools/sundance_client.py --file recordings/12-00_8-00.zip
#   sundance> watch       (display changes and key presses)
#   sundance> status

# decode with sigrok-cli
SIGROKDECODE_DIR=$PWD/decoder sigrok-cli -i recordings/12-00_8-00.zip \
  -P sundance_panel:clk=D7:strobe=D6:data=D5:keys=D4 -A sundance_panel=text:key

# live, with a logic analyzer wired as in docs/reproducing_measurements.md
.venv/bin/python tools/sundance_client.py --live
```

Type `guide` in the client for a walkthrough, `wizard` for the guided learning program.

## Repository layout

| Path | Content |
|---|---|
| `tools/` | `sundance_client.py` (interactive client), `bootlog.py` (long-term logger), `keys_messung.py` (KEYS timing/direction), `test_decoder.py` |
| `decoder/sundance_panel/` | sigrok protocol decoder |
| `firmware/` | bridge firmware (Arduino-Pico core), host tests, OTA script |
| `hardware/` | perfboard plan generator, KiCad projects, Gerber files |
| `recordings/` | captures (`.sr`/`.zip`) and boot logs |
| `sundance_profile.json` | learned keys and symbol bits of the reference spa |
| `docs/` | documentation and images |
| `legacy/` | superseded early scripts and analyses |

## Safety

A spa controller carries mains voltage and switches heaters and pumps. Work only on the low-voltage panel cable, plug and unplug only with the spa switched off at the breaker, and never connect a 5 V logic analyzer to the 12 V pins of J7. The bridge only presses keys like a person would; it never bypasses the controller's overheat or flow protection.

## Related

- Newer Sundance/Balboa RS-485 systems: [Balboa protocol documentation](https://github.com/ccutrer/balboa_worldwide_app/blob/main/doc/protocol.md); discussion of this panel in [ccutrer/balboa_worldwide_app#97](https://github.com/ccutrer/balboa_worldwide_app/issues/97)
- Older Balboa GL/EL systems (a different legacy family): [balboa_GL_ML_spa_control](https://github.com/netmindz/balboa_GL_ML_spa_control)
- [sundance-capture-cockpit](https://github.com/lmaertin/sundance-capture-cockpit) – web UI for annotated captures

## License

Apache License 2.0, see [LICENSE](LICENSE).
