# Changelog

All notable changes to the Sundance Bridge firmware. Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/) (0.x: no stable interface yet). Entries marked *measured* were checked on the spa.

## [0.11.2] - 2026-12-20

### Changed

- Automatic spa clock sync is **off by default** (new installs and settings older than version 7). Existing settings keep their value.

## [0.11.1] - 2026-12-20

### Fixed

- Automatic sync tolerates 1 minute (sets from 2 minutes off): the panel shows whole minutes with unknown seconds, so right after a correct set the estimate was 1 minute behind at every start check (measured 18:36/18:37, 18:41/18:42) and the clock was set again each time. Measured 2026-12-20: start check set date and time as intended (date check after a start, 18:56); a check 1 min later read 18:57 against NTP 18:58 and reported `clock ok (18:58)` without setting.

## [0.11.0] - 2026-12-20

### Changed

- All spa clock controls moved to the System page (card *Spa clock*; removed from the front page): panel clock as last seen, bridge time (NTP), last automatic sync; *Set now* with date/time fields, *Set to this device's time*, *Set to NTP time* (only with JP1 read/write); *Automatic sync* on/off, **daily time** (new setting `clock_auto_min`, default 03:30, settings version 8, backup field `clock_auto_time` HH:MM) and NTP server. A start after the daily time counts for that day (the start check covers it). Home Assistant entities unchanged. Measured 2026-12-20 18:51–18:54: settings migrated (on, 03:30, pool.ntp.org), System card served, front page without clock box; saving 04:15/off and 03:30/on ok (503 while the start sync was pressing: saving is blocked during presses, as intended), 25:00 rejected; check after switching on set 18:54.

## [0.10.1] - 2026-12-20

### Fixed

- Fix for that: only one flash write when switching in the admin panel, the check after switching on waits 5 s after the write, and the automatic sync also needs 250 consecutive good frames on core 1. Measured 2026-12-20 18:42: sync after start ok (`set 2026-12-20 18:42`), switched off and on again in the admin panel → check after the write ok (`set 2026-12-20 18:42`), bus 124/s.

## [0.10.0] - 2026-12-20

### Added

- **spa clock from NTP.** The bridge gets the time by NTP (setting *NTP server*, default `pool.ntp.org`; `fritz.box` works if the router serves time) in the time zone Europe/Berlin with daylight saving time (`CLOCK_TZ` in defaults.h). *Automatic sync* (setting, default on, can be switched off on the System page and with the Home Assistant switch *Auto sync spa clock*, MQTT `<base>/cmd/clock_auto ON|OFF`, stored in flash): after a start and daily at 03:30 the bridge reads the panel clock (WARMER, DISPLAY) and sets date and time when it is off by a minute or more; after a start and once a week it sets date and time anyway (the date can only be read in the menu; with nothing to change this costs about 10 DISPLAY/MODE presses). Only with JP1 read/write, the panel showing the water temperature and no panel key for 10 s; up to 3 tries 10 min apart. The clock job takes its targets from the NTP time before each field, so a job that takes a minute still ends on the current time. Button *Sync spa clock* (MQTT `<base>/cmd/clock` payload `ntp`) sets date and time at once; on the web page the link *Sync from NTP*. State: `bridge_time`, `ntp` (ok/waiting/dns_failed/off), `clock_auto`, `clock_auto_status`. Settings version 7 (`ntp_server`, `clock_auto`; older settings get the defaults), also in the backup file. Host tests: live clock job, backup with the new fields. Measured on the spa 2026-12-20: NTP time valid about 10 s after start; automatic sync after the start read the panel (18:36, 1 min behind) and set 2026-12-20 18:37 in 16 s; button `ntp` set 18:38 in 15 s; switching off in the admin panel ok; an invalid NTP server is rejected (400). Switching on again started the check at once and failed with `not_ready`: plausibly the flash write (twice: admin panel and command) stalled the capture on core 1 and the first press fell into the resync.

## [0.9.8] - 2026-12-20

### Added

- **settings backup and restore** on the System page. *Download settings* saves all settings as `<hostname>-settings.json` (network incl. fixed address, WiFi, MQTT, Home Assistant, admin password; passwords in plain text, keep the file safe). *Restore and reboot* uploads such a file: every field is checked like in the forms (lengths, hostname, topics, device id, port, addresses, passwords at least 8 characters), missing fields keep their current value, unknown fields are ignored, nothing is stored on the first error (message shown). API: `GET /api/settings`, `POST /api/settings` (body = the JSON). Code in `settings_json.cpp` (no Arduino dependencies), host test `test/test_settings.cpp` (round trip incl. quotes, backslashes and a 128-character MQTT password; 11 rejected files). Measured on the device 2026-12-20: download complete (all fields, file name `sundance-bridge-settings.json`); a file with `mqtt_port` 0 rejected with message, settings unchanged; restoring the unchanged backup → ok, reboot, back after about 25 s, bus ok 124/s, MQTT connected, sync ok, a new download identical to the first.

## [0.9.7] - 2026-12-20

### Added

- Footer on every page with the firmware version and a link to github.com/lmaertin/sundance-legacy-panel-decoder. Flashed: footer served, bus ok, 124 frames/s, `queue_drops` 0.

## [0.9.6] - 2026-12-20

### Changed

- Spa clock box laid out again: current clock large on its own line, below it date, time and Set in one row (wraps when narrow); date/time inputs styled like the other fields (dark in dark mode). Flashed: bus ok, 124 frames/s, `queue_drops` 0.

## [0.9.5] - 2026-12-20

### Changed

- The sync result also shows the clock as the panel shows it, e.g. `set 36.0, clock 18:00 (6:00 PM)` (measured after the OTA restart).
- (also) frame queue core 1 -> core 0 enlarged from 32 to 1024 frames (8 s), because core 0 blocks while the web server sends a page; shared CSS served as `/a/app.css` (7.9 KB, cached per version) instead of inline in every page. Cause measured: over this WiFi (-84 dBm) ping with 1400-byte packets loses 20 % (small packets 3 %), so pages of many large TCP segments wait for retransmits (20 KB page 0.06-6.8 s). Measured on 0.9.5: front page 13.2 KB, 8 loads mostly 0.04-0.13 s (one 1.4 s), System/Network 5.9 KB in 0.03 s, `queue_drops` 0 after them (before: +1400), 124 frames/s. Plausible, not measured: the web server waits up to 5 s per unacknowledged chunk, and a send longer than 8 s would trip the watchdog.

## [0.9.4] - 2026-12-20

### Changed

- The Spa clock box on the web page has a date field next to the time field, both filled with this device's date and time when the page loads. Set sends `YYYY-MM-DD HH:MM`; with the date field emptied only the time is set. Flashed with 0.9.5.

## [0.9.3] - 2026-12-20

### Changed

- The sprite is one gzipped file `/i/icons.svg` (12.8 KB, `Cache-Control: immutable`, `?v=<fw>`), loaded once per version instead of 22 PNG requests (with 6 at once the bridge had reset 5-10 of them, measured). Page back to 20.7 KB. Flashed and measured 2026-12-20 (WiFi -84 dBm): sprite valid, 22 symbols, served gzipped; bus ok, 124 frames/s, read_write. Open: larger responses are slow over this WiFi (20 KB page 0.06-6.8 s, sprite 1.2-1.5 s, ping 5-13 ms without loss) and frames are dropped while they are sent (`queue_drops` rises, e.g. 318 -> 1718 after a few page loads).

## [0.9.2] - 2026-12-20

### Added

- Icons as SVG (traced with potrace: keys as stacked grey layers, LCD symbols in the text colour), inline in the page; the PNG routes are gone. Measured on the spa: page 64 KB, 1.5-3.5 s to load, bus frames dropped meanwhile (fps 22-28, `queue_drops` 1707) - inline was a bad idea.

## [0.9.1] - 2026-12-20

### Changed

- Date fields (month, day, year, weekday) no longer count against the safety limit of 60 presses per 10 minutes, so the date can always be set after a power cut (the spa then starts at 2000-01-02, measured, and needs about 50 presses for the date). Hour and minute still count, and a time+date job is capped at 160 WARMER/COOLER presses (worst case about 140). Host test: three date settings from 2000 in a row. Flashed with 0.9.2 on 2026-12-20; not tested on the spa (only matters after a power cut).

## [0.9.0] - 2026-12-20

### Added

- **date.** `<base>/cmd/clock` also takes `YYYY-MM-DD HH:MM` (or with `T`): after the minutes DISPLAY moves to month, day, year and weekday (manual 12.4, plausible; weekday 1 = Sunday … 7 = Saturday, computed by the bridge). Each field is set with the same closed loop (shortest way with wrap-around for month/day/weekday, year straight; 2- or 4-digit year accepted, format not measured). `probe date` walks through all six fields without changing anything; the readings are in `clock_trace` (`[n]` = field n reached, `=v` = displayed number). Home Assistant text *Set spa clock* accepts both forms; the web link is now *Set date and time from this device*. Simulated in the host test. Measured on the spa 2026-12-20: `probe date` read hour 5 (PM), minute 37, month 1, day 2, year `0` (2 digits), weekday 1, i.e. Sun 2000-01-02 (the spa had never been set); the menu closed by itself after the weekday. Set `2026-12-20 17:38`: month 1 → 12 and day 2 → 1 → 31 → 20 wrapped around, result ok after 55 s (about 50 presses). Check with `probe date`: 5 PM, 47 (17:47), month 12, day 20, year 26, weekday 1. Note: setting the date from 2000 uses most of the safety limit of 60 presses per 10 minutes; a command right after it ends with `rate_limit`.

## [0.8.6] - 2026-12-20

### Added

- **sync** (read set temperature and clock). The bus carries both only while the panel shows them, so after a restart they are unknown. Job: WARMER once (the first press only shows the set value, measured), wait until the panel is back to the water temperature, then DISPLAY once (shows the clock, measured); result e.g. `set 28.0, clock 17:09`. Only from the normal display. Triggers: MQTT `<base>/cmd/sync`, Home Assistant button *Read set temp and clock*, web page button in the Display card (read/write only), and automatically after start (replaces the WARMER-only read; runs while set temperature or clock is unknown, up to 3 tries 10 min apart, read/write only). Host test with a simulated panel. Measured on the spa 2026-12-20: automatically after the OTA restart `set 36.0, clock 17:14` (about 25 s after start), again via `/api/cmd?sub=sync` ok.

## [0.8.5] - 2026-12-20

### Changed

- The state field `clock` is 24 h now (`17:09`): the panel shows 12 h, the AM/PM symbol decides (measured: display ` 5:09`, PM on → `17:09`). While neither symbol is on (first frames) the value is not updated. Applies to the web page, the sensor *Spa clock* and the text entity *Set spa clock*.

## [0.8.1–0.8.4] - 2026-12-20

### Fixed

- The menu shows the hour as `' 2.  '` (with a dot) plus AM or PM and the minutes as `'  .16'`; numbers with a dot are accepted now. The spa ignores a WARMER/COOLER press that follows the last change by ~0.2 s, so the bridge pauses 0.8 s after every change (before: the hour swung back and forth, `hour_stuck`). A press without effect is repeated once in the same direction before the direction is reversed. After the minutes were changed the menu did not close by itself (> 20 s, contrary to the manual); one more DISPLAY (month field) and the spa stored the time 5 s later, so the bridge presses DISPLAY once if the menu is still open 7 s after the last key. Without changes the menu closes by itself after 5 s. State field `clock_trace` (diagnosis): keys with time in 0.1 s since the job start and the displayed numbers. Measured: 0:20 → 17:02 (12 hour and 18 minute steps), 17:04 → 17:05 (ok, spa shows 5:05 PM), 17:05 → 17:05 (no press, ok).

## [0.8.0] - 2026-12-20

### Added

- **spa clock.** MQTT `<base>/cmd/clock` with `HH:MM` (24 h) or `probe`; Home Assistant text entity *Set spa clock* (pattern HH:MM); front page Control card box *Spa clock* (time field, "Set to this device's time"); `POST /api/cmd?sub=clock&v=HH:MM`. Sequence from the manual (12.3, plausible): DISPLAY, MODE, DISPLAY opens the hour (12 h with AM/PM), WARMER/COOLER = ±1 h, DISPLAY = minutes, WARMER/COOLER = ±1 min, the spa stores 5 s after the last key. Closed loop: after every press the bridge waits until the displayed number changes (max. 3 s); if it does not move it tries the other direction (no wrap-around), then gives up (`hour_stuck`/`minute_stuck`). Shortest direction first, at most 50 presses, 2 min overall. The DISPLAY-MODE guard is lifted only inside this job. `probe` opens the menu, records what hour and minute look like (result detail, e.g. `hour ' 9' PM, minute '50'`) and changes nothing. Host test with a simulated menu. Not yet tested on the spa: the display format in the menu is unknown, run `probe` first. Syncing with Home Assistant: an automation can publish `{{ now().strftime('%H:%M') }}` to `<base>/cmd/clock` (e.g. nightly, not at 12:00 because of the purge cycle).

## [0.7.3] - 2026-12-20

### Removed

- KEYS echo check removed (switch on the debug page, `/save/echo`, state fields `echo_check` and `echo_errors`, bus state `no_echo`). It never applied to the installed spa (the panel does not echo DATA on KEYS there) and the readback check during presses (KEYS ctrl against KEYS panel) covers injection. The settings field stays for the flash layout and is ignored. Measured after the OTA update: bus ok, 124 frames/s, 0 errors.

## [0.7.2] - 2026-12-20

### Added

- New state fields `target_temp` and `target_pending`. While a set temperature command is queued or running, `target_temp` is its target; otherwise it equals `set_temp`. The thermostat and the number entity show `target_temp`, so Home Assistant keeps the new target at once instead of jumping back to the old and the intermediate set values while the bridge presses Warmer/Cooler. If the job fails, `target_temp` falls back to the set temperature the spa really shows. The sensor *Set temperature* still shows what the panel displays. Same on the front page stepper. Measured on the spa: 31 → 29 °C, the intermediate value 30 showed only in `set_temp`, `target_temp` stayed 29 until the result `ok`.

## [0.7.1] - 2026-12-20

### Added

- Thermostat presets use Home Assistant's built-in names `comfort` (= standard) and `eco` (= economy), so the thermostat card shows icons and translated labels; `<base>/cmd/mode` also accepts `comfort`/`eco`. The select *Heat mode* keeps `standard`/`economy`. In Home Assistant the thermostat shows up as `climate.sundance_880_spa` (device name + entity name, not the `obj_id`).

## [0.7.0] - 2026-12-20

### Added

- **target temperature and heat mode.** Home Assistant gets a **thermostat** (`climate.<device id>_thermostat`, name "Spa"): current temperature = water, target = set temperature (1 °C steps, 26–40 °C, driven with Warmer/Cooler presses through the command queue like the number entity, so the first "show only" press is handled), action `heating`/`idle` from the heater symbol, mode only `heat` (no off switch on this bus), presets `standard`/`economy`. Plus a **select** *Heat mode* (`select.<device id>_heat_mode`). New MQTT command `<base>/cmd/mode` `standard|economy` (job checks the `mode_standard` symbol, up to 3 tries). Safety: MODE is held back for 6 s after any DISPLAY press (panel or injected), because DISPLAY, MODE starts the clock setting or the key lock (manual, plausible); this applies to raw MODE key presses too. Front page Control card: target temperature with − / + (clicks within 0.7 s are combined into one target) and a Standard/Economy selector; `POST /api/cmd?sub=set_temp|mode&v=…`. Measured on the spa 2026-12-20: mode standard → economy → standard, one press each, result ok; set temperature 27 → 28 → 27 ok. The thermostat entity in Home Assistant not yet checked.

## [0.6.0] - 2026-12-20

### Removed

- Analog measurement removed (GP26/GP27 dividers are no longer used; on the perfboard the resistors simply stay unused). JP1 position detected by a path probe every 5 s (`inject`: `read_write`/`read_only`/`unknown`/`fault`; before, `read_only` only appeared after a press that did not arrive). Front page reworked: card *Display* with all LCD symbols as icons, card *Control* only in read/write mode, panel keys as the spa's own key drawings with hover effect. JP1 explanation moved to the System page. Reading the set temperature after start only runs in read/write mode. Icons: `icons/make_icons.py` (ImageMagick) cleans the edges of the key drawings (semi-transparent edge pixels get the outline colour, so no light halo on dark pages) and turns the LCD symbols into alpha masks that take the text colour; about 88 KB in flash. Flashed over the network on 2026-12-20, measured on the spa with JP1 on G-C: `inject` = `read_write`, one probe every 5 s, 124 frames/s, `ctrl_mismatch` 0, icons served. Read-only (C-P) not yet checked on the device.

## [0.5.5/0.5.6] - 2026-12-19

### Added

- **command queue** (`cmd_queue.h`). Commands from Home Assistant and the admin panel are queued and run one after the other with 0.8 s pause, because the spa takes only one press at a time. Key presses keep their order (WARMER twice = two presses, also for setting the clock). Set temperature: only the latest target counts; a running set-temperature job is retargeted (HA's +/- sends every step). Switches: latest wanted state per switch. At most 8 queued commands (more: result `queue_full`), entries older than 30 s are dropped (`expired`). Measured: WARMER 2x back to back = +1 °C after the display press; set_temp 31, 30, 29 within 0.5 s → one result, ends at 29; 10 Display presses at once → 9 run about 1 s apart, 1 `queue_full`. Front page buttons wait up to 15 s for their result.

## [0.5.4] - 2026-12-19

### Changed

- Home Assistant number *Set target temperature* steps 1.0 °C (`TEMP_STEP`, one WARMER/COOLER press = 1 °C, measured). After start the bridge reads the set temperature once by pressing WARMER one time (the first press only shows the set value; only while the panel shows the water temperature, no panel key for 10 s; up to 3 tries 10 min apart). `fps` is reported from the second 2 s window on (the first one was partial, HA showed ~15/s after a reboot).

## [0.5.3] - 2026-12-19

### Fixed

- Input checks for every field with a limit. The browser shows the length (counted in bytes like the firmware, umlauts count 2) and an error under the field and blocks saving; there is no silent truncation any more (`maxlength` removed, it cut pasted text). The server checks every limit too and names the field ("MQTT user is too long: 40 characters, at most 32 allowed"). Fixed: the discovery prefix allowed 47 characters but only 32 were stored.

## [0.5.0–0.5.2] - 2026-12-19

### Added

- MQTT passwords up to 128 characters (settings version 6; Home Assistant's generated passwords are 64). State field `mqtt_rc` (PubSubClient state, -10 = broker name not resolved), shown on the front page. Debug `GET /api/resolve?name=<host>` shows how the bridge resolves a name and which DNS server it uses. Bare names like `homeassistant` only work if the DNS server from DHCP resolves them; otherwise use the full name (e.g. `homeassistant.fritz.box`) or the IP.

## [0.4.8 / 0.4.9] - 2026-12-19

### Added

- Front page **Monitor & Control** (`/`): spa values, symbols, key buttons grouped (temperature, jets/blower, display, menu), recent keys, short bus and network tables. `/control` redirects there. Jets/blower buttons are highlighted while the symbol is on.
- Buttons give feedback: disabled and pulsing while the press runs, then green (`ok`) or red (error, rejected, no answer within 15 s) for 1.5 s.
- WiFi liveness: the gateway is pinged every 30 s (`wifi_ping_ms` in the state); after 4 misses in a row (only if it ever answered) the WiFi connection is restarted (`wifi_restarts`). Reason: on 2026-12-19 the bridge was unreachable for minutes without the watchdog firing (the user power-cycled it).
- `/api/info` reports `reset_reason` (power_on, watchdog, … ; an OTA update shows as watchdog).

### Changed

- KEYS echo check and the echo/implausible/resync/stall/queue counters moved to page **Debug**.

## [0.4.7] - 2026-12-19

### Added

- Buttons on page *Control* (`POST /api/key?name=<key>`), result as `last_result` in `/api/state`.
- Debug: `/api/debug?gp7=1` drives GP7 for 30 us in the bus pause and reads KEYS ctrl back (static path test); `/api/debug?inj=9` (or 13) injects Display (Invert) in the recorded waveform.
- First presses on the spa (JP1 G-C): Display and Invert `ok`, no errors.

### Fixed

- Injection timing fixed (measured 2026-12-19): the next STB follows the last display clock after only 0.2-6 us, too fast for core 1, so presses landed one frame late (`not_seen`). Readback and the word for the next frame are now handled right after the 16 key clocks, in the ~7.4 ms pause; the echo comparison stays at the end of the frame. The injection PIO waits for STB high (still high after 0.6 us, filters 40 ns glitches) and then its falling edge.

## [0.3.9] - 2026-12-19

### Changed

- Injection is always on; the switch on page *Control* and the reboot are gone. Jumper JP1 alone decides: **G-C** = presses reach the controller, **C-P** = read only. A press with JP1 on C-P ends with `not_seen` and the state `inject: read_only` (no fault lock; a good press clears it). Home Assistant always gets the buttons and switches.
- Readback mismatches without a press (KEYS ctrl differs from KEYS panel, e.g. JP1 pulled) no longer lock injection; new presses are held back for 1 s after the last mismatch. A wrong readback during a press (extra bits, changed echo, or not seen after earlier good frames) still locks until reboot.
- The `inject` field in the settings is kept for compatibility and ignored.

## [0.3.8] - 2026-12-19

### Added

- `key_log` entries carry `ctrl`: the key bit was also seen on KEYS ctrl (GP4).

### Changed

- KEYS echo check is a setting (page *Control*, default off, no reboot). On this spa the panel does not copy DATA onto KEYS during the display bits (measured 2026-12-19), so with the check on every frame would count as an error. Off: `bus_ok` only needs plausible frames; echo mismatches are still counted as information. The readback check during injection (KEYS ctrl vs. KEYS panel) is unchanged. Settings version 5 (older versions migrate with the check off).
- The compile-time switch `SUNDANCE_INJECT_ALLOWED` is gone; whether key presses reach the controller is decided by jumper JP1.

## [0.3.6 / 0.3.7] - 2026-12-19

### Added

- `key_log` in `/api/state` and the MQTT state: the last 12 key presses over all 16 key bits (unknown positions as `bit N`), with age and hold time; shown as "Recent keys" on the status page.
- `wifi_rssi` (dBm) and `wifi_quality` (%) in the state (null in LAN mode); Home Assistant discovery adds the diagnostic sensors "WiFi signal" and "WiFi quality" in WiFi mode. The state is published on change and at least every 30 s.

## [0.3.2] - 2026-12-19

### Fixed

- Resync after a gap > 2 ms discarded every frame (the pause after the 16 key clocks is 7.66 ms); frames now 124/s (measured).

## [0.2.0] - 2026-12-19

### Added

- Firmware update over the network: upload in the admin panel, `POST /api/update`, `GET /api/info`, `ota.sh`; 1 MB filesystem layout (measured 0.2.0 → 0.2.2, settings kept).

## [0.1.0] - 2026-12-13

### Added

- First version: PIO capture on core 1, state, MQTT with Home Assistant discovery, WiFi or W5500 LAN, admin panel with setup access point, settings in flash, host tests.
