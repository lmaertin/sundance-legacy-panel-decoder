# sundance_client.py – short documentation

Interactive client for the Sundance 880 control panel (old protocol, pre-RS485). It only listens and never sends anything to the panel.

## Requirements

- Python 3.9+ and `numpy`
- for `--live` additionally `sigrok-cli` and a logic analyzer (sample rate at least 8 MHz)

## Start

The source is chosen at start. To switch, leave the client with `quit` and start it again.

```
python3 tools/sundance_client.py --file recordings/12-00_8-00.zip
python3 tools/sundance_client.py --live --driver fx2lafw --rate 8m
```

| Option | Default | Meaning |
|---|---|---|
| `--file` | | play back a recording (.sr or .zip) |
| `--live` | | listen live with `sigrok-cli` (tested on a real analyzer: fx2lafw, 8 MHz). Always enables D0–D7, because the bit layout in `-O binary` depends on the driver (demo packs the enabled channels, fx2lafw and file input do not) |
| `--driver` | `fx2lafw` | sigrok driver (live only) |
| `--rate` | `8m` | sample rate (live only) |
| `--channels` | `clk=D7,strobe=D6,data=D5,keys=D4` | channel mapping |
| `--profile` | `sundance_profile.json` | profile file with learned keys and symbols |
| `--realtime` | `0` | playback speed with `--file` (1 = real time) |

## Commands

Type the commands after `sundance>` one after another. You can switch between them at any time; each command ends by itself or with Ctrl-C.

| Command | Effect |
|---|---|
| `watch [seconds]` | shows keys, display text and learned symbols as events (default 30 s) |
| `guide` | explains step by step how to learn keys and symbols |
| `learnkey [NAME] [count]` | learn a key, guided. Without NAME a pick list. You press the key (default twice), the position is saved under NAME; before overwriting another key the client asks |
| `learnsymbol [NAME]` | learn an LCD symbol, guided. Without NAME a pick list, with a hint on how to switch it. First OFF + Enter, then ON + Enter (2 s measurement each), confirm the result; if the result is unclear a repeat is offered |
| `status` | current display, pressed keys, state of the learned symbols |
| `keys` | list learned keys |
| `watchbits [seconds]` | every stable change of single symbol bits (bytes 0–5) live with time and key press; flickering bits are suppressed |
| `symbols` | learned symbols and known symbols still missing |
| `save [file]` | save the profile (happens automatically after each learning step) |
| `load [file]` | load a profile |
| `help` | list of commands |
| `quit` | exit (also `exit` or Ctrl-D) |

## Typical workflow

1. Start the client and type `watch 30`. Press a key and check that keys and display show up. If they do, channels and wiring are right.
2. For each key `learnkey jets1`, `learnkey cooler` and so on (Tab completes).
3. For each symbol `learnsymbol heater` (or just `learnsymbol` for the list). Only **one** thing may change meanwhile, otherwise the client saves nothing.
4. `watch` then shows the learned names instead of positions.

## Notes

- **Tab completion:** `learnkey` suggests the 12 key names, `learnsymbol` the 16 LCD symbols, `save`/`load` .json files. The names come from sundance-capture-cockpit (`capture_webui/static/app.js`); positions and bits are **not** taken from there, they only come from `learnkey`/`learnsymbol`. `keys` and `symbols` show which names are not learned yet. Your own names are possible as well.
  - Keys: select, cycle, mode, display, warmer, cooler, light, lightmode, blower, jets1, jets2, invert
  - Symbols: lock, heater, sanitizer, cycle_set, cycle_running, clock (START), duration, set_temp, set_time, filter, am, pm, mode_standard, blower, pump1, pump2. Not included: `cycle_num` (a 7-segment digit) and decimal points/colon (they are in the digit bytes)
- `learnsymbol` and `watchbits` ignore the digit bytes 6–9 completely (segments, decimal points, colon) and exclude already learned symbols. Dots and colon are handled by the display decoding (time as `HH:MM`). This way you can learn e.g. AM: OFF = temperature display, ON = time (morning). A symbol is saved only if exactly one bit changes clearly (0 to 1 or 1 to 0 over approx. 2 s each). Flickering bits are reported as blinking but not saved.
- If several bits change, `learnsymbol` offers: repeat, **save all bits together as one symbol** (the symbol then counts as ON when all bits are in their ON state), or cancel.
- The hints on how to switch symbols come from the manual/cockpit and are not measured.
- The old command names `learnbit` and `bits` still work; old profiles with `"bits"` are read and saved as `"symbols"`.
- With `--file` the commands run on through the recording. `learnkey` finds the next key press in the recording, `learnsymbol` takes two consecutive time windows.
- If the client reports "No more frames", the recording has ended or channels and wiring do not match.
- Light and Light Mode never show up on this bus: on the Sundance 880 (2014) they go over a separate mini-DIN cable to the LED controller (DCU).

## Profile file

Stored in `sundance_profile.json` (repository root). Backup of the state from 2026-12-06: `docs/profile_2026-12-06.json`. Symbols are stored as `"bits": [[byte, bit, value_when_ON], ...]`; the older single-bit format `{"byte", "bit", "on"}` is still read.

```json
{
  "keys": { "13": "invert" },
  "symbols": { "pump1": { "bits": [[1, 0, 0], [2, 4, 0]] } }
}
```

`byte` and `bit` count in the normalized display bytes (bytes 0 to 9, bit 0 is the least significant). The value is the bit's state when the symbol is ON.
