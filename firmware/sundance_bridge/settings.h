// Settings stored in flash (EEPROM emulation), set in the admin panel. defaults.h provides the defaults.
#pragma once
#include <stddef.h>
#include <stdint.h>

namespace settings {

struct Settings {
  // --- network
  uint8_t net_mode;           // NET_WIFI or NET_LAN, never both
  uint8_t dhcp;               // 1 = DHCP, 0 = static address below
  uint8_t ip[4], mask[4], gw[4], dns[4];
  char hostname[33];          // DHCP hostname and MQTT client id
  char wifi_ssid[33];
  char wifi_pass[64];
  // --- MQTT
  char mqtt_host[64];         // empty = MQTT off
  uint16_t mqtt_port;
  char mqtt_user[33];         // empty = no login
  char mqtt_pass_v5[64];      // up to version 5 (63 characters max), moved to mqtt_pass in load()
  char mqtt_base[48];         // base topic, e.g. "sundance" -> sundance/state, sundance/cmd/...
  // --- Home Assistant
  uint8_t ha_discovery;       // 1 = publish discovery
  char ha_prefix[33];         // discovery prefix, usually "homeassistant"
  char device_id[33];         // unique id of the device; entity ids become <device_id>_<value>
  char device_name[33];       // device name shown in Home Assistant
  // --- admin
  char admin_pass[64];        // admin panel and setup AP, at least 8 characters
  // --- added in version 4 (keep new fields at the end, see load())
  uint8_t inject;             // 1 = key injection on (takes effect after a reboot)
  // --- added in version 5
  uint8_t echo_check;         // unused since 0.7.3 (KEYS echo check removed); kept for the flash layout
  // --- added in version 6
  char mqtt_pass[129];        // MQTT password, up to 128 characters (Home Assistant generates 64)
  // --- added in version 7
  char ntp_server[64];        // NTP server (name or address) for the spa clock
  uint8_t clock_auto;         // 1 = set the spa clock from NTP after start and daily at clock_auto_min
  // --- added in version 8
  uint16_t clock_auto_min;    // daily sync time, minutes after midnight (local time)
};

extern Settings cfg;          // active settings (stored, otherwise defaults.h)
extern bool from_flash;       // true if cfg was loaded from flash

void load();                  // call once in setup(), before net::begin()
// Writing flash stalls core 1 for a few ms (capture loses a few frames and resyncs).
// Only call while no key press is being injected.
bool save(const Settings& s);
bool clear();                 // back to the defaults.h values

// Validation (also used by the admin panel)
bool valid_hostname(const char* s);   // 1-32 chars, letters, digits, '-', not starting/ending with '-'
bool valid_topic(const char* s);      // 1-47 chars, no '+', '#', spaces, no leading/trailing '/'
bool valid_id(const char* s);         // 1-32 chars, a-z, 0-9, '_'
bool valid_ntp(const char* s);        // NTP server: 1-63 letters, digits, '.', '-'
bool plain_text(const char* s);       // no quotes, backslashes or control characters (used inside JSON)

// Backup and restore (settings_json.cpp). to_json writes all fields, passwords included (a restore must
// bring the bridge back on the network). from_json starts from `base`, takes every known key, checks it like
// the admin panel does and returns false with a message in err on the first problem; unknown keys are ignored.
size_t to_json(const Settings& s, char* out, size_t n);
bool from_json(const char* json, const Settings& base, Settings& out, char* err, size_t errn);

}  // namespace settings
