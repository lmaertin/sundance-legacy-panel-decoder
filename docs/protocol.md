# Sundance 880 (pre-2016) – control panel protocol

State of the reverse-engineering work, derived from logic-analyzer captures of a Sundance 880 series spa built in 2014. This is not an official protocol; nothing here is confirmed by the manufacturer. This is a hobby project, not affiliated with Sundance Spas.

**Method:** the bus is not encrypted, and nothing was decrypted or read out of the controller's firmware. Everything below was derived from raw samples: frames were cut at the strobe, and then single panel keys were pressed and single display symbols switched on and off (with key sequences from the owner's manual) while the changing bits were recorded. The interactive client ([client.md](client.md)) does this learning step by step.

**How to read this:** every statement carries a confidence level.

| Level | Meaning |
|---|---|
| **measured** | shown directly by captures (several captures, reproducible) |
| **plausible** | consistent with all data, but not proven |
| **open** | candidate only, or not investigated yet |

The panel reference image ([panel_reference.png](panel_reference.png)) comes from the annotation UI of [sundance-capture-cockpit](https://github.com/lmaertin/sundance-capture-cockpit).

## 1. Data basis

| Capture | Sample rate | Content |
|---|---|---|
| `recordings/12-00_8-00.zip` | 8 MHz | display 12:00, two key presses |
| `recordings/29_9_12-45.zip` | 8 MHz | display 29.9C and 12:45, four key presses |
| `recordings/F1L_U_CirC.zip` | 8 MHz | display F1L, U, CirC, six key presses |
| `recordings/swap2.zip` | 24 MHz | display 29.1C, normal and rotated, six key presses |
| `recordings/light_test.sr` | 8 MHz | 60 s idle, 34.8C/34.7C, no key press |
| `recordings/messung_keys/*.sr` | 8 MHz | panel unplugged (KEYS direction), DISPLAY key test (2026-12-12; different channel mapping, see [reproducing_measurements.md](reproducing_measurements.md)) |
| `recordings/boot/*.log` | 8 MHz | text logs of power cycles, key presses and symbol-bit changes (2026-12-12) |
| live sessions 2026-12-06 and 2026-12-12 | 8 MHz | keys 5–14 and all symbols in section 3.6, learned with the client; values in `sundance_profile.json` |

Sample at 8 MHz or more (bus clock is 1 MHz).

## 2. Bus and frame

### 2.1 Signals on the 10-pin ribbon cable (J7 on the controller)

All voltages measured 2026-12-12 with a multimeter against pin 10, spa running.

| J7 pin | Signal | Idle | Function | Voltage | Level |
|---|---|---|---|---|---|
| 1, 3 | +5 V | | supply | 4.95 V | measured |
| 2, 4 | +12 V | | supply | 12.2 V | measured |
| 5 | KEYS | low | key state, then the previous frame's display data | 2.6–2.7 V (average) | measured |
| 6 | DATA | high | display data to the panel | 4.52 V (average) | measured |
| 7 | STB | low | strobe/latch, 84 µs, every 8.03–8.05 ms (≈124 Hz) | ≈0 V | measured |
| 8 | CLK | high | shift clock, 1 MHz, data valid on the rising edge | 4.89 V (average) | measured |
| 9, 10 | GND | | ground | | measured |

> [!WARNING]
> Pins 2 and 4 carry 12 V. Cheap 8-channel logic analyzers accept about 5 V. Never plug such an analyzer 1:1 onto the ribbon cable; connect single wires to pins 5–8 and 10 only.

In the sigrok channel names used throughout this repository: CLK = D7, STB = D6, DATA = D5, KEYS = D4 (analyzer inputs CH8, CH7, CH6, CH5; CHn = D(n−1)).

```mermaid
flowchart LR
    Ctrl["Spa controller"]
    Panel["Control panel<br/>keys + LCD"]
    Ctrl -- "CLK, 1 MHz" --> Panel
    Ctrl -- "STB, latch" --> Panel
    Ctrl -- "DATA, display" --> Panel
    Panel -- "KEYS, key bits" --> Ctrl
```

Directions measured on 2026-12-12 with the panel unplugged and the analyzer on the controller side. CLK, STB and DATA kept running, so they come from the controller. KEYS stayed constantly high (0 transitions in 4 s; pull-up in the controller, plausible), so the panel drives it. Without a panel the controller shows the text " 21A" (meaning open). Capture: `recordings/messung_keys/richtung_panel_ab_20261212-162227.sr`.

### 2.2 One frame: 96 clocks

Every frame is exactly 96 clocks long (no exception in any 8 MHz or 24 MHz capture). The clocks come in 12 groups of 8 (12 bytes), with about 21 µs between bytes.

```mermaid
flowchart LR
    S1["STB pulse<br/>84 µs"] --> G1["≈8 µs"]
    G1 --> K["key bytes K0 K1<br/>16 clocks"]
    K --> P["pause<br/>≈7.66 ms"]
    P --> D["display bytes D0 to D9<br/>80 clocks"]
    D --> G2["≈4 µs"]
    G2 --> S2["next STB pulse"]
```

- The first 16 clocks after the strobe carry the keys (on KEYS). DATA sends `FF FF` meanwhile.
- After the long pause come 80 clocks of display data (on DATA), MSB first.
- The next strobe ends the frame and probably latches the display data.

### 2.3 KEYS echoes DATA one frame later

In the 80-bit part, KEYS(frame k+1) = DATA(frame k). This holds in 979 of 980, 1916 of 1917, 2177 of 2178 and 1034 of 1035 frames (measured).

This fits a **96-bit shift-register chain in the panel** (plausible):

```mermaid
flowchart LR
    DATA["DATA"] --> Disp["80-bit display<br/>output register<br/>latched by STB"]
    Disp --> Keys["16-bit keys<br/>input register<br/>loaded by STB"]
    Keys --> RET["KEYS<br/>serial return"]
```

On the strobe the keys are loaded in parallel and therefore come out first on KEYS. Then the 80 display bits that DATA sent in the previous frame shift out.

**Exception at the installed bridge (measured 2026-12-19):** with the adapter board in place (analyzer on J3 and the Pico, over 28 000 frames), KEYS in the 80-bit part is **not** a copy of DATA. Instead two patterns alternate: all 80 bits 0, and three single 1-bits at display bits 47, 54 and 57 or 58. The alternation matches the polarity inversion of the display data (plausible). The key bits themselves arrive correctly. Why the earlier captures on the Y cable showed the echo is open. Decoders must therefore not rely on the echo; the bridge firmware does not use it.

## 3. Display

### 3.1 Layout of the 10 display bytes

Bytes are numbered 0 to 9 in transmission order; bit 0 is the least significant bit. After polarity correction (3.2), **0 = lit**.

```mermaid
flowchart TB
    subgraph Symbols["Bytes 0 to 5: symbols (48 bits)"]
        direction LR
        B0["Byte 0"] --- B1["Byte 1"] --- B2["Byte 2"] --- B3["Byte 3"] --- B4["Byte 4"] --- B5["Byte 5"]
    end
    subgraph Digits["Bytes 6 to 9: 7-segment digits (32 bits)"]
        direction LR
        B9["Byte 9<br/>left digit"] --- B8["Byte 8"] --- B7["Byte 7"] --- B6["Byte 6<br/>right digit"]
    end
    Symbols --> Digits
```

### 3.2 Two polarities

Frames usually alternate between normal and bitwise inverted polarity; occasionally two frames of the same polarity follow each other. Exception: byte 5, bits 5 and 6 are 1 in **both** polarities (measured). The alternation looks like DC-free LCD drive (plausible).

```mermaid
flowchart TD
    A["raw frame, 10 bytes"] --> B{"more than 20 ones<br/>in bytes 0 to 4?"}
    B -- yes --> C["normal polarity<br/>0 = lit"]
    B -- no --> D["inverted: all bytes XOR FF<br/>byte 5 bits 5 and 6 taken from the raw value"]
    C --> E["normalized frame"]
    D --> E
```

### 3.3 Digits (bytes 6 to 9)

- Byte 9 is the leftmost digit, byte 6 the rightmost.
- Bits 0 to 6 are segments a to g, bit 7 is the dot.
- Active low: 0 = segment on (measured; 29.9C, 12:45, 12:00, F1L, U, CirC decoded correctly).

| Char | Value | Char | Value | Char | Value |
|---|---|---|---|---|---|
| 0 | `C0` | 6 | `82` | C | `C6` |
| 1 | `F9` | 7 | `F8` or `D8` | F | `8E` |
| 2 | `A4` | 8 | `80` | L | `C7` |
| 3 | `B0` | 9 | `90` | U | `C1` |
| 4 | `99` | blank | `FF` | r | `AF` |
| 5 | `92` | | | i | `FB` |

**Glyph variant 7 (measured):** this panel draws 7 with segments a, b, c **and f** (`D8` with the dot off). Client and decoder accept both variants.

**Dots (bit 7):**

- The dot in byte 8 is the decimal point in `29.9C`.
- **The decimal point is missing in about 20 % of frames** (measured 2026-12-12: 393 × `31.5C`, 103 × `315C` in one capture, independent of polarity, irregular gaps every 4–5 frames). Probably invisible on the slow LCD. Decoders must take the variant with the dot from several frames; the client and `bootlog.py` do this, the sigrok decoder does not yet.
- **Dot after digit 4 (byte 6 bit 7) on = clock mode** (measured, 4 cases). Client and decoder then show `HH:MM`.
- Dot 2 (byte 8 bit 7) in clock mode: on at 4:03 am and 8:00, off at 12:00 and 12:45. Meaning open; it is **not** AM (AM/PM have their own symbol bits, 3.6).

### 3.4 Rotated display (Invert key)

The panel's Invert key rotates the 4-digit display. This is done in the data stream, not in the panel (measured, `swap2`):

- the digit order is reversed;
- each glyph is rotated by 180°: segments a↔d, b↔e, c↔f, g stays;
- the dot stays in the same byte.

Example `29.1C`:

| Byte | normal | rotated |
|---|---|---|
| 9 | `A4` = 2 | `F0` = rotated C |
| 8 | `10` = 9. | `CF` or `4F` = rotated 1 |
| 7 | `F9` = 1 | `82` = rotated 9 |
| 6 | `C6` = C | `A4` = 2 (same glyph) |

### 3.5 Boot sequence (measured 2026-12-12, `tools/bootlog.py`)

1. Power on: about 0.5 s of noise, then the bus starts.
2. The display shows " 2.1A" for about 2 s (the same text the controller sends with no panel attached; probably a version or start message, plausible).
3. "40.0C", then counting down in 0.5 s steps (36.9, 33.8 …) to the water temperature (self-test or sensor settling, plausible).
4. The circulation pump and the sanitizer (UV) start immediately after boot (user observation; sanitizer bit active from the first frame).

### 3.6 Symbol bits (bytes 0 to 5)

Learned live with the client (`learnsymbol`, `watchbits`, `wizard`). Notation `byte.bit`, value when the symbol is ON in brackets. Almost all symbols are active low, like the digits. Stored in `sundance_profile.json`.

| Symbol | Bits (value when ON) | Level | How it was learned |
|---|---|---|---|
| heater | 5.1 (0) | measured | `learnsymbol` |
| set_temp (setpoint shown) | 3.0 (0) | measured | `learnsymbol` |
| pump1 (Jets 1) | 1.0 + 2.4 (0, 0) | measured | `watchbits`, 8 presses, both bits flip together |
| pump2 (Jets 2) | 1.1 + 2.6 (0, 0) | measured | `watchbits`, 5 presses, both bits flip together |
| blower | 2.3 + 3.6 (0, 0) | measured | `watchbits`, 6 presses, both bits flip together |
| am | 0.7 (0) | measured | hour setting 11 ↔ 12 |
| pm | 0.6 (0) | measured | hour setting 11 ↔ 12 |
| set_time (time setting) | 1.2 (0) | measured | DISPLAY, MODE, DISPLAY |
| lock | 5.0 (0) | measured | DISPLAY, MODE, WARMER; exactly one bit changes |
| cycle_set ("ADJUST Circ") | 4.7 (0) | measured | filter-cycle menu, only in the ADJUST step |
| clock ("START", start time) | 3.3 (0) | measured | filter-cycle menu, only in the START step |
| duration | 3.4 (0) | measured | filter-cycle menu, only in the duration step |
| celsius (°C) | 3.2 (0) | measured | lit with every temperature display, off in clock and menu views |
| mode_standard ("STANDARD") | 2.2 (0) + 5.2 (1) | measured | every MODE press swaps both bits; 5.2 is probably an Economy element (open) |
| sanitizer | 2.1 (0) | measured | three states compared with the user's list of visible symbols |
| filter (filter reminder) | 1.4 + 3.7 (0, blinking) | measured | filter reminder set to 0 |
| cycle_running | – | open | appears only during a filter cycle; log passively |

Notes:

- **The circulation pump has no LCD symbol and is not visible on the bus** (measured 2026-12-12): starting it with SELECT changes no symbol bit, and the sanitizer was off at the time. The sanitizer is therefore no indirect pump indicator.
- Jets 1, Jets 2 and Blower each switch **two** bits, while only one change is visible on the panel. A relay is unlikely (display bits go to the panel). Candidates: symbol made of two LCD segments, or symbol plus key LED (open).
- Bit 1.3 is on in the clock view (open; perhaps the colon or "START" text).
- In the Economy menu the steps are shifted (CYCLE shows cycle 1 directly); bits 4.2/4.1 might be the cycle number (open).
- First attempt (2026-12-12) stored sanitizer as 5.2 + 2.2. That was wrong: the mode had changed at the same moment. Corrected the same day.

## 4. Keys

### 4.1 What a key press looks like

The first 16 bits on KEYS are the key state. At rest everything is 0; while a key is held **exactly one bit** is 1 (measured).

- The bit number is the **position** (0 to 15, in clock order, MSB first).
- A press lasts 22 to 28 frames (≈0.2 s).
- Positions 5 to 14 are used.

```mermaid
sequenceDiagram
    participant U as User
    participant P as Panel
    participant C as Controller
    U->>P: press key
    P->>C: KEYS bit at position n = 1 (≈0.2 s)
    C->>P: new display bytes (visible after ≈40–70 ms)
    U->>P: release key
    P->>C: all KEYS bits 0
```

### 4.2 Positions (all measured)

| Position | Key | Observed effect |
|---|---|---|
| 5 | Blower | toggles blower |
| 6 | Jets 1 | toggles pump 1 |
| 7 | Jets 2 | toggles pump 2 |
| 8 | Select | e.g. 12:00 ↔ 8:00 in the filter menu; starts the circulation pump |
| 9 | Display | temperature ↔ clock |
| 10 | Cycle | steps through F1L, U, CirC … |
| 11 | Mode | Standard ↔ Economy |
| 12 | Cooler | first press shows the setpoint, each further press −1.0 °C |
| 13 | Invert | rotates the display |
| 14 | Warmer | setpoint +1.0 °C |

Positions 0–4 and 15 are never used. **Light and Light Mode produce nothing on this bus**: the panel has a second cable (Mini-DIN) to the LED controller "DCU" that carries the light commands (user).

### 4.3 Timing of the key bits (measured, `swap2`, 24 MHz, 1035 frames)

Evaluated with `tools/keys_messung.py analyze` (resolution 42 ns).

| Quantity | Value |
|---|---|
| CLK period | ≈1000 ns (high 500–542 ns, low 458–500 ns) |
| STB rising → first rising CLK | ≈92 µs (84 µs STB + ≈8 µs) |
| DATA changes | 125–167 ns **after the rising** CLK edge, then stable ≥ 792 ns |
| KEYS (echo part) changes | 167–375 ns after the rising CLK edge, setup ≥ 625 ns |
| KEYS key bit (position 13, 139 frames) | high from ≈−790 ns to +250…+290 ns around the sampling edge |

Conclusion: both sides shift on the **rising** edge and the other side samples on the next rising edge. An injected key bit for position n must be present from rising edge n−1 (counted from STB, position 0 = first edge) until shortly after rising edge n. For an OR gate in the KEYS line: high from rising edge n−1, low again ≈200 ns after rising edge n.

This timing is confirmed by the bridge (measured 2026-12-19): with an OR gate in the KEYS line and the bit driven 200 ns after edge n−1 until 240 ns after edge n for 25 frames, the controller accepts Display, Invert, Warmer, Cooler and Mode like real key presses. The next key word must be ready within the ≈7.4 ms pause after the 16 key clocks, because the next strobe follows the last display clock after only 0.2–6 µs.

## 5. Processing

```mermaid
flowchart TD
    Raw["raw samples ≥ 8 MHz<br/>CLK, STB, DATA, KEYS"] --> Fr["frames: 96 clocks between two STB edges<br/>sample on rising CLK"]
    Fr --> K["first 16 bits of KEYS: key position"]
    Fr --> Dp["bits 16 to 95 of DATA: 10 display bytes"]
    Dp --> Pol["normalize polarity"]
    Pol --> Dg["bytes 6 to 9: digits, un-rotate if needed"]
    Pol --> Sy["bytes 0 to 5: symbol bits"]
    K --> Ev["key event"]
    Dg --> Out["display text"]
    Sy --> Out
    Ev --> Out
```

Tools: the sigrok decoder (`decoder/sundance_panel`), the interactive client (`tools/sundance_client.py`, [client.md](client.md)), the boot logger (`tools/bootlog.py`) and the bridge firmware (`firmware/sundance_bridge/protocol.cpp`, same decoding in C++, tested against all captures). How to repeat every measurement: [reproducing_measurements.md](reproducing_measurements.md).

## 6. Open points

| Topic | State |
|---|---|
| cycle_running | log passively until a filter cycle starts |
| second bit for Jets/Blower | second LCD segment or key LED |
| dot 2 in clock mode, bit 1.3 | meaning open |
| byte 5 bits 5 and 6 | constant 1 in both polarities |
| " 21A" without panel / " 2.1A" at boot | meaning open (version or error message?) |
| Mini-DIN cable panel → DCU (light) | pinout and signal type open; measure voltage before connecting an analyzer |
| sigrok decoder | flickering decimal point not handled yet; untested in PulseView |
| sending | done by the bridge through an OR gate in the KEYS line (section 4.3, [hardware.md](hardware.md)); only key presses, never own display frames |
| KEYS echo | present in the Y-cable captures, absent at the installed adapter (2.3); cause open |

Injected key presses make the controller switch heater, pumps and ozone generator like real presses. Never bypass the controller's overheat protection. The controller carries mains voltage; work only on the low-voltage panel cable.
