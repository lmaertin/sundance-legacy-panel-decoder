# Plan: firmware updates over the network (OTA)

Status: step 1 implemented in version 0.2.0 (2026-12-19: upload page, `POST /api/update`, `GET /api/info`, `firmware/ota.sh`; see README). Step 1 tested over WiFi on 2026-12-19 (see README, section Open). Step 2 planned and untested; it is based on the
documentation and examples of the Arduino-Pico core 6.5.0 (`HTTPUpdate`, `Updater`, `PicoOTA`, `HTTPUpdateServer`, `LittleFS`).

## Step 1: upload page (local, no GitHub)

- Admin panel, page *System*: "Firmware update" with a file upload of a `.bin` (built by `arduino-cli compile`).
- The image is written to a LittleFS file, checked, then the bridge reboots and `PicoOTA` copies it into place.
- Refused while a key press is being injected (same rule as saving settings).
- No HTTPS, no GitHub, no signature needed; access is protected by the admin login.

## Step 2: updates from GitHub Releases

1. *System* page: "Check for updates" asks the GitHub API for the latest release
   (`https://api.github.com/repos/<owner>/<repo>/releases/latest`) and compares its tag with the firmware version (`kFw` in `net.cpp`).
2. "Install" downloads the `.bin` asset into LittleFS, checks it, reboots; `PicoOTA` installs it. Settings are kept.
3. Optional: MQTT `update` entity in Home Assistant (shows an available update, installs on request).

Requirements:

- **Public repository with releases.** The firmware is not published so far. A private repo would need an access token on the Pico: not recommended.
- **HTTPS with redirects.** GitHub serves only over TLS and redirects asset downloads to another host; use `WiFiClientSecure` (BearSSL in the core) and follow redirects.
- **Signed images.** The Pico keeps a public key and installs only images signed with the private key, independent of where the file comes from. The core's `Updater` supports signature checks (plausible, not tested here). Keep the private key out of the repo.
- **Flash layout.** Firmware is about 440 KB, flash is 4 MB. Select a filesystem of about 1 MB in the board options (Flash Size). This changes the flash layout: the stored settings may be lost once (not checked), so plan one re-setup.

Limits:

- No automatic rollback: if a new image does not start, only USB with BOOTSEL helps. The RP2350 supports A/B partitions with rollback, but that is much more work and not ready-made in the Arduino core.
- Capture pauses for a few seconds during the reboot.
- Same version check and signing for step 1 uploads once step 2 exists.
