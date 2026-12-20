// Settings backup/restore as JSON and the field checks. No Arduino dependencies (host-tested).
#include "settings.h"
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "defaults.h"

namespace settings {

bool valid_hostname(const char* s) {
  size_t n = strlen(s);
  if (n < 1 || n > 32 || s[0] == '-' || s[n - 1] == '-') return false;
  for (; *s; s++)
    if (!isalnum((unsigned char)*s) && *s != '-') return false;
  return true;
}

bool valid_topic(const char* s) {
  size_t n = strlen(s);
  if (n < 1 || n > 47 || s[0] == '/' || s[n - 1] == '/') return false;
  for (; *s; s++)
    if (*s == '+' || *s == '#' || *s <= ' ' || *s == 127) return false;
  return true;
}

bool valid_id(const char* s) {
  size_t n = strlen(s);
  if (n < 1 || n > 32) return false;
  for (; *s; s++)
    if (!((*s >= 'a' && *s <= 'z') || (*s >= '0' && *s <= '9') || *s == '_')) return false;
  return true;
}

bool valid_ntp(const char* s) {
  size_t n = strlen(s);
  if (n < 1 || n > 63) return false;
  for (; *s; s++)
    if (!isalnum((unsigned char)*s) && *s != '.' && *s != '-') return false;
  return true;
}

bool plain_text(const char* s) {
  for (; *s; s++)
    if (*s == '"' || *s == '\\' || (unsigned char)*s < 32) return false;
  return true;
}

// ---------- export

namespace {
struct Out {
  char* p; size_t n, len = 0;
  void raw(const char* s) { for (; *s; s++) put(*s); }
  void put(char c) { if (len + 1 < n) p[len] = c; len++; }
  void str(const char* k, const char* v, bool last = false) {
    put('"'); raw(k); raw("\":\"");
    for (; *v; v++) {                        // JSON string escaping
      unsigned char c = (unsigned char)*v;
      if (c == '"' || c == '\\') { put('\\'); put((char)c); }
      else if (c < 32) { char b[8]; snprintf(b, sizeof b, "\\u%04x", c); raw(b); }
      else put((char)c);
    }
    raw(last ? "\"\n" : "\",\n");
  }
  void num(const char* k, long v) { char b[24]; snprintf(b, sizeof b, "%ld", v); put('"'); raw(k); raw("\":"); raw(b); raw(",\n"); }
  void ip(const char* k, const uint8_t a[4]) {
    char b[16]; snprintf(b, sizeof b, "%u.%u.%u.%u", a[0], a[1], a[2], a[3]); str(k, b);
  }
};
}  // namespace

size_t to_json(const Settings& s, char* out, size_t n) {
  Out o{out, n};
  o.raw("{\n");
  o.str("format", "sundance-bridge-settings");
  o.num("format_version", 1);
  o.str("net", s.net_mode == NET_LAN ? "lan" : "wifi");
  o.num("dhcp", s.dhcp ? 1 : 0);
  o.ip("ip", s.ip); o.ip("mask", s.mask); o.ip("gw", s.gw); o.ip("dns", s.dns);
  o.str("hostname", s.hostname);
  o.str("wifi_ssid", s.wifi_ssid);
  o.str("wifi_pass", s.wifi_pass);
  o.str("mqtt_host", s.mqtt_host);
  o.num("mqtt_port", s.mqtt_port);
  o.str("mqtt_user", s.mqtt_user);
  o.str("mqtt_pass", s.mqtt_pass);
  o.str("mqtt_base", s.mqtt_base);
  o.num("ha_discovery", s.ha_discovery ? 1 : 0);
  o.str("ha_prefix", s.ha_prefix);
  o.str("device_id", s.device_id);
  o.str("device_name", s.device_name);
  o.str("ntp_server", s.ntp_server);
  o.num("clock_auto", s.clock_auto ? 1 : 0);
  {
    char at[8];
    snprintf(at, sizeof at, "%02u:%02u", (unsigned)(s.clock_auto_min / 60), (unsigned)(s.clock_auto_min % 60));
    o.str("clock_auto_time", at);
  }
  o.str("admin_pass", s.admin_pass, true);
  o.raw("}\n");
  if (n) out[o.len < n ? o.len : n - 1] = 0;
  return o.len;
}

// ---------- import

namespace {
struct In {
  const char* p;
  void ws() { while (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r') p++; }
  // string into buf (n bytes incl. 0); returns false on syntax errors, *too_long if it did not fit
  bool str(char* buf, size_t n, bool* too_long) {
    if (*p != '"') return false;
    p++;
    size_t len = 0;
    *too_long = false;
    while (*p && *p != '"') {
      char c = *p++;
      if (c == '\\') {
        char e = *p++;
        switch (e) {
          case '"': case '\\': case '/': c = e; break;
          case 'n': c = '\n'; break; case 't': c = '\t'; break; case 'r': c = '\r'; break;
          case 'b': c = '\b'; break; case 'f': c = '\f'; break;
          case 'u': {
            unsigned v = 0;
            for (int i = 0; i < 4; i++) {
              char h = *p++;
              if (!isxdigit((unsigned char)h)) return false;
              v = v * 16 + (unsigned)(isdigit((unsigned char)h) ? h - '0' : (tolower(h) - 'a' + 10));
            }
            if (v > 0x7f) return false;     // only ASCII escapes (the export writes no others)
            c = (char)v;
            break;
          }
          default: return false;
        }
      }
      if (len + 1 < n) buf[len++] = c; else *too_long = true;
    }
    if (*p != '"') return false;
    p++;
    buf[len < n ? len : n - 1] = 0;
    return true;
  }
  bool number(long* v) {
    char* e;
    *v = strtol(p, &e, 10);
    if (e == p) return false;
    p = e;
    return true;
  }
};

bool parse_ip(const char* s, uint8_t out[4]) {
  unsigned a[4]; char tail;
  if (sscanf(s, "%u.%u.%u.%u%c", &a[0], &a[1], &a[2], &a[3], &tail) != 4) return false;
  for (int i = 0; i < 4; i++) { if (a[i] > 255) return false; out[i] = (uint8_t)a[i]; }
  return true;
}
}  // namespace

#define ERR(...) do { snprintf(err, errn, __VA_ARGS__); return false; } while (0)

bool from_json(const char* json, const Settings& base, Settings& s, char* err, size_t errn) {
  s = base;
  In in{json};
  in.ws();
  if (*in.p != '{') ERR("not a settings file (no JSON object)");
  in.p++;
  bool format_ok = false;
  static char v[160];          // longest field (mqtt_pass) has 128 characters
  for (;;) {
    in.ws();
    if (*in.p == '}') break;
    char key[32]; bool long_key;
    if (!in.str(key, sizeof key, &long_key)) ERR("JSON syntax error near character %d", (int)(in.p - json));
    in.ws();
    if (*in.p != ':') ERR("JSON syntax error near character %d", (int)(in.p - json));
    in.p++; in.ws();
    bool is_str = *in.p == '"', too_long = false;
    long num = 0;
    if (is_str) { if (!in.str(v, sizeof v, &too_long)) ERR("JSON syntax error in \"%s\"", key); }
    else if (!in.number(&num)) ERR("\"%s\": only strings and numbers are allowed", key);
    if (too_long) ERR("\"%s\" is too long", key);
    in.ws();
    if (*in.p == ',') { in.p++; in.ws(); if (*in.p == '}') ERR("JSON syntax error: comma before '}'"); }
    else if (*in.p != '}') ERR("JSON syntax error near character %d", (int)(in.p - json));

    // text fields: name, target, max length, extra check
    struct T { const char* k; char* dst; size_t max; };
    const T texts[] = {
        {"hostname", s.hostname, 32},   {"wifi_ssid", s.wifi_ssid, 32},     {"wifi_pass", s.wifi_pass, 63},
        {"mqtt_host", s.mqtt_host, 63}, {"mqtt_user", s.mqtt_user, 32},     {"mqtt_pass", s.mqtt_pass, 128},
        {"mqtt_base", s.mqtt_base, 47}, {"ha_prefix", s.ha_prefix, 32},     {"device_id", s.device_id, 32},
        {"device_name", s.device_name, 32}, {"admin_pass", s.admin_pass, 63}, {"ntp_server", s.ntp_server, 63},
    };
    bool done = false;
    for (const T& t : texts) {
      if (strcmp(key, t.k)) continue;
      if (!is_str) ERR("\"%s\" must be a string", key);
      if (strlen(v) > t.max) ERR("\"%s\": at most %u characters", key, (unsigned)t.max);
      strcpy(t.dst, v);
      done = true;
    }
    if (done) continue;
    uint8_t* ips[] = {s.ip, s.mask, s.gw, s.dns};
    const char* ipk[] = {"ip", "mask", "gw", "dns"};
    for (int i = 0; i < 4; i++) {
      if (strcmp(key, ipk[i])) continue;
      if (!is_str || !parse_ip(v, ips[i])) ERR("\"%s\" must be an address like 192.168.1.50", key);
      done = true;
    }
    if (done) continue;
    if (!strcmp(key, "clock_auto_time")) {
      int h = -1, m = -1;
      char tail;
      if (!is_str || sscanf(v, "%d:%d%c", &h, &m, &tail) != 2 || h < 0 || h > 23 || m < 0 || m > 59)
        ERR("\"clock_auto_time\" must be HH:MM");
      s.clock_auto_min = (uint16_t)(h * 60 + m);
      continue;
    }
    if (!strcmp(key, "format")) { format_ok = is_str && !strcmp(v, "sundance-bridge-settings"); continue; }
    if (!strcmp(key, "net")) {
      if (!is_str || (strcmp(v, "wifi") && strcmp(v, "lan"))) ERR("\"net\" must be \"wifi\" or \"lan\"");
      s.net_mode = strcmp(v, "lan") ? NET_WIFI : NET_LAN;
      continue;
    }
    if (!strcmp(key, "dhcp") || !strcmp(key, "ha_discovery") || !strcmp(key, "clock_auto")) {
      if (is_str || (num != 0 && num != 1)) ERR("\"%s\" must be 0 or 1", key);
      (!strcmp(key, "dhcp") ? s.dhcp : !strcmp(key, "clock_auto") ? s.clock_auto : s.ha_discovery) = (uint8_t)num;
      continue;
    }
    if (!strcmp(key, "mqtt_port")) {
      if (is_str || num < 1 || num > 65535) ERR("\"mqtt_port\" must be 1-65535");
      s.mqtt_port = (uint16_t)num;
      continue;
    }
    // format_version, fw and unknown keys: ignored
  }
  if (!format_ok) ERR("not a settings file of this bridge (\"format\" missing)");
  // whole-record checks, as in the admin panel
  if (s.net_mode == NET_WIFI && !s.wifi_ssid[0]) ERR("WiFi needs a network name (wifi_ssid)");
  if (s.wifi_pass[0] && strlen(s.wifi_pass) < 8) ERR("wifi_pass needs at least 8 characters");
  if (!valid_hostname(s.hostname)) ERR("hostname: 1-32 letters, digits or '-'");
  if (!s.dhcp && (!s.ip[0] || !s.mask[0] || !s.gw[0])) ERR("fixed address (dhcp 0) needs ip, mask and gw");
  if (!plain_text(s.mqtt_host) || !plain_text(s.mqtt_user)) ERR("no quotes or backslashes in mqtt_host or mqtt_user");
  if (!valid_topic(s.mqtt_base)) ERR("mqtt_base: 1-47 characters, no spaces, '+', '#', no '/' at start or end");
  if (!valid_topic(s.ha_prefix) || strlen(s.ha_prefix) > 32) ERR("ha_prefix: 1-32 characters, no spaces, '+', '#'");
  if (!valid_id(s.device_id)) ERR("device_id: 1-32 characters a-z, 0-9, '_'");
  if (!s.device_name[0] || !plain_text(s.device_name)) ERR("device_name: 1-32 characters, no quotes or backslashes");
  if (strlen(s.admin_pass) < 8) ERR("admin_pass needs at least 8 characters");
  if (!valid_ntp(s.ntp_server)) ERR("ntp_server: a host name or address (letters, digits, '.', '-')");
  return true;
}

}  // namespace settings
