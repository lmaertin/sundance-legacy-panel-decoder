// Host test for settings backup/restore (settings_json.cpp)
#include <stdio.h>
#include <string.h>
#include "../sundance_bridge/settings.h"
#include "../sundance_bridge/defaults.h"
using namespace settings;
static int fails = 0;
#define CHECK(c, ...) do { if (!(c)) { fails++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

int main() {
  Settings a = {};
  a.net_mode = NET_WIFI; a.dhcp = 0;
  uint8_t ip[4] = {192, 168, 178, 83}, m[4] = {255, 255, 255, 0}, g[4] = {192, 168, 178, 1};
  memcpy(a.ip, ip, 4); memcpy(a.mask, m, 4); memcpy(a.gw, g, 4);
  strcpy(a.hostname, "sundance-bridge"); strcpy(a.wifi_ssid, "My \"WiFi\" \\ net"); strcpy(a.wifi_pass, "pa\tss word!");
  strcpy(a.mqtt_host, "homeassistant.fritz.box"); a.mqtt_port = 1883; strcpy(a.mqtt_user, "homeassistant");
  memset(a.mqtt_pass, 'x', 128); a.mqtt_pass[128] = 0; a.mqtt_pass[5] = '"';
  strcpy(a.mqtt_base, "sundance"); a.ha_discovery = 1; strcpy(a.ha_prefix, "homeassistant");
  strcpy(a.device_id, "sundance880"); strcpy(a.device_name, "Sundance 880"); strcpy(a.admin_pass, "sundance880"); strcpy(a.ntp_server, "fritz.box"); a.clock_auto = 1; a.clock_auto_min = 4 * 60 + 15;
  char buf[1400], err[96];
  size_t n = to_json(a, buf, sizeof buf);
  CHECK(n < sizeof buf, "export fits (%zu)", n);
  Settings base = {}, b;
  bool ok = from_json(buf, base, b, err, sizeof err);
  CHECK(ok, "round trip (%s)", err);
  CHECK(ok && !memcmp(&a, &b, sizeof a), "round trip equal");
  // partial file keeps the other fields
  ok = from_json("{\"format\":\"sundance-bridge-settings\",\"mqtt_port\":1884}", a, b, err, sizeof err);
  CHECK(ok && b.mqtt_port == 1884 && !strcmp(b.wifi_pass, a.wifi_pass), "partial (%s)", err);
  // rejected
  const char* bad[] = {
      "", "[]", "{\"mqtt_port\":1883}", "{\"format\":\"sundance-bridge-settings\",\"mqtt_port\":70000}",
      "{\"format\":\"sundance-bridge-settings\",\"hostname\":\"-x\"}",
      "{\"format\":\"sundance-bridge-settings\",\"admin_pass\":\"short\"}",
      "{\"format\":\"sundance-bridge-settings\",\"device_id\":\"Bad Id\"}",
      "{\"format\":\"sundance-bridge-settings\",\"ip\":\"1.2.3\"}",
      "{\"format\":\"sundance-bridge-settings\",\"wifi_ssid\":\"0123456789012345678901234567890123\"}",
      "{\"format\":\"sundance-bridge-settings\",\"net\":\"both\"}",
      "{\"format\":\"sundance-bridge-settings\",\"ntp_server\":\"bad server\"}",
      "{\"format\":\"sundance-bridge-settings\",\"clock_auto\":2}",
      "{\"format\":\"sundance-bridge-settings\",\"clock_auto_time\":\"25:00\"}",
      "{\"format\":\"sundance-bridge-settings\",\"hostname\":\"abc",
  };
  for (const char* j : bad) {
    ok = from_json(j, a, b, err, sizeof err);
    CHECK(!ok, "rejects %s", j);
    if (!ok) printf("  rejected: %-60.60s -> %s\n", j, err);
  }
  printf(fails ? "%d settings FAILURES\n" : "settings tests ok\n", fails);
  return fails ? 1 : 0;
}
