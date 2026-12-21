# sundance_client.py – interactive client

Interactive command-line client for the Sundance 880 control panel (old 96-bit protocol, before RS485). It **only listens** and never sends anything to the panel or controller (only the bridge firmware in `firmware/` presses keys).

## Requirements

- Python 3.9+ and `numpy` (`pip install -r requirements.txt`)
- for `--live`: `sigrok-cli` and a logic analyzer sampling at 8 MHz or more (tested with an fx2lafw clone)

## Start

The source is chosen at start. To switch, `quit` and start again.

```bash
python3 tools/sundance_client.py --live
python3 tools/sundance_client.py --file recordings/12-00_8-00.zip
```

| Option | Default | Meaning |
|---|---|---|
| `--file` | | replay a capture (.sr / .zip) |
| `--live` | | read live via `sigrok-cli --continuous` (always enables D0–D7, because the bit position in `-O binary` depends on the driver) |
| `--driver` | `fx2lafw` | sigrok driver (live only) |
| `--rate` | `8m` | sample rate (live only) |
| `--channels` | `clk=D7,strobe=D6,data=D5,keys=D4` | channel mapping (J7 pin 5→CH5, 6→CH6, 7→CH7, 8→CH8, 10→GND). For `recordings/messung_keys/` use `clk=D6,strobe=D5,data=D4,keys=D7` |
| `--profile` | `sundance_profile.json` | profile with learned keys and symbol bits |
| `--realtime` | `0` | replay speed for `--file` (1 = real time) |

`sigrok-cli` runs with its own stdin pipe (otherwise `--continuous` stops at the first key press in the terminal) and its own process group (otherwise Ctrl-C would kill it).

## Commands

Type commands after `sundance>`. Each command ends on its own or with Ctrl-C. Tab completes command and symbol names.

| Command | Effect |
|---|---|
| `status` | current display text, pressed keys, state of all learned symbols |
| `watch [s]` | key presses, display changes and learned symbols as events (default 30 s) |
| `watchbits [s]` | every stable change of a single symbol bit (bytes 0–5) with time stamp and key press; flickering bits are suppressed (default 60 s) |
| `learnkey [NAME] [n]` | learn a key: press it n times (default 2), the position is stored under NAME |
| `learnsymbol [NAME]` | learn an LCD symbol: set OFF + Enter, then ON + Enter (2 s measurement each), confirm the result |
| `wizard [parts]` | **guided learning program** (see below) |
| `guide` | step-by-step instructions for learning |
| `keys` / `symbols` | list learned keys / symbols and which known names are still missing |
| `save [file]` / `load [file]` | save / load the profile (saving happens automatically after learning) |
| `help`, `quit` | command list, exit (also `exit`, Ctrl-D) |

### Guided learning program (`wizard`)

Announces each key to press (`>>> Press now: …`), detects your press on the KEYS line, measures automatically and asks you to confirm the result. A wrong key aborts the part and tells you how to recover. Settings are restored at the end, and a final check verifies mode, lock and setpoint. The current mode (Standard/Economy) is read from the bus.

| Part | Learns | Key sequence (from the owner's manual) |
|---|---|---|
| `mode` | mode_standard | MODE, MODE |
| `filtermenu` | cycle_set, clock (START), duration | (MODE to Standard if needed) CYCLE, SELECT, SELECT, DISPLAY |
| `clock` | set_time, am/pm (optional) | DISPLAY, MODE, DISPLAY; hour 11 ↔ 12 with WARMER/COOLER and back |
| `lock` | lock | DISPLAY, MODE, WARMER (lock), DISPLAY, MODE, COOLER (unlock) |
| `filter` | filter (only when named explicitly) | CYCLE ×2, SELECT, COOLER to 0, DISPLAY; then back to the target value |

Without arguments all parts except `filter` run. Example: `wizard lock`. The German names (`lernprogramm`, `anleitung`; parts `modus`, `filtermenue`, `uhrzeit`, `sperre`) still work as aliases.

Caution with `filter`: the filter menu shows either the reminder interval or the days elapsed since the last reset. Setting a new value restarts the day count. The program asks for the target value when the shown value is not a settable one (0, 10 … 120).

## Notes

- `learnsymbol` and `watchbits` ignore the digit bytes 6–9 completely and exclude symbols that are already learned.
- A symbol is only stored if exactly one bit changes clearly (0↔1 over ≈2 s each). If several bits change, the client offers to store them together as one symbol.
- The display text takes the variant with the decimal point from several frames, because the dot is missing in about 20 % of frames.
- "No more frames": the capture has ended, or channels/wiring are wrong.

## Profile file

`sundance_profile.json` in the repository root. Symbols with several bits are stored as `"bits": [[byte, bit, value_when_on], ...]`. `byte` and `bit` count in the normalized display bytes (0–9, bit 0 = LSB).

```json
{
  "keys": { "13": "invert" },
  "symbols": { "lock": { "bits": [[5, 0, 0]] } }
}
```

The profile in this repository is the measured state of 2026-12-12; `docs/profile_2026-12-06.json` is an older snapshot.

## Other tools

| Tool | Purpose |
|---|---|
| `tools/bootlog.py` | long-running logger: bus active/silent, display changes, key presses and symbol-bit changes with wall-clock time to `recordings/boot/boot_*.log`; type text + Enter to add markers. Options `--minutes`, `--channels`, `--driver`, `--rate`, `--profile` |
| `tools/keys_messung.py` | KEYS measurements for later injection: `analyze FILE` (timing of KEYS/DATA relative to CLK from a capture), `timing` (live, 24 MHz), `direction` (live, direction with the KEYS wire cut) |
| `tools/test_decoder.py` | checks the sigrok decoder against the captures |
