# Plan: firmware updates over the network (OTA)

Status: step 1 implemented in version 0.2.0 (2026-12-19: upload page, `POST /api/update`, `GET /api/info`, `firmware/ota.sh`; see README) and used for every update since (measured over WiFi). Step 2 planned and untested; it is based on the
documentation and examples of the Arduino-Pico core 6.5.0 (`HTTPUpdate`, `Updater`, `PicoOTA`, `HTTPUpdateServer`, `LittleFS`).

## Step 1: upload page (local, no GitHub)

- Admin panel, page *System*: "Firmware update" with a file upload of a `.bin` (built by `arduino-cli compile`).
- The image is written to a LittleFS file, checked, then the bridge reboots and `PicoOTA` copies it into place.
- Refused while a key press is being injected (same rule as saving settings).
- No HTTPS, no GitHub, no signature needed; access is protected by the admin login.

## Step 2: updates from GitHub Releases

1. *System* page: "Check for updates" asks the GitHub API for the latest release
   (`https://api.github.com/repos/<owner>/<repo>/releases/latest`) and compares its tag with the firmware version (`FW_VERSION` in `version.h`).
2. "Install" downloads the `.bin` asset into LittleFS, checks it, reboots; `PicoOTA` installs it. Settings are kept.
3. Optional: MQTT `update` entity in Home Assistant (shows an available update, installs on request).

Requirements:

- **Public repository with releases.** The firmware is public in this repository; releases with `.bin` assets do not exist yet.
- **HTTPS with redirects.** GitHub serves only over TLS and redirects asset downloads to another host; use `WiFiClientSecure` (BearSSL in the core) and follow redirects.
- **Signed images.** The Pico keeps a public key and installs only images signed with the private key, independent of where the file comes from. The core's `Updater` supports signature checks (plausible, not tested here). Keep the private key out of the repo.
- **Flash layout.** Firmware is about 470 KB, flash is 4 MB, with 1 MB LittleFS (`flash=4194304_1048576`, already used since 2026-12-19; settings survived the switch, measured).

Limits:

- No automatic rollback: if a new image does not start, only USB with BOOTSEL helps. The RP2350 supports A/B partitions with rollback, but that is much more work and not ready-made in the Arduino core.
- Capture pauses for a few seconds during the reboot.
- Same version check and signing for step 1 uploads once step 2 exists.
