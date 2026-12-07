# Sundance Legacy Panel Bus Decoder

Reverse engineering of the old (pre-RS485) 96-bit bus between the spa controller and the control panel of a **Sundance 880 series** spa (built 2014). Passive listening only: nothing in this repository sends anything to the spa - yet!

Not affiliated with or endorsed by Sundance Spas. Everything here comes from logic analyzer recordings of one panel; see the confidence levels (measured / plausible / open) in the docs.

## Reference to newer RS-485 systems
This project investigates the Sundance 880 legacy panel interface found on pre-2016 systems, including the Sundance 880, build before 2016. For the newer Balboa protocol, see the [Balboa protocol documentation](https://github.com/ccutrer/balboa_worldwide_app/blob/main/doc/protocol.md). For older GL/EL systems, see [balboa_GL_ML_spa_control](https://github.com/netmindz/balboa_GL_ML_spa_control), which documents a separate legacy controller family.

## What is known

- **Bus:** CLK (1 MHz, data on the rising edge), STB (84 µs, every approx. 8.04 ms), DATA, KEYS. 96 clocks per frame: 16 key bits (one-hot) followed by 80 display bits. Sample at 8 MHz or more.
- **Display:** bytes 6–9 are 7-segment digits (active low, bit 7 = dot), bytes 0–5 are LCD symbols. Frames alternate polarity. Clock mode is detected and shown as `HH:MM`; the Invert key reverses and rotates the digits.
- **Keys:** positions 5 Blower, 6 Jets 1, 7 Jets 2, 8 Select, 9 Display, 10 Cycle, 11 Mode, 12 Cooler, 13 Invert, 14 Warmer. Light and Light Mode are not on this bus (separate mini-DIN cable to the LED controller).
- **Symbols learned so far:** heater, set temperature, Jets 1, Jets 2, blower; AM is uncertain. Ten more are open.

Details: [docs/protocol.md](docs/protocol.md).

## Layout

| Path | Content |
|---|---|
| `docs/protocol.md` | protocol description with diagrams and confidence levels |
| `docs/wiring.md` | how to tap the J7 ribbon cable to the spa controller, J7 voltages (12 V pins!) |
| `docs/client.md` | documentation of the interactive client |
| `docs/sunsmart_app.md` | analysis of the SunSmart Android app (Wi-Fi module): command set, status fields, error codes, wiring |
| `docs/panel_reference.png` | panel keys and LCD symbols |
| `docs/profile_2026-12-06.json` | backup of the learned keys and symbols |
| `decoder/sundance_panel/` | sigrok protocol decoder (sigrok-cli, PulseView) |
| `tools/sundance_client.py` | interactive client: live or from a recording, learns keys and symbols |
| `tools/test_decoder.py` | offline test harness for the decoder (no sigrok needed) |
| `recordings/` | recordings at 8 and 24 MHz (`.zip` = sigrok session files) |
| `sundance_profile.json` | current profile used by the client |

## Quick start

Requirements: Python 3.9+, `numpy`; for live capture or the decoder `sigrok-cli` (tested with 0.7.2) and a logic analyzer (tested: Saleae Logic clone with the fx2lafw driver, 8 MHz).

Wiring used here: CLK = D7, STB = D6, DATA = D5, KEYS = D4, tapped with a 2×5 ribbon cable at connector J7 of the controller board. **J7 also carries 12 V on two pins** – read [docs/wiring.md](docs/wiring.md) before connecting an analyzer.

Decode a recording with sigrok-cli without installing the decoder:

```bash
SIGROKDECODE_DIR=$PWD/decoder sigrok-cli -i recordings/12-00_8-00.zip -P sundance_panel:clk=D7:strobe=D6:data=D5:keys=D4 -A sundance_panel=text:key
```

Interactive client, from a recording or live:

```bash
python3 tools/sundance_client.py --file recordings/29_9_12-45.zip
```

```bash
python3 tools/sundance_client.py --live
```

Type `guide` in the client for a walkthrough of learning keys and symbols.

## Safety

The spa controller carries mains voltage. Only work on the low-voltage lines to the panel, and check voltages before connecting a logic analyzer (most take max. approx. 5 V). Should frames ever be injected: never bypass the controller's overheat protection.
