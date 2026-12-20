#include "net.h"
#include <Arduino.h>
#include <WiFi.h>
#include <SPI.h>
#include <W5500lwIP.h>
#include <PubSubClient.h>
#include <DNSServer.h>
#include <LEAmDNS.h>
#include "bus.h"
#include "clock_sync.h"
#include "settings.h"
#include "defaults.h"
#include "version.h"

namespace net {

static const char* kFw = FW_VERSION;
static WiFiClient tcp;
static PubSubClient mqtt(tcp);
static Wiznet5500lwIP eth(17);  // CS GP17, SPI0: GP16 MISO, GP18 SCK, GP19 MOSI (section 8)
static enum { LINK_NONE, LINK_WIFI, LINK_LAN, LINK_AP } link = LINK_NONE;
static CommandHandler handler = nullptr;
static uint32_t t_mqtt_try = 0, t_wifi_try = 0, t_wifi_ok = 0, t_ap = 0, t_lan_try = 0;
// WiFi liveness: WiFi.status() can stay "connected" while nothing gets through (2026-12-19 the bridge was
// unreachable for minutes without rebooting). Ping the gateway every 30 s; after 4 misses in a row
// (and only if it ever answered) restart the WiFi connection.
static uint32_t t_ping = 0, wifi_restarts = 0;
static uint8_t ping_fail = 0;
static bool ping_seen = false;
static int ping_ms = -1;
static int mqtt_rc = 0;          // PubSubClient state after the last connect attempt; -10 = broker name not resolved
static bool mqtt_dns_ok = false;
static bool eth_up = false;  // W5500 found and lwIP interface started
static char ip[20] = "";
static DNSServer dns;     // setup AP: answers every name with our address (captive portal)
static bool dns_on = false;
static bool mdns_on = false;  // <hostname>.local on the home network (WiFi or LAN), started once an address is there

// ---------------------------------------------------------------- WiFi scan
struct ScanNet { char ssid[33]; int8_t rssi; bool enc; };
static ScanNet nets[24];
static int n_nets = 0;
static bool scanning = false, scanned = false;
static uint32_t t_scan = 0;

static void collect(int n) {  // copy the driver's list: one entry per SSID (strongest), sorted by signal
  n_nets = 0;
  for (int i = 0; i < n; i++) {
    const char* id = WiFi.SSID(i);
    if (!id || !id[0]) continue;  // hidden networks
    int8_t r = (int8_t)WiFi.RSSI(i);
    bool enc = WiFi.encryptionType(i) != ENC_TYPE_NONE;
    int k = 0;
    while (k < n_nets && strncmp(nets[k].ssid, id, 32)) k++;
    if (k < n_nets) {
      if (r > nets[k].rssi) { nets[k].rssi = r; nets[k].enc = enc; }
      continue;
    }
    if (n_nets == (int)(sizeof nets / sizeof nets[0])) {  // full: replace the weakest if this one is stronger
      int w = 0;
      for (int j = 1; j < n_nets; j++) if (nets[j].rssi < nets[w].rssi) w = j;
      if (r <= nets[w].rssi) continue;
      k = w;
    } else k = n_nets++;
    strncpy(nets[k].ssid, id, 32);
    nets[k].ssid[32] = 0;
    nets[k].rssi = r;
    nets[k].enc = enc;
  }
  for (int i = 1; i < n_nets; i++)  // insertion sort, strongest first
    for (int j = i; j > 0 && nets[j].rssi > nets[j - 1].rssi; j--) { ScanNet t = nets[j]; nets[j] = nets[j - 1]; nets[j - 1] = t; }
  scanned = true;
}

bool scan_start() {
  if (settings::cfg.net_mode == NET_LAN) return false;
  if (scanning) return true;
  int r = WiFi.scanNetworks(true);
  if (r >= 0) collect(r);  // finished at once (or could not start: keep the old list)
  else { scanning = true; t_scan = millis(); }
  return true;
}

static void scan_poll() {
  if (!scanning) return;
  int r = WiFi.scanComplete();
  if (r >= 0) { collect(r); scanning = false; }
  else if (millis() - t_scan > 15000) scanning = false;
}

int scan_json(char* out, size_t size) {
  int n = 0;
  auto add = [&](const char* fmt, auto... args) {
    if (n < (int)size) n += snprintf(out + n, size - n, fmt, args...);
  };
  const char* st = settings::cfg.net_mode == NET_LAN ? "off" : scanning ? "running" : scanned ? "done" : "none";
  add("{\"state\":\"%s\",\"nets\":[", st);
  for (int i = 0; i < n_nets; i++) {
    char e[70];  // JSON-escaped SSID; control characters become '?'
    int m = 0;
    for (const char* c = nets[i].ssid; *c && m < (int)sizeof e - 3; c++) {
      if (*c == '"' || *c == '\\') e[m++] = '\\';
      e[m++] = (unsigned char)*c < 32 ? '?' : *c;
    }
    e[m] = 0;
    add("%s{\"ssid\":\"%s\",\"rssi\":%d,\"enc\":%s}", i ? "," : "", e, nets[i].rssi, nets[i].enc ? "true" : "false");
  }
  add("]}");
  return n < (int)size ? n : (int)size - 1;
}

const char* link_name() {
  return link == LINK_WIFI ? "wifi" : link == LINK_LAN ? "lan" : link == LINK_AP ? "ap" : "none";
}
const char* ip_address() { return ip; }
bool setup_ap() { return link == LINK_AP; }
bool has_ip() {
  if (link == LINK_WIFI) return WiFi.status() == WL_CONNECTED;
  if (link == LINK_LAN) return eth_up && eth.connected();
  return link == LINK_AP;
}
bool mqtt_connected() { return mqtt.connected(); }

// "<base>/<suffix>" from the configured base topic
static const char* topic(const char* suffix) {
  static char t[2][96];
  static int i = 0;
  i ^= 1;
  snprintf(t[i], sizeof t[i], "%s/%s", settings::cfg.mqtt_base, suffix);
  return t[i];
}

static IPAddress ipa(const uint8_t a[4]) { return IPAddress(a[0], a[1], a[2], a[3]); }
static IPAddress dns_or_gw() {
  const settings::Settings& c = settings::cfg;
  return c.dns[0] ? ipa(c.dns) : ipa(c.gw);
}

// ---------------------------------------------------------------- Connection
// Exactly one interface is used (settings: net_mode). In LAN mode the WiFi functions are never
// called: no WiFi connection and no setup AP.

// LAN: start the W5500 (non-blocking; DHCP/link are checked in loop()). Retried every 30 s
// if no module answers.
static void start_lan() {
  link = LINK_LAN;
  t_lan_try = millis();
  pinMode(20, OUTPUT);  // W5500 RST
  digitalWrite(20, LOW);
  delay(5);
  digitalWrite(20, HIGH);
  delay(100);
  SPI.setRX(16);
  SPI.setSCK(18);
  SPI.setTX(19);
  eth.setHostname(settings::cfg.hostname);
  if (!settings::cfg.dhcp) {
    const settings::Settings& c = settings::cfg;
    eth.config(ipa(c.ip), ipa(c.gw), ipa(c.mask), dns_or_gw());
  }
  eth_up = eth.begin();  // false: no module plugged in
}

// Own access point for the admin panel (setup), used when WiFi does not connect.
// With the AP a DNS server answers every name with the AP address, so phones and laptops open the
// admin panel by themselves after joining (captive portal; web.cpp redirects to the network page).
static void start_ap() {  // WiFi mode only
  if (mqtt.connected()) mqtt.disconnect();
  WiFi.disconnect();
  scanning = false;
  // list nearby networks once before the AP takes the radio (~3 s); asynchronous with the watchdog
  // fed, because start_ap() also runs from loop() and a blocking scan can take up to 10 s
  int r = WiFi.scanNetworks(true);
  uint32_t t0 = millis();
  while (r < 0 && millis() - t0 < 6000) {
    rp2040.wdt_reset();
    delay(50);
    r = WiFi.scanComplete();
  }
  if (r >= 0) collect(r);
  WiFi.mode(WIFI_AP);
  WiFi.softAP(SETUP_AP_SSID, settings::cfg.admin_pass);
  link = LINK_AP;
  t_ap = millis();
  snprintf(ip, sizeof ip, "%s", WiFi.softAPIP().toString().c_str());
  dns_on = dns.start(53, "*", WiFi.softAPIP());
}

static void start_wifi() {
  const settings::Settings& c = settings::cfg;
  if (!c.wifi_ssid[0]) { start_ap(); return; }  // nothing configured yet
  if (link == LINK_AP) {
    if (dns_on) { dns.stop(); dns_on = false; }
    WiFi.softAPdisconnect(true);
  }
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(c.hostname);
  if (!c.dhcp) WiFi.config(ipa(c.ip), dns_or_gw(), ipa(c.gw), ipa(c.mask));
  WiFi.begin(c.wifi_ssid, c.wifi_pass);
  link = LINK_WIFI;
  ip[0] = 0;
  t_wifi_try = t_wifi_ok = millis();
}

static void on_message(char* topic, byte* payload, unsigned int len) {
  const char* pre = net::topic("cmd/");
  size_t kPre = strlen(pre);
  if (strncmp(topic, pre, kPre) != 0 || !handler) return;
  char buf[48];
  if (len >= sizeof buf) len = sizeof buf - 1;
  memcpy(buf, payload, len);
  buf[len] = 0;
  handler(topic + kPre, buf);
}

// ---------------------------------------------------------------- Discovery
static char pl[1400];
static char st[2800];  // state JSON (with key history)
static bool g_remove_all = false;  // true: remove every discovery entry instead of publishing it

static void undisc(const char* comp, const char* id) {
  char t[192];
  if (snprintf(t, sizeof t, "%s/%s/%s/%s/config", settings::cfg.ha_prefix, comp, settings::cfg.device_id, id) >= (int)sizeof t)
    return;
  mqtt.publish(t, "", true);
}

static void disc(const char* comp, const char* id, const char* name, const char* extra) {
  if (g_remove_all) { undisc(comp, id); return; }
  const settings::Settings& c = settings::cfg;
  char t[192];
  if (snprintf(t, sizeof t, "%s/%s/%s/%s/config", c.ha_prefix, comp, c.device_id, id) >= (int)sizeof t) return;
  int len = snprintf(pl, sizeof pl,
           "{\"name\":\"%s\",\"uniq_id\":\"%s_%s\",\"obj_id\":\"%s_%s\","
           "\"stat_t\":\"%s/state\",\"avty_t\":\"%s/status\","
           "\"dev\":{\"ids\":[\"%s\"],\"name\":\"%s\",\"mf\":\"DIY\","
           "\"mdl\":\"Panel-Bus-Bridge (Pico 2 W)\",\"sw\":\"%s\"}%s%s}",
           name, c.device_id, id, c.device_id, id, c.mqtt_base, c.mqtt_base, c.device_id, c.device_name, kFw,
           extra[0] ? "," : "", extra);
  if (len < 0 || len >= (int)sizeof pl) return;  // cannot happen with the validated settings
  mqtt.publish(t, pl, true);
}

static void sym_binary(const char* id, const char* name, const char* dev_class) {
  char extra[200];
  snprintf(extra, sizeof extra,
           "\"val_tpl\":\"{{ 'ON' if value_json.sym.%s in ['on','blink'] else 'OFF' }}\"%s%s%s",
           id, dev_class ? ",\"dev_cla\":\"" : "", dev_class ? dev_class : "", dev_class ? "\"" : "");
  disc("binary_sensor", id, name, extra);
}

static const char* const kKeyLabels[][2] = {
  {"blower", "Key Blower"}, {"jets1", "Key Jets 1"}, {"jets2", "Key Jets 2"}, {"select", "Key Select"},
  {"display", "Key Display"}, {"cycle", "Key Cycle"}, {"mode", "Key Mode"}, {"cooler", "Key Cooler"},
  {"invert", "Key Invert"}, {"warmer", "Key Warmer"},
};
static const char* const kSwitches[][2] = {{"pump1", "Jets 1"}, {"pump2", "Jets 2"}, {"blower", "Blower"}};

static void publish_discovery() {
  char cmd[96];
  const char* temp = "\"dev_cla\":\"temperature\",\"unit_of_meas\":\"°C\",\"stat_cla\":\"measurement\"";
  char extra[300];
  snprintf(extra, sizeof extra, "\"val_tpl\":\"{{ value_json.water_temp }}\",%s", temp);
  disc("sensor", "water_temp", "Water temperature", extra);
  snprintf(extra, sizeof extra, "\"val_tpl\":\"{{ value_json.set_temp }}\",%s", temp);
  disc("sensor", "set_temp", "Set temperature", extra);
  disc("sensor", "display", "Display", "\"val_tpl\":\"{{ value_json.display }}\",\"ic\":\"mdi:numeric\"");
  disc("sensor", "clock", "Spa clock", "\"val_tpl\":\"{{ value_json.clock }}\",\"ic\":\"mdi:clock-outline\"");
  disc("sensor", "mode", "Mode", "\"val_tpl\":\"{{ value_json.mode }}\"");
  disc("sensor", "last_key", "Last panel key", "\"val_tpl\":\"{{ value_json.last_key }}\",\"ic\":\"mdi:gesture-tap\"");

  sym_binary("heater", "Heater", "heat");
  sym_binary("pump1", "Jets 1", "running");
  sym_binary("pump2", "Jets 2", "running");
  sym_binary("blower", "Blower", "running");
  sym_binary("sanitizer", "Sanitizer", nullptr);
  sym_binary("filter", "Filter reminder", "problem");
  sym_binary("lock", "Key lock", nullptr);

  const char* diag = ",\"ent_cat\":\"diagnostic\"";
  snprintf(extra, sizeof extra, "\"val_tpl\":\"{{ value_json.fps }}\",\"unit_of_meas\":\"1/s\"%s", diag);
  disc("sensor", "fps", "Bus frames", extra);
  snprintf(extra, sizeof extra, "\"val_tpl\":\"{{ 'ON' if value_json.bus_ok else 'OFF' }}\",\"dev_cla\":\"connectivity\"%s", diag);
  disc("binary_sensor", "bus_ok", "Bus", extra);
  if (link == LINK_WIFI) {
    snprintf(extra, sizeof extra, "\"val_tpl\":\"{{ value_json.wifi_rssi }}\",\"dev_cla\":\"signal_strength\","
             "\"unit_of_meas\":\"dBm\",\"stat_cla\":\"measurement\"%s", diag);
    disc("sensor", "wifi_rssi", "WiFi signal", extra);
    snprintf(extra, sizeof extra, "\"val_tpl\":\"{{ value_json.wifi_quality }}\",\"unit_of_meas\":\"%%\","
             "\"ic\":\"mdi:wifi\",\"stat_cla\":\"measurement\"%s", diag);
    disc("sensor", "wifi_quality", "WiFi quality", extra);
  }
  // values: read_write (JP1 G-C), read_only (JP1 C-P), unknown (not probed yet), fault (fault lock)
  snprintf(extra, sizeof extra, "\"val_tpl\":\"{{ value_json.inject }}\",\"ic\":\"mdi:swap-horizontal\"%s", diag);
  disc("sensor", "inject", "Access (JP1)", extra);
  snprintf(extra, sizeof extra, "\"val_tpl\":\"{{ value_json.errors }}\"%s", diag);
  disc("sensor", "errors", "Bus errors", extra);
  snprintf(extra, sizeof extra, "\"val_tpl\":\"{{ value_json.ip }}\"%s", diag);
  disc("sensor", "ip", "IP address", extra);

  // controls always (since 0.3.9 jumper JP1 decides whether presses reach the controller)
  bool on = true;
  for (auto& k : kKeyLabels) {
    char id[24];
    snprintf(id, sizeof id, "key_%s", k[0]);
    if (on) {
      snprintf(extra, sizeof extra, "\"cmd_t\":\"%s\",\"pl_prs\":\"%s\"", topic("cmd/key"), k[0]);
      disc("button", id, k[1], extra);
    } else undisc("button", id);
  }
  for (auto& s : kSwitches) {
    if (on) {
      snprintf(cmd, sizeof cmd, "%s/cmd/switch/%s", settings::cfg.mqtt_base, s[0]);
      snprintf(extra, sizeof extra,
               "\"cmd_t\":\"%s\",\"val_tpl\":\"{{ 'ON' if value_json.sym.%s == 'on' else 'OFF' }}\"",
               cmd, s[0]);
      disc("switch", s[0], s[1], extra);
    } else undisc("switch", s[0]);
  }
  if (on) {
    snprintf(extra, sizeof extra,
             "\"cmd_t\":\"%s\",\"val_tpl\":\"{{ value_json.target_temp }}\","
             "\"min\":%.1f,\"max\":%.1f,\"step\":%.1f,\"mode\":\"box\",\"unit_of_meas\":\"°C\"",
             topic("cmd/set_temp"), (double)TEMP_MIN, (double)TEMP_MAX, (double)TEMP_STEP);
    disc("number", "target_temp", "Set target temperature", extra);
  } else undisc("number", "target_temp");

  snprintf(extra, sizeof extra, "\"cmd_t\":\"%s\",\"pl_prs\":\"1\",\"ic\":\"mdi:refresh\"", topic("cmd/sync"));
  disc("button", "sync", "Read set temp and clock", extra);

  // spa clock: text entity HH:MM (24 h) or YYYY-MM-DD HH:MM (also sets the date). The state shows the clock as last seen on the panel.
  snprintf(extra, sizeof extra,
           "\"cmd_t\":\"%s\",\"val_tpl\":\"{{ value_json.clock if value_json.clock else '' }}\","
           "\"pattern\":\"^([0-9]{4}-[0-9]{2}-[0-9]{2}[ T])?([01]?[0-9]|2[0-3]):[0-5][0-9]$\",\"min\":0,\"max\":16,\"ic\":\"mdi:clock-edit-outline\"",
           topic("cmd/clock"));
  disc("text", "set_clock", "Set spa clock", extra);

  // spa clock from the bridge's NTP time: button (now) and switch (automatic after start and daily 03:30)
  snprintf(extra, sizeof extra, "\"cmd_t\":\"%s\",\"pl_prs\":\"ntp\",\"ic\":\"mdi:clock-check-outline\"", topic("cmd/clock"));
  disc("button", "sync_clock", "Sync spa clock", extra);
  snprintf(extra, sizeof extra,
           "\"cmd_t\":\"%s\",\"val_tpl\":\"{{ 'ON' if value_json.clock_auto else 'OFF' }}\",\"ent_cat\":\"config\",\"ic\":\"mdi:clock-time-four-outline\"",
           topic("cmd/clock_auto"));
  disc("switch", "clock_auto", "Auto sync spa clock", extra);

  // heat mode (MODE key): select, and the same command as preset of the thermostat
  snprintf(extra, sizeof extra,
           "\"cmd_t\":\"%s\",\"val_tpl\":\"{{ value_json.mode if value_json.mode in ['standard','economy'] else None }}\","
           "\"ops\":[\"standard\",\"economy\"],\"ic\":\"mdi:leaf\"", topic("cmd/mode"));
  disc("select", "heat_mode", "Heat mode", extra);

  // thermostat: water temperature, set temperature (driven step by step with WARMER/COOLER), heating from the
  // heater symbol, preset = heat mode with HA's built-in names (icons, translations): comfort = standard, eco = economy. Only "heat": the spa has no off switch on this bus.
  {
    static char cl[1100];  // fits a 47-character base topic (7 topics)
    const char* b = settings::cfg.mqtt_base;
    int n = snprintf(cl, sizeof cl,
             "\"curr_temp_t\":\"%s/state\",\"curr_temp_tpl\":\"{{ value_json.water_temp }}\","
             "\"temp_cmd_t\":\"%s/cmd/set_temp\",\"temp_stat_t\":\"%s/state\",\"temp_stat_tpl\":\"{{ value_json.target_temp }}\","
             "\"modes\":[\"heat\"],\"mode_stat_t\":\"%s/state\",\"mode_stat_tpl\":\"heat\","
             "\"act_t\":\"%s/state\",\"act_tpl\":\"{{ 'heating' if value_json.sym.heater in ['on','blink'] else 'idle' }}\","
             "\"pr_modes\":[\"comfort\",\"eco\"],\"pr_mode_cmd_t\":\"%s/cmd/mode\",\"pr_mode_stat_t\":\"%s/state\","
             "\"pr_mode_val_tpl\":\"{{ {'standard':'comfort','economy':'eco'}.get(value_json.mode, 'none') }}\","
             "\"min_temp\":%.1f,\"max_temp\":%.1f,\"temp_step\":%.1f,\"precision\":0.1,\"temp_unit\":\"C\",\"ic\":\"mdi:hot-tub\"",
             b, b, b, b, b, b, b, (double)TEMP_MIN, (double)TEMP_MAX, (double)TEMP_STEP);
    if (n > 0 && n < (int)sizeof cl) disc("climate", "thermostat", "Spa", cl);
  }
}

// ---------------------------------------------------------------- public
void retire_mqtt() {
  if (!mqtt.connected()) return;
  g_remove_all = true;
  publish_discovery();
  g_remove_all = false;
  mqtt.publish(topic("state"), "", true);
  mqtt.publish(topic("status"), "", true);
  mqtt.disconnect();
}

void begin(CommandHandler h) {
  handler = h;
  if (settings::cfg.net_mode == NET_LAN) start_lan();
  else start_wifi();
  mqtt.setServer(settings::cfg.mqtt_host, settings::cfg.mqtt_port);
  mqtt.setCallback(on_message);
  mqtt.setBufferSize((sizeof pl > sizeof st ? sizeof pl : sizeof st) + 200);
  mqtt.setSocketTimeout(3);
}

void loop() {
  uint32_t now = millis();
  scan_poll();
  if (link == LINK_AP) {
    if (dns_on) dns.processNextRequest();
    // after 10 min without a connected client, try the stored WiFi again (router may have been down)
    if (settings::cfg.wifi_ssid[0] && now - t_ap > 600000 && WiFi.softAPgetStationNum() == 0) start_wifi();
    return;
  }
  if (link == LINK_WIFI) {
    if (WiFi.status() != WL_CONNECTED) {
      if (now - t_wifi_ok > (uint32_t)SETUP_AP_AFTER_S * 1000u) { start_ap(); return; }
      if (now - t_wifi_try > 30000) {
        WiFi.disconnect();
        WiFi.begin(settings::cfg.wifi_ssid, settings::cfg.wifi_pass);
        t_wifi_try = now;
      }
      return;
    }
    t_wifi_ok = now;
    if (now - t_ping > 30000) {
      t_ping = now;
      WiFi.setTimeout(1500);
      ping_ms = WiFi.ping(WiFi.gatewayIP());
      WiFi.setTimeout(5000);
      if (ping_ms >= 0) { ping_seen = true; ping_fail = 0; }
      else if (ping_seen && ++ping_fail >= 4) {
        ping_fail = 0;
        wifi_restarts++;
        Serial.println("gateway not answering, restarting WiFi");
        WiFi.disconnect();
        WiFi.begin(settings::cfg.wifi_ssid, settings::cfg.wifi_pass);
        t_wifi_try = now;
        return;
      }
    }
    snprintf(ip, sizeof ip, "%s", WiFi.localIP().toString().c_str());
    if (!mdns_on && MDNS.begin(settings::cfg.hostname)) { MDNS.addService("http", "tcp", 80); mdns_on = true; }
    if (mdns_on) MDNS.update();
  } else if (link == LINK_LAN) {
    if (!eth_up) {
      if (now - t_lan_try > 30000) start_lan();
      return;
    }
    if (!eth.connected()) { ip[0] = 0; return; }
    snprintf(ip, sizeof ip, "%s", eth.localIP().toString().c_str());
    if (!mdns_on && MDNS.begin(settings::cfg.hostname)) { MDNS.addService("http", "tcp", 80); mdns_on = true; }
    if (mdns_on) MDNS.update();
  } else return;

  if (!settings::cfg.mqtt_host[0]) return;  // MQTT not configured yet
  if (!mqtt.connected()) {
    if (now - t_mqtt_try < 5000 && t_mqtt_try) return;
    t_mqtt_try = now;
    const char* user = settings::cfg.mqtt_user[0] ? settings::cfg.mqtt_user : nullptr;
    const char* pass = settings::cfg.mqtt_pass[0] ? settings::cfg.mqtt_pass : nullptr;
    IPAddress bip;
    mqtt_dns_ok = WiFi.hostByName(settings::cfg.mqtt_host, bip) == 1;
    if (mqtt_dns_ok) mqtt.setServer(bip, settings::cfg.mqtt_port);
    if (!mqtt_dns_ok) { mqtt_rc = -10; return; }
    bool ok = mqtt.connect(settings::cfg.hostname, user, pass, topic("status"), 0, true, "offline");
    mqtt_rc = mqtt.state();
    if (ok) {
      mqtt.publish(topic("status"), "online", true);
      g_remove_all = !settings::cfg.ha_discovery;  // discovery off: remove earlier entries
      publish_discovery();
      g_remove_all = false;
      mqtt.subscribe(topic("cmd/#"));
    }
    return;
  }
  mqtt.loop();
}


// last command result (MQTT, admin panel): shown in the state as last_result
static struct { char cmd[24]; char detail[32]; bool ok; uint32_t ms, seq; } last_res = {};

static bool g_tgt_pending = false;
static float g_tgt = 0;
void set_target(bool pending, float t) { g_tgt_pending = pending; g_tgt = t; }
static const char* g_ctrace = "";
void set_clock_trace(const char* t) { g_ctrace = t ? t : ""; }

int state_json(const sd::SpaState& s, float fps, char* out, size_t size) {
  int n = 0;
  auto add = [&](const char* fmt, auto... args) {
    if (n < (int)size) n += snprintf(out + n, size - n, fmt, args...);
  };
  auto addq = [&](const char* key, const char* val, bool valid) {  // string or null
    if (valid) add("\"%s\":\"%s\",", key, val);
    else add("\"%s\":null,", key);
  };
  add("{");
  addq("display", s.display.text, s.display_valid);
  add("\"rotated\":%s,", s.display.rotated ? "true" : "false");
  if (s.water_temp_valid) add("\"water_temp\":%.1f,", (double)s.water_temp); else add("\"water_temp\":null,");
  if (s.set_temp_valid) add("\"set_temp\":%.1f,", (double)s.set_temp); else add("\"set_temp\":null,");
  if (g_ctrace[0]) add("\"clock_trace\":\"%s\",", g_ctrace);
  if (g_tgt_pending) add("\"target_temp\":%.1f,\"target_pending\":true,", (double)g_tgt);
  else if (s.set_temp_valid) add("\"target_temp\":%.1f,\"target_pending\":false,", (double)s.set_temp);
  else add("\"target_temp\":null,\"target_pending\":false,");
  addq("clock", s.clock, s.clock_valid);
  {
    int t[6];
    char bt[24];
    bool v = clocksync::local(t);
    if (v) snprintf(bt, sizeof bt, "%04d-%02d-%02d %02d:%02d", t[4], t[2], t[3], t[0], t[1]);
    addq("bridge_time", bt, v);
    add("\"ntp\":\"%s\",\"clock_auto\":%s,", clocksync::server_state(), settings::cfg.clock_auto ? "true" : "false");
    addq("clock_auto_status", clocksync::status(), clocksync::status()[0] != 0);
  }
  sd::SymState m = s.symbol("mode_standard");
  addq("mode", m == sd::SymState::On ? "standard" : "economy", m == sd::SymState::On || m == sd::SymState::Off);
  const char* lk = sd::key_name(s.last_key);
  addq("last_key", lk ? lk : "", lk != nullptr);
  add("\"keys\":\"");
  bool first = true;
  for (int i = sd::kKeyFirst; i <= sd::kKeyLast; i++)
    if (s.keys_now & (1u << i)) { add("%s%s", first ? "" : ",", sd::key_name(i)); first = false; }
  add("\",\"key_log\":[");
  for (int i = 0; i < s.key_log_n; i++) {
    const auto& ev = s.key_log[i];
    const char* nm = sd::key_name(ev.key);
    uint32_t dur = ev.held ? millis() - ev.t_ms : ev.dur_ms;
    if (nm) add("%s{\"key\":\"%s\",", i ? "," : "", nm);
    else add("%s{\"key\":\"bit %d\",", i ? "," : "", (int)ev.key);
    add("\"ago_s\":%.1f,\"ms\":%lu,\"held\":%s,\"ctrl\":%s}", (double)(millis() - ev.t_ms) / 1000.0, (unsigned long)dur,
        ev.held ? "true" : "false", ev.ctrl ? "true" : "false");
  }
  add("],\"sym\":{");
  for (int i = 0; i < sd::kSymbolCount; i++)
    add("%s\"%s\":\"%s\"", i ? "," : "", sd::kSymbols[i].name, sd::sym_state_name(s.sym[i]));
  add("},");
  bool bus_ok = s.have_frame && millis() - s.last_frame_ms < 500 && s.valid_streak > 0;
  bool frames_now = s.have_frame && millis() - s.last_frame_ms < 500;
  const char* bus_state = bus_ok ? "ok" : frames_now ? "bad_frames" : "none";
  if (last_res.seq)
    add("\"last_result\":{\"cmd\":\"%s\",\"ok\":%s,\"detail\":\"%s\",\"ago_s\":%.1f,\"seq\":%lu},", last_res.cmd,
        last_res.ok ? "true" : "false", last_res.detail, (double)(millis() - last_res.ms) / 1000.0, (unsigned long)last_res.seq);
  else
    add("\"last_result\":null,");
  add("\"fps\":%.1f,\"bus_ok\":%s,\"bus_state\":\"%s\",", (double)fps, bus_ok ? "true" : "false", bus_state);
  const char* inj = bus::stats.fault ? "fault" : bus::jp1_name(bus::stats.jp1);
  add("\"inject\":\"%s\",\"jp1_probes\":%lu,", inj, (unsigned long)bus::stats.jp1_probes);
  add("\"chk_ctrl\":\"%04x\",\"chk_panel\":\"%04x\",\"chk_us\":%lu,\"chk_pc\":%u,\"chk_tx_empty\":%u,\"put_stb\":%u,\"put_pc\":%u,\"put_us\":%lu,",
      (unsigned)bus::stats.chk_ctrl, (unsigned)bus::stats.chk_panel, (unsigned long)bus::stats.chk_us_since_put,
      (unsigned)bus::stats.chk_inj_pc, (unsigned)bus::stats.chk_tx_empty, (unsigned)bus::stats.put_stb,
      (unsigned)bus::stats.put_pc, (unsigned long)bus::stats.put_after_word_us);
  if (bus::stats.fault) add("\"fault_reason\":\"%s\",", bus::result_name((bus::Result)bus::stats.fault_reason));
  add("\"errors\":%lu,\"frames\":%lu,\"implausible\":%lu,\"resyncs\":%lu,\"rx_stalls\":%lu,"
      "\"queue_drops\":%lu,\"ctrl_mismatch\":%lu,",
      (unsigned long)(s.implausible + bus::stats.resyncs + bus::stats.rx_stalls),
      (unsigned long)s.frames, (unsigned long)s.implausible,
      (unsigned long)bus::stats.resyncs, (unsigned long)bus::stats.rx_stalls,
      (unsigned long)bus::stats.queue_drops, (unsigned long)bus::stats.ctrl_mismatch);
  if (link == LINK_WIFI && WiFi.status() == WL_CONNECTED) {
    int r = (int)WiFi.RSSI();
    int q = r <= -100 ? 0 : r >= -50 ? 100 : 2 * (r + 100);  // common dBm -> % mapping
    add("\"wifi_rssi\":%d,\"wifi_quality\":%d,\"wifi_ping_ms\":%d,\"wifi_restarts\":%lu,", r, q, ping_ms, (unsigned long)wifi_restarts);
  } else {
    add("\"wifi_rssi\":null,\"wifi_quality\":null,\"wifi_ping_ms\":null,\"wifi_restarts\":null,");
  }
  add("\"mqtt_rc\":%d,", mqtt_rc);
  add("\"link\":\"%s\",\"ip\":\"%s\",\"mqtt\":%s,\"uptime\":%lu}", link_name(), ip,
      mqtt.connected() ? "true" : "false", (unsigned long)(millis() / 1000));
  return n < (int)size ? n : (int)size - 1;
}

void publish_state(const sd::SpaState& s, float fps) {
  if (!mqtt.connected()) return;
  state_json(s, fps, st, sizeof st);
  mqtt.publish(topic("state"), st, true);
}

void publish_result(const char* cmd, bool ok, const char* detail) {
  snprintf(last_res.cmd, sizeof last_res.cmd, "%s", cmd ? cmd : "");
  snprintf(last_res.detail, sizeof last_res.detail, "%s", detail ? detail : "");
  last_res.ok = ok;
  last_res.ms = millis();
  last_res.seq++;
  if (!mqtt.connected()) return;
  char buf[160];
  snprintf(buf, sizeof buf, "{\"cmd\":\"%s\",\"ok\":%s,\"detail\":\"%s\"}", cmd, ok ? "true" : "false", detail);
  mqtt.publish(topic("result"), buf, false);
}

}  // namespace net
