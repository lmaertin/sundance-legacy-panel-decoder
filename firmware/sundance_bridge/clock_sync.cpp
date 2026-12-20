#include "clock_sync.h"
#include <Arduino.h>
#include <WiFi.h>
#include <time.h>
#include <stdlib.h>
#include <string.h>
#include "defaults.h"
#include "settings.h"

namespace clocksync {

static bool started = false, dns_failed = false;
static uint32_t t_try = 0;
static char status_[48] = "";
static uint32_t status_ms_ = 0;

void begin() {
  setenv("TZ", CLOCK_TZ, 1);
  tzset();
}

void restart() {
  started = false;   // the next loop() looks the server up again and restarts SNTP
  t_try = 0;
}

void loop(uint32_t now, bool net_up) {
  if (started || !net_up) return;
  if (t_try && now - t_try < 60000) return;  // one try per minute (the name lookup can block up to 2 s)
  t_try = now ? now : 1;
  IPAddress a;
  const char* srv = settings::cfg.ntp_server;
  if (!a.fromString(srv) && WiFi.hostByName(srv, a, 2000) != 1) { dns_failed = true; return; }
  dns_failed = false;
  NTP.begin(a);   // arduino-pico SNTP (lwIP, polls hourly, sets the system time)
  started = true;
}

bool valid() { return time(nullptr) > 1700000000; }  // later than 2023-11

bool local(int t[6]) {
  if (!valid()) return false;
  time_t now = time(nullptr);
  struct tm tm;
  localtime_r(&now, &tm);
  t[0] = tm.tm_hour; t[1] = tm.tm_min; t[2] = tm.tm_mon + 1; t[3] = tm.tm_mday;
  t[4] = tm.tm_year + 1900; t[5] = tm.tm_wday + 1;
  return true;
}

const char* server_state() {
  if (valid()) return "ok";
  if (dns_failed) return "dns_failed";
  return started ? "waiting" : "off";
}

void set_status(const char* s) { snprintf(status_, sizeof status_, "%s", s); status_ms_ = millis(); }
const char* status() { return status_; }
uint32_t status_ms() { return status_ms_; }

}  // namespace clocksync
