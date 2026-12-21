# Reproducing the measurements

Step-by-step guide to repeat every measurement in [protocol.md](protocol.md) on your own spa. Everything here is **passive**: nothing is sent to the panel or controller. (Pressing keys is done only by the bridge, see [hardware.md](hardware.md).)

> [!WARNING]
> The spa controller carries mains voltage. Work only on the low-voltage ribbon cable between controller and panel, and only re-plug probes with the spa switched off at the breaker. The ribbon carries **12 V on pins 2 and 4** – a cheap logic analyzer is rated for about 5 V. Never connect the analyzer 1:1 to the ribbon.

## 1. Equipment

| Item | Notes |
|---|---|
| USB logic analyzer, 8 channels, ≥ 8 MHz | tested: "24 MHz 8CH" Saleae clone, sigrok driver `fx2lafw` |
| 10-pin Y ribbon cable (2×5 IDC) | between controller J7 and panel, with a third connector as a tap |
| 5 female–female Dupont wires | from the tap to the analyzer |
| multimeter | for the voltage table |
| computer with `sigrok-cli` (tested 0.7.2), Python 3.9+, `numpy` | macOS and Linux tested |

Setup:

```bash
git clone https://github.com/lmaertin/sundance-legacy-panel-decoder.git
cd sundance-legacy-panel-decoder
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
sigrok-cli --scan            # must list the analyzer (fx2lafw)
```

## 2. Wiring

Pin 1 of the IDC connector is marked with a triangle (and usually a red wire). Count the contacts from there; odd pins in one row, even pins in the other.

1. Spa off. Plug the Y cable between controller and panel.
2. Connect **GND first**: tap pin 10 → analyzer GND.
3. Then the signals:

| Tap pin | Signal | Analyzer | sigrok |
|---|---|---|---|
| 10 | GND | GND | – |
| 5 | KEYS | CH5 | D4 |
| 6 | DATA | CH6 | D5 |
| 7 | STB | CH7 | D6 |
| 8 | CLK | CH8 | D7 |

Leave pins 1–4 (5 V / 12 V) and 9 (GND) unconnected. The analyzer counts from CH1, sigrok from D0: CHn = D(n−1). This mapping is the default of every tool in this repository (`clk=D7,strobe=D6,data=D5,keys=D4`).

4. Spa on, plug the analyzer into USB. If `sigrok-cli --scan` shows "No devices found" or "Firmware upload failed" right after plugging in, wait a few seconds and retry (the FX2 re-enumerates).

Troubleshooting:

- **Analyzer drops off USB while the pumps start:** probably a ground loop/transients. Make sure GND is seated firmly; running the laptop on battery can help.
- **Fewer than 96 clocks per frame, glitches:** GND missing or loose.
- **Text looks wrong or no frames:** wires shifted by one pin. Check with step 3.

## 3. Bus check: signals and frame structure

```bash
sigrok-cli -d fx2lafw --config samplerate=8m --channels D4,D5,D6,D7 --time 500 -o check.sr
python3 tools/sundance_client.py --file check.sr
```

At the `sundance>` prompt type `status`. The display text must match the panel (e.g. `31.5C`). Then decode with the sigrok decoder (no installation needed):

```bash
SIGROKDECODE_DIR=$PWD/decoder sigrok-cli -i check.sr \
  -P sundance_panel:clk=D7:strobe=D6:data=D5:keys=D4 -A sundance_panel=text:key
```

What [protocol.md](protocol.md) section 2 says and how to confirm it:

| Claim | Confirm with |
|---|---|
| CLK 1 MHz, 96 clocks per frame | `python3 tools/keys_messung.py analyze check.sr` (prints CLK high/low times and "Frames with 96 clocks") |
| STB 84 µs every ≈8 ms | same output ("STB pulse width"), or measure in PulseView |
| KEYS echoes DATA one frame later | PulseView: in the 80-bit display part, KEYS repeats the DATA bits of the previous frame |

## 4. Pin voltages

Multimeter black probe on pin 10 (GND), spa on. Put the red probe on a Dupont wire plugged into each pin instead of touching the connector directly – the probe slips easily onto the neighbouring pin and gives contradictory readings.

Expected (measured 2026-12-12): pins 1/3 ≈4.95 V, pins 2/4 ≈12.2 V, pin 5 (KEYS) ≈2.6 V, pin 6 (DATA) ≈4.5 V, pin 7 (STB) ≈0 V, pin 8 (CLK) ≈4.9 V, pin 9 = GND. Signal pins show averages.

## 5. KEYS direction (who drives which line)

1. Spa off. Unplug the **panel** from the Y cable; the analyzer stays on the tap (controller side).
2. Spa on, capture 4 s:

```bash
python3 tools/keys_messung.py direction --seconds 4
```

or manually:

```bash
sigrok-cli -d fx2lafw --config samplerate=8m --channels D4,D5,D6,D7 --time 4000 -o no_panel.sr
```

Expected: CLK, STB and DATA keep running (controller drives them); KEYS stays constantly high with 0 transitions (the panel drives it). Without the panel the controller sends the text " 21A".

3. Spa off, plug the panel back in.

## 6. Key positions

```bash
python3 tools/sundance_client.py --live
```

- `watch 30` – press a key; it shows `key … pressed` with the position or learned name.
- `learnkey jets1` – press Jets 1 twice; the position is stored.

Expected positions: 5 Blower, 6 Jets 1, 7 Jets 2, 8 Select, 9 Display, 10 Cycle, 11 Mode, 12 Cooler, 13 Invert, 14 Warmer. Light and Light Mode give nothing on this bus (they go via the Mini-DIN cable).

## 7. Symbol bits

All in the live client. Do not do this around 12:00 (daily purge cycle switches pumps). If the LCD is fogged from inside, wait until the symbols are readable again – except for guided parts where the key sequence defines the state.

| Symbol(s) | Command | Notes |
|---|---|---|
| pump1, pump2, blower | `watchbits 60`, then press Jets 1 / Jets 2 / Blower several times | two bits flip together per function |
| heater, set_temp | `learnsymbol heater`, `learnsymbol set_temp` | heater: wait for the heater to switch; set_temp: press WARMER once (shows setpoint) |
| mode_standard | `wizard mode` | MODE twice; restored |
| cycle_set, clock, duration | `wizard filtermenu` | nothing is changed as long as you don't press WARMER/COOLER |
| set_time, am, pm | `wizard clock` | AM/PM part is optional and restores the hour |
| lock | `wizard lock` | locks and unlocks again |
| filter | `wizard filter` | changes the filter reminder (see [learning_programs.md](learning_programs.md)) |
| sanitizer | `watchbits` / `tools/bootlog.py` while the sanitizer switches; compare with the visible symbols | bit 2.1 |
| celsius | `learnsymbol celsius`: OFF = clock view (DISPLAY), ON = temperature view | bit 3.2 |

The learned values are saved to `sundance_profile.json`. Compare with section 3.6 of [protocol.md](protocol.md).

## 8. Boot sequence and long-term logging

```bash
python3 tools/bootlog.py --minutes 30
```

Then switch the spa off and on at the breaker. The log (`recordings/boot/boot_*.log`) shows bus silent/active, the display texts (" 2.1A", "40.0C" counting down to the water temperature) and symbol-bit changes. Type a note + Enter to add a marker (e.g. "pump started").

For `cycle_running`, let it run overnight (laptop on power, sleep disabled), e.g. `--minutes 720`, and look for a bit change at the programmed filter-cycle start.

## 9. Key-bit timing (for later injection)

From the 24 MHz capture in the repository:

```bash
python3 tools/keys_messung.py analyze recordings/swap2.zip
```

Live at 24 MHz (press a key during the capture when prompted):

```bash
python3 tools/keys_messung.py timing --rate 24m --seconds 4
```

Expected: DATA and KEYS change 0.1–0.4 µs after the rising CLK edge ("after last rising CLK edge"); key bit n is present from rising edge n−1 until shortly after edge n ("Key bit position … high from −790 ns to +250 ns").

## 10. Replaying the captures in this repository

| Folder | Channel mapping |
|---|---|
| `recordings/` | default (`clk=D7,strobe=D6,data=D5,keys=D4`) |
| `recordings/messung_keys/` | `--channels clk=D6,strobe=D5,data=D4,keys=D7` (wires were plugged differently that day) |
| `recordings/boot/` | text logs, no channels |

```bash
python3 tools/sundance_client.py --file recordings/12-00_8-00.zip
python3 tools/sundance_client.py --file recordings/messung_keys/taste_display_20261212-162505.sr \
  --channels clk=D6,strobe=D5,data=D4,keys=D7
```
