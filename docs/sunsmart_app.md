# SunSmart app (Android 1.5): what can be learned from it

Source: `SunSmart_1.5_APKPure.apk` (package `and.app.Sundance`, version 1.5), decompiled with androguard on 2026-12-06 (read only, never executed). The APK and decompiled code are not part of this repository; only this summary is.
Level of everything here: **third-party source (app code)**, not measured on our bus. It belongs to the SunSmart Wi-Fi module (Sundance installation guide 6530-516 Rev A, models from 2010 on; not included here). Our spa: built 2014.

## Architecture

```mermaid
flowchart LR
    App["SunSmart app"] -- "TUTK/Kalay P2P (libIOTCAPIs.so, servers m4/m5.iotcplatform.com)" --> Box["SunSmart Wi-Fi box"]
    Box -- "ribbon cable (96-bit bus)" --> Ctrl["Spa controller"]
    Box -- "mini-DIN (light)" --> DCU["DCU (LED controller)"]
```

The app does **not** talk to the controller directly, but to the box over a P2P cloud connection (ThroughTek IOTC). The box is inserted between **both** panel cables. How it translates the app commands onto the lines is not in the app.

## Packet format app ↔ box

| Direction | Layout |
|---|---|
| app → box | `0x0A`, `LEN`, `CMD`, data …, `XOR`, `0x0D` |
| box → app | `0x09`, `LEN`, `TYP`, data …, `XOR` |

`LEN` = number of bytes between `LEN` and `XOR` (excluding both). `XOR` = XOR over the bytes from `LEN` up to the checksum. `LEN + 4` bytes are sent.

## Commands (app → box)

| CMD | Data | Function (from the UI code) |
|---|---|---|
| `0x11` | `0x99` | toggle pump 1 |
| `0x12` | `0x99` | toggle pump 2 |
| `0x13` | `0x99` | toggle pump 3 |
| `0x14` | `0x99` | toggle blower |
| `0x16` | `0x99` | **light** on/off |
| `0x18` | `0x00` / `0x01` | **light: brightness** / **light: color** (next step) |
| `0x17` | `0x00` / `0x01` | home screen, temperature display: probably temperature up/down (plausible) |
| `0x19` | `0x00` / `0x01` | sent together with the filter settings, probably Standard/Economy (open) |
| `0x1A` | `0x11` / `0x10` | lock on / off |
| `0x1A` | `0x01` / `0x02` | filter reset / UV reset |
| `0x20` | year, month, day, weekday, hour, minute, AM/PM | set date/time |
| `0x22` | 0/1, 0, start h, min, AM/PM, duration h, min | set filter cycle (Standard/Eco) |
| `0x23` | 1, no. 1–4, start h, min, AM/PM, duration h, min | set eco time window 1–4 |
| `0x40` | `0x01` / `0x03` / `0x12` / `0x13` | query date/time / filter cycle / UV days / status |

## Responses (box → app)

| TYP | Content |
|---|---|
| `0x41` | date/time: year, month, day, weekday, hour, minute, AM/PM |
| `0x43` | filter: mode, filter countdown, start h/min/AM-PM, duration h/min |
| `0x52` | status: [3] temperature unit blinking, [4] light, [5] pump 1, [6] pump 2, [7] pump 3, [8] blower, [9] error code, [10] temperature °F, [11] lock, [12] economy, [13..14] temperature °C |
| `0x52` (short, LEN 3) | UV countdown (16 bit) |
| `0x53` | eco time window no. [8]: start h/min/AM-PM, duration h/min |

## Error codes (status byte 9)

1 watchdog, 2 overheat protection, 3 FLO2, 4/5/11 FLO, 6 HOT (controller), 7 high-limit sensor, 8 temperature sensor, 9 freeze protection, 10 COOL, 12/14 HOLD.
These codes (FLO, HOLD, COOL, HOT …) probably also appear on the LCD → candidates for display texts.

## What this means for our bus

- **Feature set confirmed** (third-party source): pumps 1–3, blower, light (on/off, brightness, color), lock, Standard/Economy, filter cycle, eco windows, filter and UV countdown, clock with AM/PM.
- **Filter cycle defaults in the app: start 12:00, duration 8 h.** This matches the recording `12-00_8-00` exactly (Select toggles 12:00 ↔ 8:00). So the display there probably shows start time and duration of the filter cycle (plausible), with symbol bits 3.3 and 3.4 as the start time / duration symbols.
- **AM/PM** is a separate field in the app, which fits a separate symbol bit (see `protocol.md` 3.6).
- Sending: the app shows which functions can be remote controlled. For our passive approach this changes nothing.

## Our spa: wiring (owner, 2026-12-06)

**Two cables** leave the panel:

- **Ribbon cable → spa controller:** our 96-bit bus (measured); all keys except light, the whole display.
- **Mini-DIN → LED controller "DCU":** the light commands (Light, Light Mode).

The SunSmart box is inserted between **both** cables:

```mermaid
flowchart LR
    Ctrl["Spa controller"] -- "ribbon: 96-bit bus" --- Box["SunSmart box"]
    Box -- "ribbon" --- Panel["Control panel"]
    Panel -- "mini-DIN: light" --- Box2["SunSmart box"]
    Box2 -- "mini-DIN" --- DCU["DCU (LED controller)"]
```

(Box and Box2 are the same device.)

Consequences (plausible, not measured):

- The box sat **on our 96-bit bus**. There it could only read display bits and inject key bits. This fits the fact that almost all app commands are **toggles** (`0x99` = toggle like a key press) and that the app status corresponds exactly to what the LCD shows.
- Probable mapping app command → key position on our bus:

  | App | CMD | Key (position) |
  |---|---|---|
  | Pump 1 | `0x11` | jets1 (6) |
  | Pump 2 | `0x12` | jets2 (7) |
  | Pump 3 | `0x13` | not present on our panel |
  | Blower | `0x14` | blower (5) |
  | Temperature ± | `0x17 00/01` | warmer (14) / cooler (12) |
  | Lock | `0x1A 11/10` | probably a key sequence (via the Display key per the manual) |
  | Time, filter cycle, eco windows | `0x20`, `0x22`, `0x23` | probably key sequences (display, cycle, select, warmer/cooler) |

- Light (on/off `0x16`, brightness `0x18 00`, color `0x18 01`) went over the **mini-DIN to the DCU**. There is probably a protocol of its own on that line (open).
- The app status fields (light, pumps, blower, lock, economy, temperature, error code) show what information must be readable from the bus or the DCU line; they are good candidates for the still unknown symbol bits.

## Open

- Listen to the mini-DIN line (DCU): pinout, voltage (measure first, the analyzer takes max. approx. 5 V), signal type (UART? baud rate?).
