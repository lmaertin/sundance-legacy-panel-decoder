# sundance-legacy-panel-decoder

Reverse engineering of the control-panel bus of legacy Sundance spas (880 series, before the RS485 panels of ~2016). The goal is to read the panel's display and keys with a logic analyzer – and later with a small, permanently installed Raspberry Pi Pico board that reports to Home Assistant.

This is an independent hobby project, not affiliated with or endorsed by Sundance Spas. Everything was found by **passive listening**; nothing in this repository sends data to the spa.

![Panel reference](docs/panel_reference.png)

## Status (2026-12-12)

| Area | State |
|---|---|
| Bus: 4 signals on the 10-pin ribbon, 96-bit frames, ≈124 Hz | measured |
| Pinout of controller connector J7 incl. voltages | measured |
| Signal directions (controller drives CLK/STB/DATA, panel drives KEYS) | measured |
| 7-segment digits, polarity inversion, rotated display, clock mode | measured |
| All 10 keys on this bus (Light/Light Mode use a separate cable) | measured |
| 16 LCD symbols (heater, pumps, blower, lock, AM/PM, filter-cycle menu, filter, sanitizer, Standard mode, °C …) | measured |
| "filter cycle running" symbol | open |
| Circulation pump | no symbol, not visible on the bus |
| Permanently installed reader (Raspberry Pi Pico) | planned, not published yet |

Quick facts:

- Ribbon cable J7: 1/3 = 5 V, 2/4 = **12 V**, 5 = KEYS, 6 = DATA, 7 = STB, 8 = CLK, 9/10 = GND.
- Frame: STB pulse, 16 key bits on KEYS (one-hot, positions 5–14), ≈7.7 ms pause, 80 display bits on DATA (bytes 0–5 symbols, bytes 6–9 digits, active low), sampled on the rising edge of the 1 MHz clock.
- Every other frame is bitwise inverted (LCD drive); the decimal point is missing in about 20 % of frames.

## Documentation

| Document | Content |
|---|---|
| [docs/protocol.md](docs/protocol.md) | the protocol: signals, frame, display encoding, symbol bits, keys, timing, open points |
| [docs/wiring.md](docs/wiring.md) | tapping the J7 ribbon cable; third-party background from the balboa_worldwide_app issue |
| [docs/reproducing_measurements.md](docs/reproducing_measurements.md) | **how to repeat every measurement** on your own spa |
| [docs/client.md](docs/client.md) | interactive client, guided learning program, boot logger |
| [docs/learning_programs.md](docs/learning_programs.md) | key sequences per LCD symbol (from the owner's manual) |
| [docs/sunsmart_app.md](docs/sunsmart_app.md) | what the SunSmart Wi-Fi app reveals (third-party source) |
| [decoder/sundance_panel/README.md](decoder/sundance_panel/README.md) | sigrok / PulseView protocol decoder |
| [legacy/README.md](legacy/README.md) | superseded early exploration |

## Firmware (Pico 2 W bridge)

`firmware/` holds the firmware for a Raspberry Pi Pico 2 W that listens on the bus and presses panel keys: Home Assistant via MQTT discovery (thermostat, heat mode, jets, blower, keys), web admin panel, spa clock and date setting (manual or NTP, automatic sync off by default), settings backup/restore, OTA updates. Build, settings and changelog: [firmware/README.md](firmware/README.md). The adapter hardware is not published yet.

## Quick start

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
| `recordings/` | captures (`.sr`/`.zip`) and boot logs |
| `sundance_profile.json` | learned keys and symbol bits of the reference spa |
| `docs/` | documentation |
| `legacy/` | superseded early scripts and analyses |

## Safety

A spa controller carries mains voltage and switches heaters and pumps. Work only on the low-voltage panel cable, re-plug probes only with the spa switched off at the breaker, and never connect a 5 V logic analyzer to the 12 V pins. If you ever inject key presses: never bypass the controller's overheat protection. Use at your own risk.

## Related

- Newer Sundance/Balboa RS-485 systems: [Balboa protocol documentation](https://github.com/ccutrer/balboa_worldwide_app/blob/main/doc/protocol.md); discussion of this panel in [ccutrer/balboa_worldwide_app#97](https://github.com/ccutrer/balboa_worldwide_app/issues/97)
- Older Balboa GL/EL systems (a different legacy family): [balboa_GL_ML_spa_control](https://github.com/netmindz/balboa_GL_ML_spa_control)
- [sundance-capture-cockpit](https://github.com/lmaertin/sundance-capture-cockpit) – web UI for annotated captures

## License

Apache License 2.0, see [LICENSE](LICENSE).
