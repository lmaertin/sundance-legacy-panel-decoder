# Sundance 880 (pre-2016) – control panel protocol

State of the reverse engineering work, derived from logic analyzer recordings. This is not an official protocol description; nothing here is confirmed by the manufacturer.

**How to read this:** statements are marked with a confidence level.

| Level | Meaning |
|---|---|
| **measured** | shown directly by the recordings (several recordings, reproducible) |
| **plausible** | fits all data, but not proven |
| **open** | only a candidate, or not investigated yet |

The reference image (`panel_reference.png`, panel with keys and LCD symbols) comes from the annotation UI of the *sundance-capture-cockpit* project.

![Panel reference](panel_reference.png)

## 1. Data basis

| Recording | Sample rate | Content |
|---|---|---|
| `12-00_8-00` | 8 MHz | display 12:00, two key presses |
| `29_9_12-45` | 8 MHz | display 29.9C and 12:45, four key presses |
| `F1L_U_CirC` | 8 MHz | display F1L, U, CirC, six key presses |
| `swap2` | 24 MHz | display 29.1C, normal and rotated, six key presses |
| live 2026-12-06 (fx2lafw, client `watch`) | 8 MHz | display 34.9C, five presses on position 12, display 35.0C → 34.0C → 33.0C → 32.0C → 31.0C |
| `light_test.sr` (live 2026-12-06, 60 s) | 8 MHz | display 34.8C/34.7C, no key press (nobody at the panel); evidence for the glyph-7 variant and D4/D5 consistency (0 mismatches in 7461 frames) |
| live sessions 2026-12-06 (client `learnkey`, `learnsymbol`, `watchbits`) | 8 MHz | keys 5–14, symbols see 3.6; values in `sundance_profile.json`, backup `docs/profile_2026-12-06.json` |

Sample rate at least 8 MHz (clock is 1 MHz).

## 2. Bus and frame

### 2.1 Lines

| Channel | Name | Idle level | Function | Level |
|---|---|---|---|---|
| D7 | CLK | high | shift clock, 1 MHz, data valid on the rising edge | measured |
| D6 | STB | low | strobe/latch, 84 µs long, every 8.03 to 8.05 ms (approx. 124 Hz) | measured |
| D5 | DATA | high | display data towards the panel | measured (direction plausible) |
| D4 | KEYS | low | key state, then the display data of the previous frame | measured |

```mermaid
flowchart LR
    Ctrl["Spa controller"]
    Panel["Control panel<br/>keys + LCD"]
    Ctrl -- "CLK D7, 1 MHz" --> Panel
    Ctrl -- "STB D6, latch" --> Panel
    Ctrl -- "DATA D5, display" --> Panel
    Panel -- "KEYS D4, keys" --> Ctrl
```

How to connect the analyzer to the J7 ribbon cable: see [wiring.md](wiring.md).

The arrow directions are plausible, not measured. Only the fact that D4 and D5 look different is measured.

### 2.2 One frame: 96 clocks

Every frame is exactly 96 clocks long (in all 8 MHz and 24 MHz recordings, without exception). The clocks come in 12 groups of 8 (i.e. 12 bytes), with a gap of approx. 21 µs between bytes.

```mermaid
flowchart LR
    S1["STB pulse<br/>84 µs"] --> G1["approx. 8 µs"]
    G1 --> K["key bytes K0 K1<br/>16 clocks"]
    K --> P["gap<br/>approx. 7.66 ms"]
    P --> D["display bytes D0 to D9<br/>80 clocks"]
    D --> G2["approx. 4 µs"]
    G2 --> S2["next STB pulse"]
```

- The first 16 clocks after the strobe carry the keys (on D4). D5 sends `FF FF` meanwhile.
- After the long gap, 80 clocks of display data follow (on D5), MSB first.
- The next strobe ends the frame. It probably latches the display data.

### 2.3 D4 is D5 delayed by one frame

In the 80-bit part, D4(frame k+1) = D5(frame k). This holds in 979 of 980, 1916 of 1917, 2177 of 2178 and 1034 of 1035 frames (level: measured).

This fits a **96-bit shift register chain in the panel** (level: plausible, not proven):

```mermaid
flowchart LR
    DATA["DATA D5"] --> Disp["80-bit display<br/>output register<br/>latched by STB"]
    Disp --> Keys["16-bit keys<br/>input register<br/>loaded by STB"]
    Keys --> RET["KEYS D4<br/>serial return"]
```

On the strobe the keys are loaded in parallel and therefore appear as the first 16 bits on D4. After that the old 80 display bits that D5 sent in the previous frame shift out.

## 3. Part A: display

### 3.1 Layout of the 10 display bytes

Bytes are counted 0 to 9 in transmission order; bit 0 is the least significant bit. After the polarity correction (3.2), **0 = lit**.

```mermaid
flowchart TB
    subgraph Symbols["Bytes 0 to 5: symbols and LEDs (48 bits)"]
        direction LR
        B0["Byte 0"] --- B1["Byte 1"] --- B2["Byte 2"] --- B3["Byte 3"] --- B4["Byte 4"] --- B5["Byte 5"]
    end
    subgraph Digits["Bytes 6 to 9: 7-segment digits (32 bits)"]
        direction LR
        B9["Byte 9<br/>left digit"] --- B8["Byte 8"] --- B7["Byte 7"] --- B6["Byte 6<br/>right digit"]
    end
    Symbols --> Digits
```

The reference image shows this LCD content (all of it has to fit into 48 bits):

| Area in the image | Symbols |
|---|---|
| top | Lock, Heat, Sanitizer, Adjust Filter Cycle, clock (Filter Cycle Start Time), bar (Filter Cycle Duration) |
| left | hand (Set Temperature), hourglass (Filter Cycle), cylinder (Filter Cycle Number, a single digit according to the image's input field) |
| right | AM, PM, STANDARD (Economy) |
| bottom | Air Jet, Jets 1, Jets 2 |
| center | 4 digits, decimal point or colon |

Which bit belongs to which symbol is partly **open**. See 3.5 and 3.6.

### 3.2 Two polarities

Frames mostly alternate between two polarities: one normal, one bitwise inverted. Occasionally two frames of the same polarity follow each other. One exception: byte 5, bits 5 and 6 are 1 in **both** polarities (level: measured).

The alternation looks like DC-free LCD driving (level: plausible).

```mermaid
flowchart TD
    A["Raw frame, 10 bytes"] --> B{"More than 20 ones<br/>in bytes 0 to 4?"}
    B -- yes --> C["normal polarity<br/>0 = lit"]
    B -- no --> D["inverted: all bytes XOR FF<br/>byte 5 bits 5 and 6 from the raw value"]
    C --> E["normalized frame"]
    D --> E
```

### 3.3 Digits (bytes 6 to 9)

- Byte 9 is the left digit, byte 6 the right one.
- Bits 0 to 6 are segments a to g, bit 7 is the dot.
- Active low: 0 means segment on (level: measured; 29.9C, 12:45, 12:00, F1L, U, CirC recognized).

| Char | Value | Char | Value | Char | Value |
|---|---|---|---|---|---|
| 0 | `C0` | 6 | `82` | C | `C6` |
| 1 | `F9` | 7 | `F8` | F | `8E` |
| 2 | `A4` | 8 | `80` | L | `C7` |
| 3 | `B0` | 9 | `90` | U | `C1` |
| 4 | `99` | blank | `FF` | r | `AF` |
| 5 | `92` | | | i | `FB` |

Dots (bit 7; level: measured, interpretation plausible):

- The dot in byte 8 is the decimal point in `29.9C` and the blinking colon in the time display. In the recordings it also flickers in phases where nothing else changes.
- In the time displays the dot in byte 6 is lit as well (`40` instead of `C0`).

**Clock mode (decimal points):** dot 2 sits between digits 2 and 3 (byte 8 bit 7), dot 4 after digit 4 (byte 6 bit 7).

| Display | Dot 2 | Dot 4 |
|---|---|---|
| 12:00 (12-00_8-00) | off | on (100 %) |
| 8:00 (12-00_8-00) | on | on (100 %) |
| 12:45 (29_9_12-45) | off | on (99 %) |
| 4:03, panel shows "am" (live) | on | on |
| temperatures (29.9C, 29.1C, 34.8C …) | on (decimal point, flickers to approx. 80 % in live recordings) | never |

- **Dot 4 on = clock mode** (measured, 4 cases). Client and decoder then show `HH:MM`.
- **Dot 2 in clock mode:** on at 4:03 am and 8:00, off at 12:00 and 12:45. Meaning open. The guess "AM" is rather disproved, because `learnsymbol am` found AM candidates in bytes 0–5 (see 3.6); client and decoder no longer show dot 2 in clock mode. To confirm: read a PM time (dot 2 should be off), or `learnsymbol am` (measures bytes 0–5 only): if it finds a bit there, AM is a symbol of its own and dot 2 is something else. According to the owner, "START" is always shown below the time, and AM/PM share one spot. When switching, dot 2 changes approx. 30 ms before the digits.

**Glyph variant 7 (measured):** this panel draws the 7 with segments a, b, c **and f** (byte value `0x58`, normalized), not just a, b, c. Shown by `light_test.sr` (27 s stable, display 34.7C) and live (display 27.0C, the client showed `2?.0C`). Client and decoder know both variants.

### 3.4 Rotated display (Invert key)

The panel's Invert key (image: "A⇅V") rotates the 4-digit display. This is done in the data stream itself, not in the panel (level: measured, swap2):

- The digit order is reversed.
- Each glyph is rotated by 180°: segment a↔d, b↔e, c↔f, g stays.
- The dot stays in the same byte.

Example `29.1C`:

| Byte | normal | rotated |
|---|---|---|
| 9 | `A4` = 2 | `F0` = rotated C |
| 8 | `10` = 9. | `CF` or `4F` = rotated 1 |
| 7 | `F9` = 1 | `82` = rotated 9 |
| 6 | `C6` = C | `A4` = 2 (unchanged) |

```mermaid
flowchart LR
    T["Text 29.1C"] --> N["normal:<br/>bytes 9, 8, 7, 6"]
    T --> R["rotated:<br/>bytes 6 to 9<br/>each digit by 180°"]
```

### 3.5 Symbols (bytes 0 to 5): observations

Notation `byte.bit`, all values from normalized frames. "lit" means constantly 0 during the whole phase of the recording.

| Recording | Display | lit | blinking |
|---|---|---|---|
| 12-00_8-00 | 12:00 | 0.7, 2.2, 3.3 | |
| 12-00_8-00 | 8:00 | 2.2, 3.4 | |
| 29_9_12-45 | 29.9C | 3.2, 5.2 | |
| 29_9_12-45 | 12:45 | 0.6, 1.3, 5.2 | |
| F1L_U_CirC | F1L | 2.2 | 4.7 |
| F1L_U_CirC | U | 2.2 | |
| F1L_U_CirC | CirC | 2.2, 4.7 | |
| swap2 | 29.1C, normal and rotated | 2.2, 3.2 | |

What can be derived from this:

- **3.2 ↔ temperature display** (plausible): lit in both temperature sessions (29.9C, 29.1C), never with time or menu. Image candidate: hand (Set Temperature).
- **4.7 ↔ filter cycle menu** (open): off at `U`, on at `CirC`, blinking at `F1L`.
- **3.4 ↔ 8:00 display** (open): a single observation. Image candidate: clock (Filter Cycle Start Time).
- **Hardware context (owner):** built 2014. Two cables leave the panel: a ribbon cable to the spa controller (= this bus) and a mini-DIN cable to the LED controller "DCU" (light commands). The SunSmart box is inserted between both cables, so it also sat on this bus; its toggle commands for pumps/blower/temperature probably correspond to key presses at positions 5, 6, 7, 12, 14 (plausible, see `sunsmart_app.md`).
- **12:00 ↔ 8:00 = filter cycle start time ↔ duration?** (plausible): the SunSmart app's defaults are exactly start 12:00 and duration 8 h (`sunsmart_app.md`). Then 3.3 and 3.4 would be the symbols for start time and duration.
- **Time display:** the two sessions show different bits (12:00: 0.7 and 3.3, 12:45: 0.6 and 1.3). Possible explanation: AM/PM and device state. More recordings needed.
- **2.2 and 5.2** differ per session and fit device states (pump, heater, circulation), not display modes.

**Live experiments 2026-12-06 (`learnsymbol`, one attempt each):** when switching on, **two** bits change each time; on the panel only one change is visible (owner).

| Function | Bits changed | Level |
|---|---|---|
| Jets 1 | 1.0 and 2.4 | measured (`watchbits`: 8 presses, both bits every time) |
| Jets 2 | 1.1 and 2.6 | measured (`watchbits`: 5 of 6 presses, both bits every time) |
| Blower | 2.3 and 3.6 | measured (`watchbits`: 6 presses, both bits every time) |

`watchbits` (60 s, live): each press only toggles the function (two states, no levels observed). Both bits of a pair always flip together, in the same frame or at most one frame (8 ms) apart, about 0.1 to 0.2 s after the key press (including approx. 0.1 s debouncing in `watchbits`). The last Jets 2 press (58.4 s) showed no bit change; cause open (maybe end of the measurement window or truncated output).

The second bit is probably not a relay: the display bits run from the controller to the panel, relays sit in the controller. Levels (low/high) are ruled out, at least for this spa. Remaining options (open): a symbol made of two LCD segments, or symbol plus key LED. Notably Jets 1/2 use neighboring bits 1.0/1.1 and 2.4/2.6. For state detection, both bits together as one symbol are enough.

For mapping each individual symbol there are cleaner experiments (section 5): switch exactly one function on and off and evaluate the difference.

### 3.6 Learned symbols (as of 2026-12-06)

Learned live with `learnsymbol` (OFF/ON measurement of 2 s each, only bytes 0–5 evaluated). Notation `byte.bit`, "ON at 0" = active low like the digits. Values in `sundance_profile.json`.

| Symbol | Bits (value when ON) | Level | Note |
|---|---|---|---|
| heater (Heat) | 5.1 (0) | measured (1 measurement) | fits "5.2 and 2.2 change with device state" from the old recordings only partly; 5.1 is new |
| set_temp (Set Temperature) | 3.0 (0) | measured (1 measurement) | |
| pump1 (Jets 1) | 1.0 + 2.4 (0, 0) | measured (`watchbits`, 8 presses) | both bits always together |
| pump2 (Jets 2) | 1.1 + 2.6 (0, 0) | measured (`watchbits`, 5 presses) | both bits always together |
| blower (Air Jet) | 2.3 + 3.6 (0, 0) | measured (`watchbits`, 6 presses) | both bits always together |
| am (AM) | 0.7 (0) + 1.3 (0) + 3.2 (1) | **uncertain** | measured temperature → time (4:03 am). 3.2 goes OFF here: that is probably the temperature symbol (lit in all temperature recordings, see 3.5), not AM. So AM is 0.7 or 1.3 (or both). Old recordings: 12:00 with 0.7, 12:45 with 1.3 and 0.6. The display was fogged up on the inside during the measurement. |

Symbol experiments stopped on 2026-12-06: the display was fogged up on the inside and the symbols could no longer be read reliably.

Not learned yet: lock, sanitizer, cycle_set, cycle_running, clock (text START, always visible below the time according to the owner), duration, set_time, filter, pm, mode_standard.

## 4. Part B: key events

### 4.1 What a key press looks like

The first 16 bits on D4 are the key state. At rest all are 0; during a press **exactly one bit** is 1 (level: measured).

- The bit number is the **position** (0 to 15, in clock order, MSB first).
- A press lasts 22 to 28 frames (approx. 0.2 s).
- Positions 5 to 14 are used (K0 bits 2 to 0, K1 bits 7 to 1).

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Pressed : frame with bit at position n = 1
    Pressed --> Pressed : frames with the same bit (approx. 22 to 28)
    Pressed --> Idle : frame without key bit
```

```mermaid
sequenceDiagram
    participant U as User
    participant P as Panel
    participant C as Controller
    U->>P: press key
    P->>C: KEYS bit at position n = 1 (approx. 0.2 s)
    C->>P: new display bytes (visible after approx. 40 to 70 ms)
    U->>P: release key
    P->>C: all KEYS bits 0
```

### 4.2 Positions and their effect

| Position | Bit | Observed effect | Key | Level |
|---|---|---|---|---|
| 5 | K0 `0x04` | – | Blower | measured (learnkey live, key named by the owner) |
| 6 | K0 `0x02` | – | Jets 1 | measured (learnkey live, key named by the owner) |
| 7 | K0 `0x01` | – | Jets 2 | measured (learnkey live, key named by the owner) |
| 8 | K1 `0x80` | toggles between time 12:00 and 8:00 | Select | measured (learnkey live, key named by the owner) |
| 9 | K1 `0x40` | toggles between temperature (29.9C) and time (12:45) | Display | measured (learnkey live, key named by the owner) |
| 10 | K1 `0x20` | cycles F1L, U, CirC, F1L and so on | Cycle | measured (learnkey live, key named by the owner) |
| 11 | K1 `0x10` | (display not logged) | Mode | measured (learnkey live, key named by the owner) |
| 12 | K1 `0x08` | first press: display 34.9C → 35.0C; each further press: −1.0 (34.0C, 33.0C, 32.0C, 31.0C) | Cooler | measured (behavior) + confirmed by the owner |
| 13 | K1 `0x04` | flips the display (digits rotated) and back | Invert | measured (behavior) |
| 14 | K1 `0x02` | (display not logged) | Warmer | measured (learnkey live, key named by the owner) |

Position 13 is the Invert key because it behaves exactly like that (swap2). Positions 5 to 11 and 14 were learned live with `learnkey` on 2026-12-06: key named, pressed twice, both presses at the same position. So 10 of the 12 keys are mapped.

Positions 0 to 4 and 15 are never used. Light and Light Mode cause no change at all on this bus (no key bit, no display change); they go over the second cable to the LED controller. According to the image, the panel has twelve keys:

| Group | Keys |
|---|---|
| bottom | Light, Light Mode, Blower, Jets 1, Jets 2, Invert |
| left | Warmer (up), Cooler (down) |
| right | Select, Cycle, Mode, Display |

### 4.3 Observed display changes caused by keys

```mermaid
stateDiagram-v2
    direction LR
    state "12:00 (time)" as Z12
    state "8:00" as Z8
    state "29.9C (temperature)" as T
    state "12:45 (time)" as Z45
    Z12 --> Z8 : pos 8
    Z8 --> Z12 : pos 8
    T --> Z45 : pos 9
    Z45 --> T : pos 9
```

```mermaid
stateDiagram-v2
    direction LR
    state "F1L" as F
    state "U" as U
    state "CirC" as C
    F --> U : pos 10
    U --> C : pos 10
    C --> F : pos 10
```

```mermaid
stateDiagram-v2
    direction LR
    state "29.1C normal" as N
    state "29.1C rotated" as R
    N --> R : pos 13 (Invert)
    R --> N : pos 13 (Invert)
```

## 5. Processing and tools

```mermaid
flowchart TD
    Raw["Raw samples, 8 MHz or more<br/>CLK, STB, DATA, KEYS"] --> Fr["Frames: 96 clocks between two STB edges<br/>sampled on the rising CLK edge"]
    Fr --> K["first 16 bits of D4: key position"]
    Fr --> Dp["bits 16 to 95 of D5: 10 display bytes"]
    Dp --> Pol["normalize polarity"]
    Pol --> Dg["bytes 6 to 9: digits, un-rotate if needed"]
    Pol --> Sy["bytes 0 to 5: symbol bits"]
    K --> Ev["key event with position"]
    Dg --> Out["display text"]
    Sy --> Out
    Ev --> Out
```

- **sigrok decoder** `sundance_panel`: decodes frames, keys and text in PulseView and `sigrok-cli`. Tested with sigrok-cli 0.7.2 against all recordings (2026-12-06): 12-00_8-00 → `12:00`/` 8:00` (key 8), 29_9_12-45 → `29.9C`/`12:45` (key 9), F1L_U_CirC → `F1L`/`U`/`CirC` (key 10), swap2 → `29.1C`/`291.C` (key 13). Not tried in PulseView yet.
- **Interactive client** (`tools/sundance_client.py`): learns keys (`learnkey`) and LCD symbols (`learnsymbol`) and stores them as a profile JSON. See `client.md`.

### How to resolve the open points

```mermaid
flowchart TD
    A["Pick one function"] --> B["Record OFF state, approx. 2 s"]
    B --> C["Switch to ON state, approx. 2 s"]
    C --> D{"Exactly one bit<br/>changes clearly?"}
    D -- yes --> E["Assign the bit to the symbol"]
    D -- no --> F["Repeat with only one change"]
    F --> A
```

This procedure applies to symbols (e.g. Jets 1, Heat, Lock). For keys one press per key is enough: read the position, name it.

## 6. Open points

| Topic | Status |
|---|---|
| Light keys | 2026-12-06: no key bit detected with `learnkey light` (1 attempt). The raw recording `light_test.sr` (60 s) contains no key press at all, so it says nothing about this. The light commands go over a separate mini-DIN cable from the panel to the LED controller "DCU"; everything else goes over the ribbon cable to the spa controller (owner). The SunSmart box also connects to the DCU cable (yellow connector, per the SunSmart installation guide 6530-516 Rev A). Spa built 2014 |
| Mini-DIN line to the DCU | pinout, signal type (UART?) open; measure the voltage before connecting the analyzer (max. approx. 5 V) |
| Meaning of bytes 0 to 5 (symbols) | 6 symbols learned (3.6); AM uncertain (0.7/1.3, 3.2 = temperature?); 10 more open, the display has to dry first |
| Second bit for Jets/Blower | second LCD segment or key LED, open |
| Dot 2 in clock mode | meaning open (on at 4:03 and 8:00, off at 12:00 and 12:45) |
| Role of byte 5, bits 5 and 6 | constantly 1 in both polarities, unknown |
| Sending to the panel or controller | not investigated and not built, passive listening only |

If own frames are ever injected, heater, pumps and ozone generator could be driven. Do not bypass the controller's overheat protection. The controller carries mains voltage; only work on the low-voltage lines to the panel.
