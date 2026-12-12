# Learning programs for the LCD symbols

Key sequences come from the Sundance 880 series owner's manual (German edition; not included in this repository for copyright reasons – get it from Sundance or your dealer). Section/page numbers refer to that manual. The guided client command `wizard` ([client.md](client.md)) implements programs 1–5, 7 and 8.

## Key names

| Manual | Client | Position (measured) |
|---|---|---|
| SELECT (A) | `select` | 8 |
| CYCLE (B) | `cycle` | 10 |
| MODE (C) | `mode` | 11 |
| DISPLAY (D) | `display` | 9 |
| Invert (E) | `invert` | 13 |
| Jets 2 (F) | `jets2` | 7 |
| Jets 1 (G) | `jets1` | 6 |
| Blower (H) | `blower` | 5 |
| UP / warmer (K) | `warmer` | 14 |
| DOWN / cooler (K) | `cooler` | 12 |
| Light (I), Light Mode (J) | – | not on this bus |

## Ground rules

- Only **one** symbol may change per learning step. The digits (bytes 6–9) are ignored.
- Controller time-outs: key sequences (DISPLAY, MODE, …) must be entered within **5 s**; programming menus fall back after **30 s** without a key press (time setting after 5 s).
- Don't learn at **12:00**: the daily purge cycle runs then (pump 2 + blower, then pump 1, ≈1 min each, p. 35) and switches pump/blower symbols on its own.
- Restore changed settings (mode, time, filter reminder) at the end. The guided program does this automatically.

## Programs

### 1. `mode_standard` – Standard mode (p. 26, 34)
"STANDARD" shown = Standard mode; no symbol = Economy. Each MODE press toggles. In Economy the heater only heats during filter cycles. Factory setting: Standard.

### 2. `cycle_set` – filter cycle setting (p. 36)
In Standard mode, CYCLE once → "ADJUST Circ". Leave with DISPLAY (saves nothing new as long as UP/DOWN were not pressed). In Economy mode the menu steps are shifted.

### 3. `clock` – filter cycle start time ("START") (p. 36)
CYCLE, then SELECT once → start time. **Do not press UP/DOWN.** Leave with DISPLAY.

### 4. `duration` – filter cycle duration (p. 36)
CYCLE, then SELECT twice → duration. Leave with DISPLAY.

### 5. `set_time`, `am`, `pm` – time setting (p. 38)
DISPLAY, MODE, DISPLAY within 5 s → hour with AM/PM. In the hour setting AM (0–11 h) changes to PM (12–23 h) between 11 and 12: press UP until 12 PM appears, then DOWN back to the original hour, each within 5 s. Bits that go off at 11→12 are AM, those that go on are PM. Then DISPLAY → minutes; saved after 5 s without a key press.

### 6. `celsius`
Lit with every temperature display; off in the clock view (DISPLAY) and in menus.

### 7. `lock` – panel lock (p. 39)
Lock: DISPLAY, MODE, UP within 5 s → padlock on. Unlock: DISPLAY, MODE, DOWN within 5 s. Variant temperature lock (p. 40): UP or DOWN (show setpoint), then immediately DISPLAY, MODE, UP. While the panel is locked only time and mode can be changed.

### 8. `filter` – filter reminder (p. 40)
Forced on when the filter reminder is set to "0". **Changes a setting.** CYCLE twice (Standard; six times in Economy) → "FIL"; SELECT → current value; DOWN to "0"; DISPLAY saves. The symbol blinks. Restore: CYCLE ×2, SELECT, UP to the desired interval (0, 10 … 120 days or OFF), DISPLAY. Note: SELECT may show the **days elapsed** instead of the interval (a value like "58" that is not a multiple of 10); a new setting restarts the day count.

### 9. Passive only
| Symbol | When it appears | Method |
|---|---|---|
| `cycle_running` | during a programmed filter cycle | run `tools/bootlog.py` across the start of a cycle |
| `sanitizer` | sanitizer (UV/CLEARRAY) active; has its own schedule | measured: bit 2.1 |
| filter cycle number | Economy mode, filter cycle menu or running cycle | `watchbits` in the Economy menu (CYCLE, CYCLE …) |

## Other menu items (not needed for learning)
- CYCLE three times (Standard) / seven times (Economy): CLEARRAY menu "U", status ON/OFF and 365-day counter (p. 41). Do not change.
- Date: DISPLAY, MODE, DISPLAY, then further DISPLAY for minutes, month, day, year, weekday (p. 38).
- SELECT in the normal view starts the circulation pump for one hour (no symbol, not visible on the bus).

## Error messages (p. 59–61)
OH, COOL, FLO, HOT, ICE, PNL, ----, SN1, SN3, FLO2, ICE2, BLB. According to the manual there is a message for a broken panel ↔ board link. Without a panel the controller sent " 21A" on 2026-12-12 (meaning open).
