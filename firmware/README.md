# Sundance Bridge firmware (Pico 2 W)

Passively reads the 96-bit bus between the spa controller and the control panel and reports everything to Home Assistant via MQTT. Key injection is implemented and **off by default**; it is switched on in the admin panel (page *Control*).

Hardware: `docs/hardware_controller.md` (pins section 3.2, fail-safe section 4). Protocol: `docs/protocol.md`.

Status 2026-12-18:
- The platform-independent parts run on the host against all recordings and match the Python client. Decoding, state and command logic are tested.
- Compiles cleanly with arduino-cli 1.6.0 and board package rp2040 6.5.0 for `rpipico2w` with a 1 MB filesystem for updates (about 470 KB; 16 % of RAM). Version 0.2.2 (`version.h`).
- Runs on a Pico 2 W (first flashed 2026-12-18; 2026-12-19 version 0.2.2 over the network, on WiFi, reachable as `sundance-bridge.local`). Seen on the device: setup access point opens after a failed WiFi connection, WiFi connection, mDNS name, network update, LED heartbeat, serial status line. Not yet tested on the spa bus.

## Structure

| File | Contents | Runs on |
|---|---|---|
| `sundance_bridge/sundance_bridge.ino` | Main program, watchdog, LED, MQTT commands → controller | Core 0 |
| `sundance_bridge/bus.cpp/.h` | PIO programs for capture and injection, frame assembly, readback check, fault lock | Core 1 |
| `sundance_bridge/protocol.cpp/.h` | Frame format, polarity, 7-segment, symbols, keys, checks (no Pico dependency) | both |
| `sundance_bridge/spa_state.cpp/.h` | State from the frame stream: stable display, water/set temperature, symbols on/off/blinking | Core 0 |
| `sundance_bridge/controller.cpp/.h` | Commands → key sequences (key, pump/blower on/off, set temperature) | Core 0 |
| `sundance_bridge/net.cpp/.h` | WiFi or LAN (W5500), setup access point, MQTT, Home Assistant discovery | Core 0 |
| `sundance_bridge/web.cpp/.h` | Admin panel (HTTP), pages Status, Network, MQTT, Home Assistant, Control (injection on/off), System (firmware update); API `/api/state`, `/api/scan`, `/api/info`, `/api/update` | Core 0 |
| `sundance_bridge/version.h` | Firmware version (`FW_VERSION`), raise it for every release | |
| `ota.sh` | Build and install over the network from a computer | Mac |
| `sundance_bridge/settings.cpp/.h` | Network, MQTT, Home Assistant, injection and admin settings in flash (EEPROM emulation), validation | Core 0 |
| `sundance_bridge/defaults.h` | Defaults (no credentials), temperature limits | |
| `test/` | Host tests: `run_tests.sh` | Mac |

## Building

1. Install the Arduino IDE or `arduino-cli`. Add the board package "Raspberry Pi Pico/RP2040/RP2350" by Earle Philhower. Board manager URL: `https://github.com/earlephilhower/arduino-pico/releases/download/global/package_rp2040_index.json`.
2. Select the board **Raspberry Pi Pico 2W** and *Flash Size* **4MB (Sketch: 3MB, FS: 1MB)** (needed for network updates; the settings sector is the same in every layout, so settings are kept). Install the library **PubSubClient** (Nick O'Leary); it is already in the sketchbook.
3. Upload: hold BOOTSEL, plug in USB, then upload from the IDE. No configuration file is needed.
4. First start: the Pico opens the setup access point (see below). Choose WiFi or LAN, enter WiFi and MQTT in the admin panel, save.

With `arduino-cli`:

```bash
arduino-cli compile --fqbn rp2040:rp2040:rpipico2w:flash=4194304_1048576 firmware/sundance_bridge
```

Install the board package (once). If the download aborts with "context canceled", just run it again; parts already downloaded are kept:

```bash
arduino-cli core install rp2040:rp2040 --additional-urls https://github.com/earlephilhower/arduino-pico/releases/download/global/package_rp2040_index.json
```

## Firmware updates over the network

Since version 0.2.0. The first install with the 1 MB filesystem layout has to go over USB; after that:

- **Admin panel**, page *System*, card *Firmware update*: choose the `.bin` (not `.uf2`), upload, the bridge reboots and installs it. Settings are kept.
- **From a computer:** `firmware/ota.sh [host]` builds, uploads and waits for the reboot (default host `sundance-bridge.local`; admin password from `SUNDANCE_ADMIN_PASS` or asked for). `--no-build` uploads the last build again.
- **API** (basic auth `admin` / admin password; on the setup access point without login):
  - `GET /api/info` → `{"fw":"0.2.2","built":"…","link":"wifi","ip":"…","hostname":"…","update_space":…,"uptime":…}`
  - `POST /api/update`, multipart field `firmware` = the `.bin` → `{"ok":true,"size":…,"reboot":true}` and reboot, or HTTP 400 `{"ok":false,"error":"…"}` (wrong file, too large, busy while a key is being injected).

  ```bash
  curl -u admin:PASSWORD -F firmware=@sundance_bridge.ino.bin http://sundance-bridge.local/api/update
  ```

On macOS, `curl` to a `.local` name may wait 5 s for an IPv6 answer; `ota.sh` uses `-4`.

How it works: the upload is written to `firmware.bin` in LittleFS (the capture pauses briefly during flash writes); on the next boot the core's `PicoOTA` copies it into place, and the firmware then deletes the file again. There is no automatic rollback: if a new image does not start, flash over USB with BOOTSEL. No signature check yet (see [OTA_PLAN.md](OTA_PLAN.md)); access is only protected by the admin password, sent unencrypted.

## Operation

- **Core 1** (`bus.cpp`): The capture PIO waits for the rising STB edge. Then, on 96 rising CLK edges, it samples three pins: GP2 DATA, GP3 KEYS from the panel and GP4 KEYS behind the gate. This yields 12 words per frame.
  - Core 1 assembles and checks the frame, then passes it to core 0 through a queue.
  - Gaps within a frame (lost clocks) and a full FIFO trigger a resync. The pause of about 7.66 ms after the 16 key clocks (word 2) is normal; anywhere else a gap > 2 ms counts as lost clocks (fixed in 0.3.2: before, every frame was discarded and the bridge showed "No bus").
- **Core 0**: Evaluates the state (`SpaState`), processes commands and handles MQTT. The watchdog (8 s) is only fed while core 1 is running.

### What is reported

| Value | Derivation | Level |
|---|---|---|
| Display | 4 identical frames; of those, the variant with the most dots (the dot is missing in about 20 % of frames) | measured |
| Water temperature | Display shows a °C temperature, symbol `celsius` on, `set_temp` off. Large jumps only count after 5 s of stability, because the boot display counts down from 40.0C. Changes ≤ 0.2 °C apply immediately. | measured (boot log 2026-12-12) |
| Set temperature | Display shows a temperature and `set_temp` is on | measured |
| Clock | Clock mode (dot 4) | measured |
| Symbols | Bit patterns from `sundance_profile.json`. Short window (16 frames) for on/off; ≥ 3 changes in 2 s count as "blink". | measured |
| Mode | `mode_standard` on = standard, off = economy | plausible (according to the user, MODE toggles standard/economy) |
| Panel keys | Key bits 5–14 | measured |
| Bus quality | Plausibility (byte 5 bits 5/6, key positions that are never used) and echo (KEYS in the display part = DATA of the previous frame, 100 % in all recordings) | measured |

### MQTT

`<base>` is the base topic from the admin panel (default `sundance`).

- `<base>/status`: `online`/`offline` (last will).
- `<base>/state` (retained; on change at most every 0.5 s, otherwise every 30 s). Example:

```json
{"display":"30.6C","rotated":false,"water_temp":30.6,"set_temp":37.0,"clock":"12:45","mode":"standard",
 "last_key":"jets1","keys":"","sym":{"heater":"on","pump1":"off",...,"filter":"blink"},
 "fps":124.4,"bus_ok":true,"inject":"off","errors":0,"frames":...,"link":"wifi","ip":"...","uptime":123}
```

- `<base>/result`: result of a command, `{"cmd":"pump1","ok":true,"detail":"ok"}`.
- `inject` is `read_write` (jumper JP1 on G-C, presses reach the controller), `read_only` (JP1 on C-P), `unknown` (not checked yet) or `fault` (fault lock until reboot, plus `fault_reason`). Since 0.6.0 the bridge finds the jumper position by itself (path probe, see *Injection*); `jp1_probes` counts the probes.
- Commands, only with injection on. Otherwise the reply is `{"ok":false,"detail":"inject_off"}`.
  - `<base>/cmd/key` with a key name: `blower`, `jets1`, `jets2`, `select`, `display`, `cycle`, `mode`, `cooler`, `invert` or `warmer`.
  - `<base>/cmd/switch/pump1`, `…/pump2`, `…/blower` with `ON`/`OFF`.
  - `<base>/cmd/set_temp` with degrees, e.g. `37.5`.
- Home Assistant discovery (prefix and device id from the admin panel; topics `<prefix>/<component>/<device id>/<value>/config`, entity ids `<device id>_<value>`, e.g. `sensor.sundance880_water_temp`):
  - Sensors: water and set temperature, display, clock, mode, last panel key.
  - Binary sensors: heater, jets 1/2, blower, sanitizer, filter reminder, key lock.
  - Diagnostics: frames/s, bus, injection, errors, IP.
  - Buttons, switches and the "set temperature" number only appear with injection on. While it is off, the firmware removes them from Home Assistant.

### Network

All network settings are made in the admin panel and stored in flash; `defaults.h` contains only defaults without credentials (WiFi mode, DHCP, hostname `sundance-bridge`, no SSID, no MQTT host, base topic `sundance`, device id `sundance880`, admin password `sundance880`).

Exactly one interface is used, chosen in the admin panel, never both:
- **mDNS:** on WiFi and LAN the bridge answers as `<hostname>.local` (default `sundance-bridge.local`) and announces its web server (`_http._tcp`).
- **WiFi:** connects to the stored WiFi; setup access point as fallback (below). The W5500 is not touched.
- **LAN:** W5500 (U4) only, DHCP. The WiFi functions are never called: no WiFi connection and no setup access point. If no module answers, it retries every 30 s. The WiFi chip itself is still powered by the core at boot (not checked whether it can be switched off completely).

The W5500 is on SPI0: GP16 MISO, GP17 CS, GP18 SCK, GP19 MOSI, GP20 RST. The firmware does not use the INT pin GP21.

DHCP or a fixed address (IP, netmask, gateway, DNS; empty DNS = gateway) applies to whichever interface is selected. The hostname is sent via DHCP and used as MQTT client id. MQTT stays off as long as no MQTT host is set.

### Recovery

### LED and serial status

| LED | Meaning |
|---|---|
| fast blinking for 3 s after power-up | recovery window (BOOTSEL resets the settings) |
| short flash every 2 s | firmware runs, no spa bus |
| two short flashes every 2 s | firmware runs, setup access point active |
| on | bus frames arrive |
| fast blinking | injection fault lock |

The USB serial port (115200 baud) prints a status line every 5 s: `net=wifi|lan|ap|none ip=… mqtt=on|off frames=… fps=…`.

If LAN is selected but unreachable, or the admin password is forgotten: within the first 3 s after power-up (LED blinks fast), press BOOTSEL and hold it for 2 s. The LED blinks five times, all settings go back to `defaults.h`, and the setup access point opens. Holding BOOTSEL while plugging in starts the USB bootloader instead. BOOTSEL is only read in this window, because reading it stalls core 1.

### Setup access point

In WiFi mode, if WiFi has not connected for `SETUP_AP_AFTER_S` seconds (default 120), or no SSID is set (first start), the Pico opens its own WiFi:

- SSID `sundance-setup`, password = admin password (default `sundance880`).
- Admin panel at `http://192.168.4.1`, no login needed there (joining the access point already needs the admin password).
- Captive portal: a DNS server answers every name with `192.168.4.1`, and unknown addresses are redirected to the *Network* page. Phones and laptops therefore open the WiFi setup by themselves after joining (the usual "sign in to network" popup). Only plain HTTP checks are caught; if no popup appears, open `http://192.168.4.1` by hand.
- After saving the network settings the page names the address on the new network, `http://<hostname>.local` (default `http://sundance-bridge.local`), and waits: once the device showing the page is back on that network and the bridge answers (`/ping.gif`, no login), the page opens it. If `.local` names do not resolve on a network, look up the address in the router.
- Just before the access point starts, the Pico scans for nearby networks once (about 3 s), so the *Network* page can list them right away.
- After 10 minutes without a connected client it tries the stored WiFi again (in case the router was only down), and opens the access point again if that fails.
- MQTT is not available while the access point is active.
- In LAN mode there is no access point.

The default password is easy to type but known: anyone within WiFi range could join while the access point is open and change WiFi and MQTT. Changing it is recommended but not required.

### Admin panel

`http://<ip of the Pico>` on the normal network (login `admin` / admin password, HTTP basic auth, unencrypted), or `http://192.168.4.1` on the setup access point (no login).

One page per topic, header with live status (bus, network, MQTT, injection) on every page, light and dark mode:

| Page | Content |
|---|---|
| Monitor & Control `/` | Card *Display*: water and set temperature, panel display, clock and mode, all LCD symbols with the spa's icons (on = highlighted, blinking = orange, off = faint). Card *Control* (only in read/write mode): the panel keys drawn like on the spa, grouped, hover effect, feedback while pressing. Recent keys, bus counters, network; refreshed every 2 s. Icons are vector paths in one SVG sprite, served gzipped as `/i/icons.svg` (no login, cached per firmware version), built by `icons/make_icons.py` (ImageMagick + potrace) into `icons.h` |
| Network `/network` | WiFi or LAN, WiFi SSID/password, scan for nearby networks (signal bars, dBm, lock = password; tap to take the name), "show password" switch, hostname, DHCP or fixed IP/netmask/gateway/DNS. Scanning works in WiFi mode and on the setup access point, not in LAN mode (WiFi stays off). `GET /api/scan` returns the list, `?start=1` starts a new scan |
| MQTT `/mqtt` | Broker host/port, optional user/password, base topic |
| Home Assistant `/ha` | Discovery on/off, discovery prefix, device id, device name |
| Debug `/debug` | Bus diagnostics: level changes per 10 ms on GP2–GP7, driven/floating test with the internal pull resistors, waveform after the rising STB edge (length and start delay selectable), PIO words, resyncs, raw words of the last incomplete frame, echo errors. KEYS echo check switch. API `GET /api/debug?wave=µs&delay=µs` (pauses capture for ~50 ms per call) |
| System `/system` | Bus access (jumper JP1: read/write or read-only, current state), admin password (also the setup AP password), firmware update, reboot, reset all settings, build date |

- Each page saves on its own (`POST /save/<page>`). Network, MQTT, Home Assistant and Control write flash and reboot; the admin password is saved without a reboot.
- Empty password fields keep the stored password; the MQTT password can be removed with a switch.
- If base topic, device id, discovery prefix or broker change, the bridge first removes its retained discovery entries, state and status under the old values (otherwise Home Assistant would show the device twice). Turning discovery off removes the entries at the next MQTT connect.
- No spa controls in the panel; those stay in Home Assistant.

Load: the web server runs on core 0 next to MQTT and only works when a page is requested (a few ms per request); capture on core 1 and the PIO are not affected. Writing flash (saving, reset) stalls core 1 for a few ms; capture loses a few frames and resyncs. Saving is refused while a key press is being injected.

## Injection (off by default)

**Switching:** since 0.3.9 there is no software switch; jumper JP1 decides: **G-C = read/write** (presses reach the controller), **C-P = read-only**. Since 0.6.0 core 1 checks the jumper every 5 s: in the bus pause after the 16 key clocks (no CLK edges, the controller does not read KEYS there) it drives GP7 high for 15 µs and reads KEYS ctrl (GP4). High = gate output reaches the controller side (G-C), low = read-only. Skipped while a press runs, while the panel sends a key, or if CLK moves during the pulse; two equal results in a row change the state. The header shows *Read/write* (green), *Read-only* (orange) or *Fault lock* (red); the Control card is only shown in read/write mode. Home Assistant sensor *Access (JP1)*. Measured on the spa with JP1 on G-C (read_write, 2026-12-20); C-P not yet checked. Test first with harmless keys (Display, Invert).

**Off:** With injection off:
- GP7 (INJECT) is a GPIO output held low.
- The injection PIO is not loaded.
- Core 1 answers every request with `inject_off`.
- Home Assistant gets no controls.

The readback check still runs (counter `ctrl_mismatch`). In the "read-only" stage, however, KEYS_CTRL may be floating, in which case the counter is meaningless.

**What is implemented:**

- **PIO program:** One word `n−1` per frame. After STB it counts rising CLK edges.
  - INJECT goes high 200 ns after rising edge n−1 and low again 240 ns after edge n. This mirrors the measured panel timing (high from about +210 ns, end at +250…290 ns, `protokoll.md` 4.4).
  - That the controller samples on the rising edge is plausible, not measured.
- **Core 1 schedules exactly one frame ahead.** It then checks the captured frame:
  - The key bit is set behind the gate.
  - No other bit has changed, including the echo part.
  - Any deviation sets a **fault lock until reboot**: the PIO is disabled and GP7 is driven low via GPIO.
- **Aborts and limits:**
  - Abort if a panel key is pressed at the same time, the bus is lost (> 50 ms without a frame) or an old word is still in the FIFO.
  - Injection only after ≥ 125 error-free frames (about 1 s).
  - At most 40 frames per press. Default is 25 frames, about 200 ms (plausible, corresponds to a short press).
  - Only positions 5–14 are allowed.
- **Controller:**
  - Reads the state before every press.
  - Refuses while the panel key lock is active and on bus problems.
  - Waits 1.5 s after the last panel key.
  - At most 60 presses per 10 minutes.
  - Pump/blower on/off: presses until the symbol matches, at most 3 attempts. Whether jets 1 has several speeds is open.
  - Set temperature:
    - Presses WARMER/COOLER, reads the displayed set value each time and stops at the target or at the first overshoot. The value need not be exact afterwards.
    - At most 40 presses, range `TEMP_MIN`…`TEMP_MAX`.
    - Open: whether the first press only shows the value, and the step size; the procedure does not depend on either.

**Enabling** (order as in `hardware_controller.md` section 6):
1. Build the adapter with the gate. Set the jumper to "direkt" (direct) and check capture. `ctrl_mismatch` must stay 0.
2. Set the jumper to "G-C" and switch injection on in the admin panel (page *Control*).
3. First test only `display` and `invert`; they only change the display. Every command must report `ok` and the display must react.
4. Only then jets, blower and temperature.

If the jumper is on "direkt", the bit does not arrive behind the gate. The result is `not_seen` with a fault lock.

## Tests

```bash
firmware/test/run_tests.sh
```

- `dump_frames.py` turns each recording into a text file with raw bits and the Python client's decoding.
- `test_host.cpp` compares against it:
  - display and bytes in all frames;
  - unpacking of the PIO words, plausibility and echo;
  - the injection check.
- It also simulates the controller: key, key lock, wait after a panel key, pump on / already on / not reacting, readback failure, set temperature.

Status 2026-12-13: all tests pass. Tested with 6 recordings, 14,316 frames.

## Open

- Installed in the spa since 2026-12-19 (0.5.6, injection measured with the analyzer and on the spa; see the sections below). Long-term stability still to watch (`reset_reason` in `/api/info`).
- Network update (`/api/update`, `ota.sh`): tested 2026-12-19 over WiFi, 0.2.0 → 0.2.1 → 0.2.2 (about 490 KB, a few seconds upload, back after about 20 s, settings kept). Rejections tested: too small, `.uf2` (a whole .uf2 may end in a connection reset instead of the JSON error; nothing is installed), no password (401). Upload page in the browser not tried yet. GitHub releases: planned, see [OTA_PLAN.md](OTA_PLAN.md).
- Captive-portal popup, WiFi scan in the admin panel (also whether the CYW43 scans while the access point runs; otherwise the list from just before the AP started is shown), waiting page after saving, LAN mode with the W5500: not yet checked by us on the device.
- During the update upload core 1 stalls while flash is written: frames are lost for that time (no spa connected in the test, so not measured).

## Since 0.3.6 / 0.3.7

- `key_log` in `/api/state` and the MQTT state: the last 12 key presses over all 16 key bits (unknown positions as `bit N`), with age and hold time; shown as "Recent keys" on the status page.
- `wifi_rssi` (dBm) and `wifi_quality` (%) in the state (null in LAN mode); Home Assistant discovery adds the diagnostic sensors "WiFi signal" and "WiFi quality" in WiFi mode. The state is published on change and at least every 30 s.

## Since 0.3.8

- KEYS echo check is a setting (page *Control*, default off, no reboot). On this spa the panel does not copy DATA onto KEYS during the display bits (measured 2026-12-19), so with the check on every frame would count as an error. Off: `bus_ok` only needs plausible frames; echo mismatches are still counted as information. The readback check during injection (KEYS ctrl vs. KEYS panel) is unchanged. Settings version 5 (older versions migrate with the check off).
- `key_log` entries carry `ctrl`: the key bit was also seen on KEYS ctrl (GP4).
- The compile-time switch `SUNDANCE_INJECT_ALLOWED` is gone; whether key presses reach the controller is decided by jumper JP1.

## Since 0.3.9

- Injection is always on; the switch on page *Control* and the reboot are gone. Jumper JP1 alone decides: **G-C** = presses reach the controller, **C-P** = read only. A press with JP1 on C-P ends with `not_seen` and the state `inject: read_only` (no fault lock; a good press clears it). Home Assistant always gets the buttons and switches.
- Readback mismatches without a press (KEYS ctrl differs from KEYS panel, e.g. JP1 pulled) no longer lock injection; new presses are held back for 1 s after the last mismatch. A wrong readback during a press (extra bits, changed echo, or not seen after earlier good frames) still locks until reboot.
- The `inject` field in the settings is kept for compatibility and ignored.

## Since 0.4.7

- Injection timing fixed (measured 2026-12-19): the next STB follows the last display clock after only 0.2-6 us, too fast for core 1, so presses landed one frame late (`not_seen`). Readback and the word for the next frame are now handled right after the 16 key clocks, in the ~7.4 ms pause; the echo comparison stays at the end of the frame. The injection PIO waits for STB high (still high after 0.6 us, filters 40 ns glitches) and then its falling edge.
- Buttons on page *Control* (`POST /api/key?name=<key>`), result as `last_result` in `/api/state`.
- Debug: `/api/debug?gp7=1` drives GP7 for 30 us in the bus pause and reads KEYS ctrl back (static path test); `/api/debug?inj=9` (or 13) injects Display (Invert) in the recorded waveform.
- First presses on the spa (JP1 G-C): Display and Invert `ok`, no errors.

## Since 0.4.8 / 0.4.9

- Front page **Monitor & Control** (`/`): spa values, symbols, key buttons grouped (temperature, jets/blower, display, menu), recent keys, short bus and network tables. `/control` redirects there. Jets/blower buttons are highlighted while the symbol is on.
- Buttons give feedback: disabled and pulsing while the press runs, then green (`ok`) or red (error, rejected, no answer within 15 s) for 1.5 s.
- KEYS echo check and the echo/implausible/resync/stall/queue counters moved to page **Debug**.
- WiFi liveness: the gateway is pinged every 30 s (`wifi_ping_ms` in the state); after 4 misses in a row (only if it ever answered) the WiFi connection is restarted (`wifi_restarts`). Reason: on 2026-12-19 the bridge was unreachable for minutes without the watchdog firing (the user power-cycled it).
- `/api/info` reports `reset_reason` (power_on, watchdog, … ; an OTA update shows as watchdog).
- 0.5.0–0.5.2: MQTT passwords up to 128 characters (settings version 6; Home Assistant's generated passwords are 64). State field `mqtt_rc` (PubSubClient state, -10 = broker name not resolved), shown on the front page. Debug `GET /api/resolve?name=<host>` shows how the bridge resolves a name and which DNS server it uses. Bare names like `homeassistant` only work if the DNS server from DHCP resolves them; otherwise use the full name (e.g. `homeassistant.fritz.box`) or the IP.
- 0.5.3: input checks for every field with a limit. The browser shows the length (counted in bytes like the firmware, umlauts count 2) and an error under the field and blocks saving; there is no silent truncation any more (`maxlength` removed, it cut pasted text). The server checks every limit too and names the field ("MQTT user is too long: 40 characters, at most 32 allowed"). Fixed: the discovery prefix allowed 47 characters but only 32 were stored.
- 0.5.4: Home Assistant number *Set target temperature* steps 1.0 °C (`TEMP_STEP`, one WARMER/COOLER press = 1 °C, measured). After start the bridge reads the set temperature once by pressing WARMER one time (the first press only shows the set value; only while the panel shows the water temperature, no panel key for 10 s; up to 3 tries 10 min apart). `fps` is reported from the second 2 s window on (the first one was partial, HA showed ~15/s after a reboot).
- 0.5.5/0.5.6: **command queue** (`cmd_queue.h`). Commands from Home Assistant and the admin panel are queued and run one after the other with 0.8 s pause, because the spa takes only one press at a time. Key presses keep their order (WARMER twice = two presses, also for setting the clock). Set temperature: only the latest target counts; a running set-temperature job is retargeted (HA's +/- sends every step). Switches: latest wanted state per switch. At most 8 queued commands (more: result `queue_full`), entries older than 30 s are dropped (`expired`). Measured: WARMER 2x back to back = +1 °C after the display press; set_temp 31, 30, 29 within 0.5 s → one result, ends at 29; 10 Display presses at once → 9 run about 1 s apart, 1 `queue_full`. Front page buttons wait up to 15 s for their result.
- 0.6.0 (2026-12-20): analog measurement removed (GP26/GP27 dividers are no longer used; on the perfboard the resistors simply stay unused). JP1 position detected by a path probe every 5 s (`inject`: `read_write`/`read_only`/`unknown`/`fault`; before, `read_only` only appeared after a press that did not arrive). Front page reworked: card *Display* with all LCD symbols as icons, card *Control* only in read/write mode, panel keys as the spa's own key drawings with hover effect. JP1 explanation moved to the System page. Reading the set temperature after start only runs in read/write mode. Icons: `icons/make_icons.py` (ImageMagick) cleans the edges of the key drawings (semi-transparent edge pixels get the outline colour, so no light halo on dark pages) and turns the LCD symbols into alpha masks that take the text colour; about 88 KB in flash. Flashed over the network on 2026-12-20, measured on the spa with JP1 on G-C: `inject` = `read_write`, one probe every 5 s, 124 frames/s, `ctrl_mismatch` 0, icons served. Read-only (C-P) not yet checked on the device.
- 0.7.0 (2026-12-20): **target temperature and heat mode.** Home Assistant gets a **thermostat** (`climate.<device id>_thermostat`, name "Spa"): current temperature = water, target = set temperature (1 °C steps, 26–40 °C, driven with Warmer/Cooler presses through the command queue like the number entity, so the first "show only" press is handled), action `heating`/`idle` from the heater symbol, mode only `heat` (no off switch on this bus), presets `standard`/`economy`. Plus a **select** *Heat mode* (`select.<device id>_heat_mode`). New MQTT command `<base>/cmd/mode` `standard|economy` (job checks the `mode_standard` symbol, up to 3 tries). Safety: MODE is held back for 6 s after any DISPLAY press (panel or injected), because DISPLAY, MODE starts the clock setting or the key lock (manual, plausible); this applies to raw MODE key presses too. Front page Control card: target temperature with − / + (clicks within 0.7 s are combined into one target) and a Standard/Economy selector; `POST /api/cmd?sub=set_temp|mode&v=…`. Measured on the spa 2026-12-20: mode standard → economy → standard, one press each, result ok; set temperature 27 → 28 → 27 ok. The thermostat entity in Home Assistant not yet checked.
- 0.7.1 (2026-12-20): thermostat presets use Home Assistant's built-in names `comfort` (= standard) and `eco` (= economy), so the thermostat card shows icons and translated labels; `<base>/cmd/mode` also accepts `comfort`/`eco`. The select *Heat mode* keeps `standard`/`economy`. In Home Assistant the thermostat shows up as `climate.sundance_880_spa` (device name + entity name, not the `obj_id`).
- 0.7.2 (2026-12-20): new state fields `target_temp` and `target_pending`. While a set temperature command is queued or running, `target_temp` is its target; otherwise it equals `set_temp`. The thermostat and the number entity show `target_temp`, so Home Assistant keeps the new target at once instead of jumping back to the old and the intermediate set values while the bridge presses Warmer/Cooler. If the job fails, `target_temp` falls back to the set temperature the spa really shows. The sensor *Set temperature* still shows what the panel displays. Same on the front page stepper. Measured on the spa: 31 → 29 °C, the intermediate value 30 showed only in `set_temp`, `target_temp` stayed 29 until the result `ok`.
- 0.7.3 (2026-12-20): KEYS echo check removed (switch on the debug page, `/save/echo`, state fields `echo_check` and `echo_errors`, bus state `no_echo`). It never applied to the installed spa (the panel does not echo DATA on KEYS there) and the readback check during presses (KEYS ctrl against KEYS panel) covers injection. The settings field stays for the flash layout and is ignored. Measured after the OTA update: bus ok, 124 frames/s, 0 errors.
- 0.8.0 (2026-12-20): **spa clock.** MQTT `<base>/cmd/clock` with `HH:MM` (24 h) or `probe`; Home Assistant text entity *Set spa clock* (pattern HH:MM); front page Control card box *Spa clock* (time field, "Set to this device's time"); `POST /api/cmd?sub=clock&v=HH:MM`. Sequence from the manual (12.3, plausible): DISPLAY, MODE, DISPLAY opens the hour (12 h with AM/PM), WARMER/COOLER = ±1 h, DISPLAY = minutes, WARMER/COOLER = ±1 min, the spa stores 5 s after the last key. Closed loop: after every press the bridge waits until the displayed number changes (max. 3 s); if it does not move it tries the other direction (no wrap-around), then gives up (`hour_stuck`/`minute_stuck`). Shortest direction first, at most 50 presses, 2 min overall. The DISPLAY-MODE guard is lifted only inside this job. `probe` opens the menu, records what hour and minute look like (result detail, e.g. `hour ' 9' PM, minute '50'`) and changes nothing. Host test with a simulated menu. Not yet tested on the spa: the display format in the menu is unknown, run `probe` first. Syncing with Home Assistant: an automation can publish `{{ now().strftime('%H:%M') }}` to `<base>/cmd/clock` (e.g. nightly, not at 12:00 because of the purge cycle).
- 0.8.1–0.8.4 (2026-12-20, measured on the spa): the menu shows the hour as `' 2.  '` (with a dot) plus AM or PM and the minutes as `'  .16'`; numbers with a dot are accepted now. The spa ignores a WARMER/COOLER press that follows the last change by ~0.2 s, so the bridge pauses 0.8 s after every change (before: the hour swung back and forth, `hour_stuck`). A press without effect is repeated once in the same direction before the direction is reversed. After the minutes were changed the menu did not close by itself (> 20 s, contrary to the manual); one more DISPLAY (month field) and the spa stored the time 5 s later, so the bridge presses DISPLAY once if the menu is still open 7 s after the last key. Without changes the menu closes by itself after 5 s. State field `clock_trace` (diagnosis): keys with time in 0.1 s since the job start and the displayed numbers. Measured: 0:20 → 17:02 (12 hour and 18 minute steps), 17:04 → 17:05 (ok, spa shows 5:05 PM), 17:05 → 17:05 (no press, ok).
- 0.8.5 (2026-12-20): the state field `clock` is 24 h now (`17:09`): the panel shows 12 h, the AM/PM symbol decides (measured: display ` 5:09`, PM on → `17:09`). While neither symbol is on (first frames) the value is not updated. Applies to the web page, the sensor *Spa clock* and the text entity *Set spa clock*.
- 0.8.6 (2026-12-20): **sync** (read set temperature and clock). The bus carries both only while the panel shows them, so after a restart they are unknown. Job: WARMER once (the first press only shows the set value, measured), wait until the panel is back to the water temperature, then DISPLAY once (shows the clock, measured); result e.g. `set 28.0, clock 17:09`. Only from the normal display. Triggers: MQTT `<base>/cmd/sync`, Home Assistant button *Read set temp and clock*, web page button in the Display card (read/write only), and automatically after start (replaces the WARMER-only read; runs while set temperature or clock is unknown, up to 3 tries 10 min apart, read/write only). Host test with a simulated panel. Measured on the spa 2026-12-20: automatically after the OTA restart `set 36.0, clock 17:14` (about 25 s after start), again via `/api/cmd?sub=sync` ok.
- 0.9.0 (2026-12-20): **date.** `<base>/cmd/clock` also takes `YYYY-MM-DD HH:MM` (or with `T`): after the minutes DISPLAY moves to month, day, year and weekday (manual 12.4, plausible; weekday 1 = Sunday … 7 = Saturday, computed by the bridge). Each field is set with the same closed loop (shortest way with wrap-around for month/day/weekday, year straight; 2- or 4-digit year accepted, format not measured). `probe date` walks through all six fields without changing anything; the readings are in `clock_trace` (`[n]` = field n reached, `=v` = displayed number). Home Assistant text *Set spa clock* accepts both forms; the web link is now *Set date and time from this device*. Simulated in the host test. Measured on the spa 2026-12-20: `probe date` read hour 5 (PM), minute 37, month 1, day 2, year `0` (2 digits), weekday 1, i.e. Sun 2000-01-02 (the spa had never been set); the menu closed by itself after the weekday. Set `2026-12-20 17:38`: month 1 → 12 and day 2 → 1 → 31 → 20 wrapped around, result ok after 55 s (about 50 presses). Check with `probe date`: 5 PM, 47 (17:47), month 12, day 20, year 26, weekday 1. Note: setting the date from 2000 uses most of the safety limit of 60 presses per 10 minutes; a command right after it ends with `rate_limit`.
- 0.9.1 (2026-12-20): date fields (month, day, year, weekday) no longer count against the safety limit of 60 presses per 10 minutes, so the date can always be set after a power cut (the spa then starts at 2000-01-02, measured, and needs about 50 presses for the date). Hour and minute still count, and a time+date job is capped at 160 WARMER/COOLER presses (worst case about 140). Host test: three date settings from 2000 in a row. Flashed with 0.9.2 on 2026-12-20; not tested on the spa (only matters after a power cut).
- 0.9.2 (2026-12-20): icons as SVG (traced with potrace: keys as stacked grey layers, LCD symbols in the text colour), inline in the page; the PNG routes are gone. Measured on the spa: page 64 KB, 1.5-3.5 s to load, bus frames dropped meanwhile (fps 22-28, `queue_drops` 1707) - inline was a bad idea.
- 0.9.3 (2026-12-20): the sprite is one gzipped file `/i/icons.svg` (12.8 KB, `Cache-Control: immutable`, `?v=<fw>`), loaded once per version instead of 22 PNG requests (with 6 at once the bridge had reset 5-10 of them, measured). Page back to 20.7 KB. Flashed and measured 2026-12-20 (WiFi -84 dBm): sprite valid, 22 symbols, served gzipped; bus ok, 124 frames/s, read_write. Open: larger responses are slow over this WiFi (20 KB page 0.06-6.8 s, sprite 1.2-1.5 s, ping 5-13 ms without loss) and frames are dropped while they are sent (`queue_drops` rises, e.g. 318 -> 1718 after a few page loads).
- 0.9.4 (2026-12-20): the Spa clock box on the web page has a date field next to the time field, both filled with this device's date and time when the page loads. Set sends `YYYY-MM-DD HH:MM`; with the date field emptied only the time is set. Flashed with 0.9.5.
- 0.9.5 (2026-12-20): the sync result also shows the clock as the panel shows it, e.g. `set 36.0, clock 18:00 (6:00 PM)` (measured after the OTA restart).
- 0.9.4/0.9.5 (2026-12-20, also): frame queue core 1 -> core 0 enlarged from 32 to 1024 frames (8 s), because core 0 blocks while the web server sends a page; shared CSS served as `/a/app.css` (7.9 KB, cached per version) instead of inline in every page. Cause measured: over this WiFi (-84 dBm) ping with 1400-byte packets loses 20 % (small packets 3 %), so pages of many large TCP segments wait for retransmits (20 KB page 0.06-6.8 s). Measured on 0.9.5: front page 13.2 KB, 8 loads mostly 0.04-0.13 s (one 1.4 s), System/Network 5.9 KB in 0.03 s, `queue_drops` 0 after them (before: +1400), 124 frames/s. Plausible, not measured: the web server waits up to 5 s per unacknowledged chunk, and a send longer than 8 s would trip the watchdog.
- 0.9.6 (2026-12-20): Spa clock box laid out again: current clock large on its own line, below it date, time and Set in one row (wraps when narrow); date/time inputs styled like the other fields (dark in dark mode). Flashed: bus ok, 124 frames/s, `queue_drops` 0.
- 0.9.7 (2026-12-20): footer on every page with the firmware version and a link to github.com/lmaertin/sundance-legacy-panel-decoder. Flashed: footer served, bus ok, 124 frames/s, `queue_drops` 0.
- 0.9.8 (2026-12-20): **settings backup and restore** on the System page. *Download settings* saves all settings as `<hostname>-settings.json` (network incl. fixed address, WiFi, MQTT, Home Assistant, admin password; passwords in plain text, keep the file safe). *Restore and reboot* uploads such a file: every field is checked like in the forms (lengths, hostname, topics, device id, port, addresses, passwords at least 8 characters), missing fields keep their current value, unknown fields are ignored, nothing is stored on the first error (message shown). API: `GET /api/settings`, `POST /api/settings` (body = the JSON). Code in `settings_json.cpp` (no Arduino dependencies), host test `test/test_settings.cpp` (round trip incl. quotes, backslashes and a 128-character MQTT password; 11 rejected files). Measured on the device 2026-12-20: download complete (all fields, file name `sundance-bridge-settings.json`); a file with `mqtt_port` 0 rejected with message, settings unchanged; restoring the unchanged backup → ok, reboot, back after about 25 s, bus ok 124/s, MQTT connected, sync ok, a new download identical to the first.
- 0.10.0 (2026-12-20): **spa clock from NTP.** The bridge gets the time by NTP (setting *NTP server*, default `pool.ntp.org`; `fritz.box` works if the router serves time) in the time zone Europe/Berlin with daylight saving time (`CLOCK_TZ` in defaults.h). *Automatic sync* (setting, default on, can be switched off on the System page and with the Home Assistant switch *Auto sync spa clock*, MQTT `<base>/cmd/clock_auto ON|OFF`, stored in flash): after a start and daily at 03:30 the bridge reads the panel clock (WARMER, DISPLAY) and sets date and time when it is off by a minute or more; after a start and once a week it sets date and time anyway (the date can only be read in the menu; with nothing to change this costs about 10 DISPLAY/MODE presses). Only with JP1 read/write, the panel showing the water temperature and no panel key for 10 s; up to 3 tries 10 min apart. The clock job takes its targets from the NTP time before each field, so a job that takes a minute still ends on the current time. Button *Sync spa clock* (MQTT `<base>/cmd/clock` payload `ntp`) sets date and time at once; on the web page the link *Sync from NTP*. State: `bridge_time`, `ntp` (ok/waiting/dns_failed/off), `clock_auto`, `clock_auto_status`. Settings version 7 (`ntp_server`, `clock_auto`; older settings get the defaults), also in the backup file. Host tests: live clock job, backup with the new fields. Measured on the spa 2026-12-20: NTP time valid about 10 s after start; automatic sync after the start read the panel (18:36, 1 min behind) and set 2026-12-20 18:37 in 16 s; button `ntp` set 18:38 in 15 s; switching off in the admin panel ok; an invalid NTP server is rejected (400). Switching on again started the check at once and failed with `not_ready`: plausibly the flash write (twice: admin panel and command) stalled the capture on core 1 and the first press fell into the resync.
- 0.10.1 (2026-12-20): fix for that: only one flash write when switching in the admin panel, the check after switching on waits 5 s after the write, and the automatic sync also needs 250 consecutive good frames on core 1. Measured 2026-12-20 18:42: sync after start ok (`set 2026-12-20 18:42`), switched off and on again in the admin panel → check after the write ok (`set 2026-12-20 18:42`), bus 124/s.
- 0.11.0 (2026-12-20): all spa clock controls moved to the System page (card *Spa clock*; removed from the front page): panel clock as last seen, bridge time (NTP), last automatic sync; *Set now* with date/time fields, *Set to this device's time*, *Set to NTP time* (only with JP1 read/write); *Automatic sync* on/off, **daily time** (new setting `clock_auto_min`, default 03:30, settings version 8, backup field `clock_auto_time` HH:MM) and NTP server. A start after the daily time counts for that day (the start check covers it). Home Assistant entities unchanged. Measured 2026-12-20 18:51–18:54: settings migrated (on, 03:30, pool.ntp.org), System card served, front page without clock box; saving 04:15/off and 03:30/on ok (503 while the start sync was pressing: saving is blocked during presses, as intended), 25:00 rejected; check after switching on set 18:54.
- 0.11.1 (2026-12-20): automatic sync tolerates 1 minute (sets from 2 minutes off): the panel shows whole minutes with unknown seconds, so right after a correct set the estimate was 1 minute behind at every start check (measured 18:36/18:37, 18:41/18:42) and the clock was set again each time. Measured 2026-12-20: start check set date and time as intended (date check after a start, 18:56); a check 1 min later read 18:57 against NTP 18:58 and reported `clock ok (18:58)` without setting.
- 0.11.2 (2026-12-20): automatic spa clock sync is **off by default** (new installs and settings older than version 7). Existing settings keep their value.
