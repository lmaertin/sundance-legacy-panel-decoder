#include "settings.h"
#include <Arduino.h>
#include <EEPROM.h>
#include <string.h>
#include <ctype.h>
#include "defaults.h"

namespace settings {

Settings cfg = {};
bool from_flash = false;

static constexpr uint32_t kMagic = 0x53443838;  // "SD88"
static constexpr uint16_t kVersion = 8;   // 3 = without "inject", 4 = without "echo_check" (migrated in load())

struct Stored {
  uint32_t magic;
  uint16_t version;
  uint16_t size;
  Settings s;
  uint32_t crc;
};
static_assert(sizeof(Stored) <= 1024, "settings must fit the 1 KB EEPROM area");

static uint32_t fnv1a(const void* p, size_t n) {
  const uint8_t* b = (const uint8_t*)p;
  uint32_t h = 2166136261u;
  for (size_t i = 0; i < n; i++) { h ^= b[i]; h *= 16777619u; }
  return h;
}

static void copy(char* dst, size_t n, const char* src) {
  strncpy(dst, src, n - 1);
  dst[n - 1] = 0;
}

static void defaults(Settings& s) {
  memset(&s, 0, sizeof s);
  s.net_mode = DEFAULT_NET_MODE;
  s.dhcp = 1;
  copy(s.hostname, sizeof s.hostname, DEFAULT_HOSTNAME);
  copy(s.mqtt_base, sizeof s.mqtt_base, DEFAULT_MQTT_BASE);
  s.ha_discovery = 1;
  copy(s.ha_prefix, sizeof s.ha_prefix, DEFAULT_HA_PREFIX);
  copy(s.device_id, sizeof s.device_id, DEFAULT_DEVICE_ID);
  copy(s.device_name, sizeof s.device_name, DEFAULT_DEVICE_NAME);
  copy(s.wifi_ssid, sizeof s.wifi_ssid, DEFAULT_WIFI_SSID);
  copy(s.wifi_pass, sizeof s.wifi_pass, DEFAULT_WIFI_PASS);
  copy(s.mqtt_host, sizeof s.mqtt_host, DEFAULT_MQTT_HOST);
  s.mqtt_port = DEFAULT_MQTT_PORT;
  copy(s.mqtt_user, sizeof s.mqtt_user, DEFAULT_MQTT_USER);
  copy(s.mqtt_pass, sizeof s.mqtt_pass, DEFAULT_MQTT_PASS);
  copy(s.admin_pass, sizeof s.admin_pass, DEFAULT_ADMIN_PASS);
  copy(s.ntp_server, sizeof s.ntp_server, DEFAULT_NTP_SERVER);
  s.clock_auto = DEFAULT_CLOCK_AUTO;
  s.clock_auto_min = DEFAULT_CLOCK_AUTO_MIN;
}

static void terminate(Settings& s) {  // never trust strings read from flash
  s.wifi_ssid[sizeof s.wifi_ssid - 1] = 0;
  s.wifi_pass[sizeof s.wifi_pass - 1] = 0;
  s.mqtt_host[sizeof s.mqtt_host - 1] = 0;
  s.mqtt_user[sizeof s.mqtt_user - 1] = 0;
  s.mqtt_pass[sizeof s.mqtt_pass - 1] = 0;
  s.mqtt_pass_v5[sizeof s.mqtt_pass_v5 - 1] = 0;
  s.admin_pass[sizeof s.admin_pass - 1] = 0;
  s.hostname[sizeof s.hostname - 1] = 0;
  s.mqtt_base[sizeof s.mqtt_base - 1] = 0;
  s.ha_prefix[sizeof s.ha_prefix - 1] = 0;
  s.device_id[sizeof s.device_id - 1] = 0;
  s.device_name[sizeof s.device_name - 1] = 0;
  s.ntp_server[sizeof s.ntp_server - 1] = 0;
  if (s.net_mode != NET_WIFI && s.net_mode != NET_LAN) s.net_mode = DEFAULT_NET_MODE;
  if (!valid_hostname(s.hostname)) copy(s.hostname, sizeof s.hostname, DEFAULT_HOSTNAME);
  if (!valid_topic(s.mqtt_base)) copy(s.mqtt_base, sizeof s.mqtt_base, DEFAULT_MQTT_BASE);
  if (!valid_topic(s.ha_prefix)) copy(s.ha_prefix, sizeof s.ha_prefix, DEFAULT_HA_PREFIX);
  if (!valid_id(s.device_id)) copy(s.device_id, sizeof s.device_id, DEFAULT_DEVICE_ID);
  if (!s.device_name[0]) copy(s.device_name, sizeof s.device_name, DEFAULT_DEVICE_NAME);
  if (!s.dhcp && (!s.ip[0] || !s.mask[0])) s.dhcp = 1;  // incomplete static address -> DHCP
  if (strlen(s.admin_pass) < 8) strcpy(s.admin_pass, DEFAULT_ADMIN_PASS);
  if (s.inject > 1) s.inject = 0;
  if (s.echo_check > 1) s.echo_check = 0;
  if (s.clock_auto > 1) s.clock_auto = DEFAULT_CLOCK_AUTO;
  if (s.clock_auto_min >= 1440) s.clock_auto_min = DEFAULT_CLOCK_AUTO_MIN;
}

void load() {
  EEPROM.begin(1024);
  defaults(cfg);
  from_flash = false;
  // Header: magic, version, size; then `size` bytes of Settings, then the CRC over them.
  // Older versions are a prefix of the current struct (new fields only at the end).
  uint32_t magic;
  uint16_t version, size;
  EEPROM.get(0, magic);
  EEPROM.get(4, version);
  EEPROM.get(6, size);
  const size_t off = offsetof(Stored, s);
  if (magic != kMagic || version < 3 || version > kVersion || size > sizeof(Settings) || size < 64) return;
  if (version == kVersion && size != sizeof(Settings)) return;
  static uint8_t buf[sizeof(Settings)];
  for (size_t i = 0; i < size; i++) buf[i] = EEPROM.read(off + i);
  uint32_t crc;
  EEPROM.get(off + (version == kVersion ? offsetof(Stored, crc) - off : ((size + 3) & ~3u)), crc);
  if (crc != fnv1a(buf, size)) return;
  memcpy(&cfg, buf, size);
  if (version < 4) cfg.inject = 0;  // never switch injection on by migration
  if (version < 5) cfg.echo_check = 0;
  if (version < 6) { memcpy(cfg.mqtt_pass, cfg.mqtt_pass_v5, sizeof cfg.mqtt_pass_v5); cfg.mqtt_pass_v5[0] = 0; }
  if (version < 7) { copy(cfg.ntp_server, sizeof cfg.ntp_server, DEFAULT_NTP_SERVER); cfg.clock_auto = DEFAULT_CLOCK_AUTO; }
  if (version < 8) cfg.clock_auto_min = DEFAULT_CLOCK_AUTO_MIN;
  terminate(cfg);
  from_flash = true;
}

bool save(const Settings& s) {
  Stored st = {};
  st.magic = kMagic;
  st.version = kVersion;
  st.size = sizeof(Settings);
  st.s = s;
  terminate(st.s);
  st.crc = fnv1a(&st.s, sizeof st.s);
  EEPROM.put(0, st);
  return EEPROM.commit();
}

// valid_hostname, valid_topic, valid_id: settings_json.cpp (no Arduino dependencies, host-tested)

bool clear() {
  Stored st = {};
  EEPROM.put(0, st);
  return EEPROM.commit();
}

}  // namespace settings
