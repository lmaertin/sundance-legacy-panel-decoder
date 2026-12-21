# SunSmart Wi-Fi module and app

Sundance offered the **SunSmart** Wi-Fi module with a smartphone app for these spas (models from about 2010). The module is no longer available – the reason this project and its bridge exist.

An earlier version of this page described the communication between the app, the vendor cloud and the module in detail. That part was removed: it is not needed for this project (the bridge works on the panel bus and talks to Home Assistant locally), and publishing details of a vendor's app may be legally sensitive. What remains are the findings that matter for the panel bus.

Confidence of everything below: **third-party source** (SunSmart app and [installation guide 6530-516](third_party/sundance_sunsmart_installation_guide_6530-516_RevA.pdf)), not measured on our bus, unless marked otherwise.

## Where the module was connected

```mermaid
flowchart LR
    App["SunSmart app"] -- "Internet" --> Box["SunSmart Wi-Fi module"]
    Box -- "ribbon (96-bit panel bus)" --> Ctrl["Spa controller"]
    Box -- "mini-DIN (light)" --> DCU["DCU (LED controller)"]
```

Our panel has **two cables**: the ribbon to the spa controller (the 96-bit bus, all keys except light, the whole display) and a mini-DIN cable to the LED controller "DCU" (light) (user). According to the user, the SunSmart module sat between **both** panel cables. On the panel bus it could therefore only read the display and press keys, like the bridge (plausible). This fits the app: almost all of its commands are toggles like a key press, and its status matches what the LCD shows.

## Feature set of the app

Pumps 1–3, blower, light (on/off, brightness, colour), lock, Standard/Economy, filter cycle, Economy windows, filter and UV reminders, clock with AM/PM, error messages. The error messages are the same abbreviations the LCD shows (FLO, HOT, COOL, HOLD …; see [learning_programs.md](learning_programs.md)).

**Filter-cycle defaults of the app: start 12:00, duration 8 h.** This matches capture `12-00_8-00` (SELECT toggles 12:00 ↔ 8:00 in the filter menu); measured later: bits 3.3 (START) and 3.4 (duration).

## Probable mapping app function → panel key (plausible)

| App function | Key (position on our bus) |
|---|---|
| pump 1 | jets1 (6) |
| pump 2 | jets2 (7) |
| pump 3 | not present on our panel |
| blower | blower (5) |
| temperature ± | warmer (14) / cooler (12) |
| lock | key sequence DISPLAY, MODE, UP/DOWN |
| time, filter cycle, Economy windows | key sequences (DISPLAY, CYCLE, SELECT, WARMER/COOLER) |
| light | not on this bus: mini-DIN cable to the DCU |

The bridge implements the pump, blower, temperature, Standard/Economy and clock functions over the panel bus ([firmware/README.md](../firmware/README.md)). Light is not supported (see the [README](../README.md)).

## Open

- Mini-DIN line to the DCU (light): pinout, voltage (measure first – a cheap analyzer tolerates about 5 V), signal type.
