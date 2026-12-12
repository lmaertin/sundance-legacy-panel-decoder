# SunSmart app (Android 1.5): what it reveals

Source: the SunSmart Android app (package `and.app.Sundance`, version 1.5), inspected statically with androguard on 2026-12-06 (read only, not executed). The app belongs to Sundance's SunSmart Wi-Fi module (models from 2010).

Confidence of everything below: **third-party source (app code)**, not measured on our bus.

## Architecture

```mermaid
flowchart LR
    App["SunSmart app"] -- "TUTK/Kalay P2P cloud" --> Box["SunSmart Wi-Fi box"]
    Box -- "ribbon (96-bit bus)" --> Ctrl["Spa controller"]
    Box -- "Mini-DIN (light)" --> DCU["DCU (LED controller)"]
```

The app does **not** talk to the controller directly but via a P2P cloud connection (ThroughTek IOTC) to the box. According to the user, the box sits between **both** panel cables. How it translates app commands onto the wires is not in the app.

## Packet format app ↔ box

| Direction | Structure |
|---|---|
| app → box | `0x0A`, `LEN`, `CMD`, data …, `XOR`, `0x0D` |
| box → app | `0x09`, `LEN`, `TYPE`, data …, `XOR` |

`LEN` = number of bytes between `LEN` and `XOR` (exclusive). `XOR` = XOR over the bytes from `LEN` up to the checksum. `LEN + 4` bytes are sent.

## Commands (app → box)

| CMD | Data | Function (from UI code) |
|---|---|---|
| `0x11` | `0x99` | toggle pump 1 |
| `0x12` | `0x99` | toggle pump 2 |
| `0x13` | `0x99` | toggle pump 3 |
| `0x14` | `0x99` | toggle blower |
| `0x16` | `0x99` | light on/off |
| `0x18` | `0x00` / `0x01` | light brightness / colour (next step) |
| `0x17` | `0x00` / `0x01` | temperature up/down (plausible) |
| `0x19` | `0x00` / `0x01` | sent with filter settings, probably Standard/Economy (open) |
| `0x1A` | `0x11` / `0x10` | lock on / off |
| `0x1A` | `0x01` / `0x02` | filter reset / UV reset |
| `0x20` | year, month, day, weekday, hour, minute, AM/PM | set date/time |
| `0x22` | 0/1, 0, start h, min, AM/PM, duration h, min | set filter cycle (Standard/Eco) |
| `0x23` | 1, no. 1–4, start h, min, AM/PM, duration h, min | set Eco window 1–4 |
| `0x40` | `0x01` / `0x03` / `0x12` / `0x13` | query date/time / filter cycle / UV days / status |

## Replies (box → app)

| TYPE | Content |
|---|---|
| `0x41` | date/time: year, month, day, weekday, hour, minute, AM/PM |
| `0x43` | filter: mode, filter countdown, start h/min/AM-PM, duration h/min |
| `0x52` | status: [3] temperature unit blinking, [4] light, [5] pump 1, [6] pump 2, [7] pump 3, [8] blower, [9] error code, [10] temperature °F, [11] lock, [12] economy, [13..14] temperature °C |
| `0x52` (short, LEN 3) | UV countdown (16 bit) |
| `0x53` | Eco window no. [8]: start h/min/AM-PM, duration h/min |

## Error codes (status byte 9)

1 watchdog, 2 overheat protection, 3 FLO2, 4/5/11 FLO, 6 HOT (controller), 7 high-limit sensor, 8 temperature sensor, 9 freeze protection, 10 COOL, 12/14 HOLD. These abbreviations probably also appear on the LCD.

## What this means for our bus

- **Feature set** (third-party source): pumps 1–3, blower, light (on/off, brightness, colour), lock, Standard/Economy, filter cycle, Eco windows, filter and UV countdown, clock with AM/PM.
- **Filter-cycle defaults of the app: start 12:00, duration 8 h.** This matches capture `12-00_8-00` (SELECT toggles 12:00 ↔ 8:00 in the filter menu); measured later: bits 3.3 (START) and 3.4 (duration).
- Our panel has **two cables**: the ribbon to the spa controller (the 96-bit bus, all keys except light, the whole display) and a Mini-DIN cable to the LED controller "DCU" (light commands) (user).
- The box therefore sat **on our 96-bit bus** and could only read display bits and inject key bits there (plausible). This fits the fact that almost all app commands are **toggles** (`0x99` = like a key press) and the app status matches what the LCD shows.

Probable mapping app command → key position on our bus (plausible):

| App | CMD | Key (position) |
|---|---|---|
| pump 1 | `0x11` | jets1 (6) |
| pump 2 | `0x12` | jets2 (7) |
| pump 3 | `0x13` | not present on our panel |
| blower | `0x14` | blower (5) |
| temperature ± | `0x17 00/01` | warmer (14) / cooler (12) |
| lock | `0x1A 11/10` | key sequence DISPLAY, MODE, UP/DOWN |
| time, filter cycle, Eco windows | `0x20`, `0x22`, `0x23` | key sequences (display, cycle, select, warmer/cooler) |

Light (`0x16`, `0x18`) went over the **Mini-DIN to the DCU**, probably with a separate protocol (open).

## Open

- Read the Mini-DIN line (DCU): pinout, voltage (measure first – the analyzer tolerates about 5 V), signal type (UART? baud rate?).
