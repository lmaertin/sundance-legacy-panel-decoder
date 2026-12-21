# Sundance 880 control panel – reverse engineering

Goal: decode the old (pre-RS485) 96-bit protocol between the controller and the control panel of a Sundance Series 880 Cameo (built 2014), and run a Pico 2 W bridge that reads the bus and presses panel keys (Home Assistant via MQTT). Hobby project, not affiliated with Sundance; nothing was decrypted, everything was learned from raw captures. The analysis tools only listen; only the bridge presses keys (jumper JP1 G-C).

## Layout
- `docs/protocol.md` – state of knowledge (with Mermaid), levels measured/plausible/open. Keep it up to date.
- `docs/reproducing_measurements.md` – how to repeat every measurement (wiring, voltages, direction, keys, symbols, boot log, timing).
- `docs/wiring.md` – tapping J7; measured pinout plus third-party background (ccutrer/balboa_worldwide_app#97).
- `docs/client.md` – client documentation; `docs/learning_programs.md` – key sequences per symbol from the owner's manual (manual itself not in the repo).
- `docs/sunsmart_app.md` – discontinued SunSmart module: connection, app features, mapping to keys. App↔cloud/module protocol details were removed on purpose (not needed, legally sensitive); do not add them back.
- `docs/hardware.md` – bridge hardware: circuit, jumpers JP1/JP2, BOM, perfboard build (`hardware/perfboard.py`, 70 × 90 mm, 31 × 26 holes) and PCB Rev 1 (`hardware/kicad_jlc.py`, 84 × 76 mm, M3 pattern 77 × 68 mm, not manufactured yet). No ADC dividers.
- `firmware/` – bridge firmware (Arduino-Pico core), README, CHANGELOG, host tests `firmware/test/run_tests.sh`.
- `docs/images/` – PCB renders and web UI screenshots for the README.
- `decoder/sundance_panel/` – sigrok decoder, tested with sigrok-cli 0.7.2. `SIGROKDECODE_DIR=$PWD/decoder sigrok-cli -i recordings/12-00_8-00.zip -P sundance_panel:clk=D7:strobe=D6:data=D5:keys=D4 -A sundance_panel=text:key`. PulseView untested; flickering decimal point not handled yet.
- `tools/sundance_client.py` – interactive client (`--live` or `--file X.zip`). Commands: guide, status, watch, watchbits, learnkey, learnsymbol, wizard (parts mode, filtermenu, clock, lock, filter; reads the mode from the bus), keys, symbols, save/load, quit. German aliases anleitung/lernprogramm. Loads/saves `sundance_profile.json`.
- `tools/bootlog.py` – long-term logger to `recordings/boot/`; `tools/keys_measure.py` – KEYS timing (`analyze`, `timing`) and direction (`direction`).
- `recordings/` – captures at 8/24 MHz (default channels); `recordings/keys/` uses `clk=D6,strobe=D5,data=D4,keys=D7`; `recordings/boot/` text logs.

## Hardware / live (measured)
Analyzer: Saleae Logic clone, fx2lafw, 8 MHz. Header CH1/CH2 … CH7/CH8, CLK/GND; CHn = D(n−1); the analyzer's CLK pin is a clock input, not GND. fx2lafw keeps the original bit position in `-O binary` → the client always enables D0–D7. sigrok-cli runs with its own stdin pipe and process group.

J7 (measured 2026-12-12): 1 5 V, 2 12 V, 3 5 V, 4 12 V, 5 KEYS, 6 DATA, 7 STB, 8 CLK, 9 GND, 10 GND. Never plug the analyzer 1:1 (12 V on CH2/CH4). Dupont wires: pin 5→CH5, 6→CH6, 7→CH7, 8→CH8, 10→GND. Without solid GND: glitches and USB dropouts. Panel drives KEYS; controller drives CLK/STB/DATA (without panel: KEYS constant high, display " 21A").

## Bus (measured)
CLK D7 (1 MHz, data on rising edge), STB D6 (84 µs, every ≈8.04 ms), DATA D5, KEYS D4. 96 clocks per frame: 16 key bits (one-hot), then 80 display bits. Sample at 8 MHz or more.

## Display
- Bytes 6..9 = 7-segment (byte 9 left, bits 0-6 a-g, bit 7 dot, active low). 7 appears as a,b,c,f.
- Decimal point (byte 8 bit 7) missing in ≈20 % of frames; client and bootlog pick the variant with the dot.
- Clock mode: dot after digit 4 on → `HH:MM`. Dot 2 in clock mode: meaning open.
- Frames alternate polarity (byte 5 bits 5/6 always 1). Invert key: digit order reversed + glyphs rotated.
- Symbols (byte.bit, value when ON): heater 5.1 (0), set_temp 3.0 (0), pump1 1.0+2.4, pump2 1.1+2.6, blower 2.3+3.6 (0), am 0.7 (0), pm 0.6 (0), set_time 1.2 (0), lock 5.0 (0), cycle_set 4.7 (0), clock/START 3.3 (0), duration 3.4 (0), celsius 3.2 (0), mode_standard 2.2 (0) + 5.2 (1), sanitizer 2.1 (0), filter 1.4 + 3.7 (0, blinking). Open: cycle_running, bit 1.3 (on in clock view), Economy-menu cycle number (4.2/4.1?).
- Circulation pump: no symbol, not visible on the bus (measured). Boot: " 2.1A" ≈2 s, then 40.0C counting down to the water temperature.
- Symbol measurements ignore digit bytes 6–9.

## Keys (all measured)
5 Blower, 6 Jets 1, 7 Jets 2, 8 Select, 9 Display, 10 Cycle, 11 Mode, 12 Cooler, 13 Invert, 14 Warmer. Light/Light Mode go over the mini-DIN cable to the LED controller "DCU".

## Open / next steps
- cycle_running (log a filter-cycle start with bootlog), dot 2 / bit 1.3.
- Mini-DIN panel → DCU: pinout, signal type; measure the voltage first.
- Decoder: flickering dot, PulseView test.
- Bridge: LAN (W5500) not tested on the device (planned with Pico 2 without Wi-Fi support); PCB Rev 1 not manufactured.

## Rules
No claims without measurement; keep the levels (measured/plausible/open). Language: English. Don't publish other third-party documents (manuals, datasheets, dealer photos); exception, by the owner's decision: the SunSmart installation guide in docs/third_party/ (no longer available from Sundance). Never add app/cloud protocol details of SunSmart (history was rewritten 2026-12-21 to remove them). Pressing keys switches heater/pumps/ozone: never bypass the overheat protection, mind mains voltage.
