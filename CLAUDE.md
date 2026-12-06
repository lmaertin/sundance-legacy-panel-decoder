# Sundance 880 control panel – reverse engineering

Goal: decode the old (pre-RS485) 96-bit protocol between the controller and the control panel of a Sundance 880 spa (built 2014). Passive listening only, never send anything.

## Layout
- `docs/protocol.md` – state of knowledge (with Mermaid), levels measured/plausible/open. Keep it up to date.
- `docs/panel_reference.png` – panel keys and LCD symbols (from sundance-capture-cockpit).
- `docs/wiring.md` – tapping J7 (2×5 ribbon to the controller), J7 voltages incl. 12 V pins; source: ccutrer/balboa_worldwide_app#97.
- `docs/client.md` – client documentation.
- `docs/profile_2026-12-06.json` – backup of the learned keys/symbols.
- `docs/sunsmart_app.md` – analysis of the SunSmart Android app (third-party source). Two cables leave the panel: ribbon to the spa controller (= our 96-bit bus, all keys except light) and mini-DIN to the LED controller "DCU" (light). The SunSmart box sits between both cables, so also on our bus.
- `decoder/sundance_panel/` – sigrok decoder, tested with sigrok-cli 0.7.2 against all recordings and live. Without installing: `SIGROKDECODE_DIR=$PWD/decoder sigrok-cli -i recordings/12-00_8-00.zip -P sundance_panel:clk=D7:strobe=D6:data=D5:keys=D4 -A sundance_panel=text:key`. PulseView untested.
- `tools/sundance_client.py` – interactive client, `python3 tools/sundance_client.py --live` (or `--file X.zip`). Commands: guide, status, watch, watchbits, learnkey, learnsymbol, keys, symbols, save/load, quit. Loads/saves `sundance_profile.json`.
- `recordings/` – recordings at 8/24 MHz (.zip/.sr = sigrok sessions).

## Hardware / live (measured)
Analyzer: Saleae Logic clone, sigrok driver fx2lafw, 8 MHz. fx2lafw keeps the original bit position in `-O binary` (D7 = bit 7) → the client always enables D0–D7. sigrok-cli runs with its own stdin pipe (`--continuous` otherwise stops at the first key press in the terminal) and its own process group (otherwise Ctrl-C kills it). D0–D3 unused.

## Bus (measured)
CLK D7 (1 MHz, data on rising edge), STB D6 (84 µs, every approx. 8.04 ms), DATA D5, KEYS D4. 96 clocks per frame: 16 key bits (D4, one-hot), then 80 display bits (D5). D4 in the 80-bit part = D5 of the previous frame. Sample at 8 MHz or more.

## Display
- Bytes 6..9 = 7-segment (byte 9 left, bits 0-6 a-g, bit 7 dot, active low). The 7 appears as a,b,c,f (measured, `_ALT` in client and decoder).
- Clock mode: dot after digit 4 (byte 6 bit 7) on = time → shown as `HH:MM`. Dot 2 (byte 8 bit 7) in clock mode: meaning open (not AM).
- Frames alternate polarity (bitwise inverted, byte 5 bits 5/6 always 1). Invert key: digit order reversed + glyphs rotated 180°.
- Bytes 0..5 = symbols. Learned (value when ON): heater 5.1 (0), set_temp 3.0 (0), pump1 1.0+2.4, pump2 1.1+2.6, blower 2.3+3.6 (all 0, both bits always flip together, on/off only). am: stored as 0.7+1.3+3.2 – UNCERTAIN, 3.2 is probably the temperature symbol; AM = 0.7 and/or 1.3. "START" is always shown below the time; AM/PM in the same spot.
- Symbol measurements ignore the digit bytes 6–9 completely.

## Keys (position = bit in the 16 key bits, all measured)
5 Blower, 6 Jets 1, 7 Jets 2, 8 Select, 9 Display, 10 Cycle, 11 Mode, 12 Cooler, 13 Invert, 14 Warmer. Positions 0–4 and 15 never used. Light/Light Mode: no change on this bus; they go over the mini-DIN cable to the LED controller "DCU".

## Open / next steps
- Separate AM (0.7 vs 1.3), measure PM in the afternoon; remaining symbols: lock, sanitizer, cycle_set, cycle_running, clock (START), duration, set_time, filter, pm, mode_standard.
- Meaning of the 2nd bit for Jets/Blower (2nd LCD segment or key LED), dot 2 in clock mode.
- Mini-DIN panel → DCU (light): pinout, signal type (UART?); measure the voltage before connecting to D0–D3 (analyzer max. approx. 5 V).
- Test the decoder in PulseView.

## Rules
No claims without measurement; keep the levels (measured/plausible/open). Language: English. When sending later: heater/pumps/ozone, never bypass the overheat protection, mind mains voltage.
