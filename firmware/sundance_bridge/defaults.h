// Firmware defaults. No credentials here: network, MQTT, Home Assistant and the admin password are
// set in the admin panel and stored in flash. These values apply on first start and after "reset settings".
#pragma once

// ---------------------------------------------------------------- Injection
// Injection is switched on and off in the admin panel (page "Control"); default off. While off,
// the Pico only listens: GP7 (INJECT) is held low via GPIO, the injection PIO is not loaded,
// Home Assistant gets no buttons/switches, commands are answered with "inject_off".
// Switch it on only after building the adapter with the gate and the jumper on "G-C"
// (docs/hardware_controller.md, section 6, step 4); test with DISPLAY/INVERT first.

// Limits for the set temperature from Home Assistant (degrees Celsius)
#define TEMP_MIN 26.0f
#define TEMP_MAX 40.0f
// one WARMER/COOLER press changes the set value by 1.0 C on this spa (measured 2026-12-19; manual: one degree;
// range on this spa 26-40 C (user 2026-12-19; manual says minimum 27 C, 26.0 was reached, measured))
#define TEMP_STEP 1.0f

// ---------------------------------------------------------------- Network defaults
#define NET_WIFI 0                    // network interface: WiFi only
#define NET_LAN 1                     // network interface: W5500 LAN only (WiFi stays off, also no setup AP)
#define DEFAULT_NET_MODE NET_WIFI
#define DEFAULT_WIFI_SSID ""          // empty -> setup access point right after start
#define DEFAULT_WIFI_PASS ""
#define DEFAULT_HOSTNAME "sundance-bridge"   // DHCP is on by default

// ---------------------------------------------------------------- Setup access point / admin panel
// WiFi mode: if WiFi has not connected for SETUP_AP_AFTER_S seconds (or no SSID is set), the Pico
// opens its own WiFi SETUP_AP_SSID with the admin password. Admin panel: http://192.168.4.1 there,
// otherwise http://<ip of the Pico>. Login ADMIN_USER / admin password.
#define SETUP_AP_SSID "sundance-setup"
#define DEFAULT_ADMIN_PASS "sundance880"   // also the AP password, at least 8 characters
#define ADMIN_USER "admin"
#define SETUP_AP_AFTER_S 120

// ---------------------------------------------------------------- MQTT / Home Assistant
#define DEFAULT_MQTT_HOST ""          // empty -> no MQTT until set in the admin panel
#define DEFAULT_MQTT_PORT 1883
#define DEFAULT_MQTT_USER ""
#define DEFAULT_MQTT_PASS ""
#define DEFAULT_MQTT_BASE "sundance"  // base topic: sundance/state, sundance/status, sundance/cmd/...
#define DEFAULT_NTP_SERVER "pool.ntp.org"  // time for the spa clock (e.g. fritz.box if the router serves NTP)
#define DEFAULT_CLOCK_AUTO 0                  // 1 = set the spa clock from NTP automatically (after start and daily)
#define DEFAULT_CLOCK_AUTO_MIN (3 * 60 + 30)  // daily sync at 03:30 (minutes after midnight; not 12:00: filter cycle)
#define CLOCK_TZ "CET-1CEST,M3.5.0,M10.5.0/3"  // POSIX time zone: Europe/Berlin with daylight saving time
#define DEFAULT_HA_PREFIX "homeassistant"   // Home Assistant discovery prefix
#define DEFAULT_DEVICE_ID "sundance880"     // entity ids: sensor.sundance880_water_temp, ...
#define DEFAULT_DEVICE_NAME "Sundance 880"
