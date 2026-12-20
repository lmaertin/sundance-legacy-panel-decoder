// Sundance 880 panel bus -> Home Assistant (MQTT). Raspberry Pi Pico 2 W, Arduino-Pico core (Earle Philhower).
//
// Core 1: PIO captures every frame (96 clocks), checks it and schedules injected key presses (bus.cpp).
// Core 0: evaluates the state (spa_state.cpp), processes commands (controller.cpp), network and MQTT (net.cpp).
//
// Key presses always go out; jumper JP1 decides whether they reach the controller. Docs: firmware/README.md.

#include <Arduino.h>
#include <strings.h>
#include "defaults.h"
#include "protocol.h"
#include "spa_state.h"
#include "controller.h"
#include "cmd_queue.h"
#include "bus.h"
#include "net.h"
#include "settings.h"
#include "web.h"
#include "clock_sync.h"

struct BusPort : sd::PressPort {
  bool request(uint8_t pos, uint8_t frames, uint32_t id) override { return bus::request_press(pos, frames, id); }
  bool poll(uint32_t* id, bool* ok, const char** reason) override {
    bus::Done d;
    if (!bus::pop_done(d)) return false;
    *id = d.id;
    *ok = d.result == bus::Result::Ok;
    *reason = bus::result_name(d.result);
    return true;
  }
};

static sd::SpaState spa;
static BusPort port;
static sd::Controller ctl(port, TEMP_MIN, TEMP_MAX);
static bool dirty = false;
static float fps = 0;

// MQTT commands: sundance/cmd/key <name>, sundance/cmd/switch/<pump1|pump2|blower> ON|OFF, sundance/cmd/set_temp <degrees>,
// sundance/cmd/mode standard|economy (thermostat presets: comfort|eco),  sundance/cmd/clock HH:MM (24 h), YYYY-MM-DD HH:MM (with date), "probe" or "probe date",
// sundance/cmd/sync (read set temperature and clock from the panel), sundance/cmd/clock ntp (date and time from NTP),
// sundance/cmd/clock_auto ON|OFF (automatic NTP sync of the spa clock, stored)
static sd::CmdQueue cmdq;
static uint32_t t_job_end = 0;  // end of the last command (pause before the next, CmdQueue::kGapMs)

// automatic spa clock sync on/off (MQTT cmd/clock_auto, admin panel): stored once no key press runs
static int8_t g_auto_pending = -1;
static uint32_t g_auto_force = 0;   // != 0: run the automatic check now (after switching it on)

// Commands are queued (see cmd_queue.h) and started one after the other in loop().
static void on_command(const char* sub, const char* payload) {
  if (strcmp(sub, "clock_auto") == 0) {   // a setting, no key press
    bool on = strcasecmp(payload, "ON") == 0 || strcmp(payload, "1") == 0;
    if (settings::cfg.clock_auto != (on ? 1 : 0)) {   // the admin panel stores it itself
      g_auto_pending = on ? 1 : 0;
      settings::cfg.clock_auto = on ? 1 : 0;   // takes effect now, flash write follows in loop()
    }
    // check now - but not right after a flash write: it stalls the capture on core 1, and a press in the
    // following resync fails with not_ready (measured 2026-12-20 after switching on in the admin panel)
    if (on) g_auto_force = millis() ? millis() : 1;
    net::publish_result(sub, true, on ? "on" : "off");
    return;
  }
  if (!bus::inject_enabled()) {
    net::publish_result(sub, false, "inject_off");
    return;
  }
  sd::QueuedCmd c;
  c.t_ms = millis();
  snprintf(c.sub, sizeof c.sub, "%s", sub);
  if (strcmp(sub, "key") == 0) {
    c.kind = sd::QueuedCmd::Key;
    c.key = sd::key_by_name(payload);
    if (c.key < 0) { net::publish_result(sub, false, "bad_key"); return; }
  } else if (strncmp(sub, "switch/", 7) == 0) {
    c.kind = sd::QueuedCmd::Switch;
    const char* sym = sub + 7;
    c.key = strcmp(sym, "pump1") == 0 ? sd::KEY_JETS1 : strcmp(sym, "pump2") == 0 ? sd::KEY_JETS2
          : strcmp(sym, "blower") == 0 ? sd::KEY_BLOWER : -1;
    if (c.key < 0) { net::publish_result(sub, false, "bad_switch"); return; }
    snprintf(c.sym, sizeof c.sym, "%s", sym);
    c.on = strcasecmp(payload, "ON") == 0;
  } else if (strcmp(sub, "sync") == 0) {
    c.kind = sd::QueuedCmd::Sync;   // read set temperature and clock from the panel (payload ignored)
  } else if (strcmp(sub, "clock") == 0) {
    c.kind = sd::QueuedCmd::Clock;
    // "HH:MM", "YYYY-MM-DD HH:MM" (or with T), "probe", "probe date"
    int h = -1, m = -1, y = -1, mo = -1, d = -1;
    char sep = 0;
    if (strcasecmp(payload, "ntp") == 0) {   // date and time from NTP (Home Assistant button "Sync spa clock")
      if (!clocksync::valid()) { net::publish_result(sub, false, "no_ntp_time"); return; }
      c.live = true;
    } else if (strcasecmp(payload, "probe") == 0) c.probe = true;
    else if (strcasecmp(payload, "probe date") == 0) { c.probe = true; c.year = 1; }
    else if (sscanf(payload, "%d-%d-%d%c%d:%d", &y, &mo, &d, &sep, &h, &m) == 6 && (sep == ' ' || sep == 'T') &&
             y >= 2000 && y <= 2099 && mo >= 1 && mo <= 12 && d >= 1 && d <= 31 && h >= 0 && h <= 23 && m >= 0 && m <= 59) {
      c.year = y; c.month = mo; c.day = d; c.hour = h; c.minute = m;
    } else if (sscanf(payload, "%d:%d", &h, &m) == 2 && h >= 0 && h <= 23 && m >= 0 && m <= 59) { c.hour = h; c.minute = m; }
    else { net::publish_result(sub, false, "bad_time"); return; }
  } else if (strcmp(sub, "mode") == 0) {
    c.kind = sd::QueuedCmd::Mode;
    if (strcasecmp(payload, "standard") == 0 || strcasecmp(payload, "comfort") == 0) c.on = true;  // comfort/eco: thermostat presets
    else if (strcasecmp(payload, "economy") == 0 || strcasecmp(payload, "eco") == 0) c.on = false;
    else { net::publish_result(sub, false, "bad_mode"); return; }
  } else if (strcmp(sub, "set_temp") == 0) {
    c.kind = sd::QueuedCmd::Temp;
    c.temp = (float)atof(payload);
    if (!(c.temp >= TEMP_MIN && c.temp <= TEMP_MAX)) { net::publish_result(sub, false, "out_of_range"); return; }
    // a set temperature job is running: just give it the new target (HA sends every +/- step)
    if (cmdq.size() == 0 && ctl.retarget(c.temp)) return;
  } else {
    net::publish_result(sub, false, "unknown_command");
    return;
  }
  if (!cmdq.push(c)) net::publish_result(sub, false, "queue_full");
}

// Automatic spa clock sync from NTP (settings clock_auto): after start and daily at clock_auto_min local time
// (default 03:30; not 12:00: filter cycle). The panel shows the clock only on request, so first read it (sync job: WARMER, DISPLAY),
// then set date and time if the clock is off by 2 minutes or more, after a start and at least once a week
// (the date cannot be read without opening the menu). Setting with nothing to change costs ~10 DISPLAY/MODE presses.
// Only when the bridge may press (JP1 read/write), the panel shows the water temperature and nobody pressed a key
// for 10 s. Up to 3 tries per occasion, 10 min apart.
static void clock_auto(uint32_t now) {
  static uint32_t t_try = 0, t_read = 0, t_date_ms = 0;
  static int8_t tries = 0, last_day = -1;
  static bool due = true, reading = false, date_due = true, setting = false;
  static const int sym_set = sd::symbol_by_name("set_temp"), sym_c = sd::symbol_by_name("celsius");
  clocksync::loop(now, net::has_ip());
  // store a changed on/off setting (flash write stalls core 1 briefly: not during a key press)
  if (g_auto_pending >= 0 && !ctl.busy() && !cmdq.size()) {
    settings::Settings s = settings::cfg;
    s.clock_auto = (uint8_t)g_auto_pending;
    settings::save(s);
    g_auto_pending = -1;
    dirty = true;
  }
  if (setting && !ctl.busy()) {   // our set job ended: ok -> done until the next occasion, else try again
    setting = false;
    if (ctl.result_ok) { clocksync::set_status(ctl.result_detail); due = false; }
    else { char b[48]; snprintf(b, sizeof b, "failed: %s", ctl.result_detail); clocksync::set_status(b); date_due = true; }
  }
  if (!settings::cfg.clock_auto) { due = true; reading = false; return; }
  int t[6];
  if (!clocksync::local(t)) return;
  if (g_auto_force && g_auto_pending < 0 && now - g_auto_force > 5000) { g_auto_force = 0; due = true; tries = 0; t_try = 0; }
  // daily at the set time (clock_auto_min); after a start that is later than it, the start check covers the day
  if (last_day < 0) last_day = (t[0] * 60 + t[1] >= settings::cfg.clock_auto_min) ? (int8_t)t[3] : 0;
  if (t[0] * 60 + t[1] >= settings::cfg.clock_auto_min && last_day != t[3]) { last_day = (int8_t)t[3]; due = true; tries = 0; t_try = 0; }
  if (t_date_ms && now - t_date_ms > 7UL * 86400000UL) date_due = true;
  if (!due) return;
  if (tries >= 3) { due = false; return; }
  if (t_try && now - t_try < 600000) return;
  if (ctl.busy() || cmdq.size() || now - t_job_end < sd::CmdQueue::kGapMs) return;
  if (bus::stats.jp1 != bus::JP1_READ_WRITE || bus::stats.fault || spa.valid_streak < 500 || bus::stats.streak < 2 * bus::kReadyStreak ||
      now - spa.keys_last_ms < 10000 || !spa.sym_active(sym_c) || spa.sym_active(sym_set)) return;
  const char* why = "";
  // 1) read the panel clock (unless it was on the display within the last minute)
  if (!spa.clock_valid || now - spa.clock_seen_ms > 60000) {
    if (reading && now - t_read < 60000) return;   // the read job ran but the clock did not appear
    if (reading) { reading = false; tries++; t_try = now; clocksync::set_status("panel clock not read"); return; }
    if (ctl.cmd_sync(&why)) { reading = true; t_read = now; }
    return;
  }
  reading = false;
  // 2) compare: panel clock (as last seen, plus the time since) with NTP, in minutes of the day
  int h = 0, m = 0;
  sscanf(spa.clock, "%d:%d", &h, &m);
  int spa_min = (h * 60 + m + (int)((now - spa.clock_seen_ms) / 60000)) % 1440;
  int ntp_min = t[0] * 60 + t[1];
  int diff = (ntp_min - spa_min + 1440) % 1440;
  if (diff > 720) diff -= 1440;
  char b[48];
  // Tolerance 1 minute: the panel shows whole minutes and its seconds are unknown (they start at 0 when the time
  // is stored), so right after a correct set the estimate is often 1 minute behind (measured 2026-12-20: 18:36 vs
  // 18:37 and 18:41 vs 18:42 at the start checks, then set again). A real offset of 1 minute is corrected weekly.
  if (diff >= -1 && diff <= 1 && !date_due) {
    snprintf(b, sizeof b, "clock ok (%02d:%02d)", t[0], t[1]);
    clocksync::set_status(b);
    net::publish_result("clock_auto", true, b);
    due = false;
    return;
  }
  tries++; t_try = now;
  if (!ctl.cmd_clock_live(true, &why)) { clocksync::set_status(why); return; }
  snprintf(b, sizeof b, diff ? "setting, was %+d min" : "setting (date check)", diff);
  clocksync::set_status(b);
  date_due = false; t_date_ms = now ? now : 1;
  setting = true;   // result: see above (published as "clock" like a manual command)
}

// start the next queued command when the controller is free and the pause has passed
static void run_queue(uint32_t now) {
  if (ctl.busy() || !cmdq.size() || now - t_job_end < sd::CmdQueue::kGapMs) return;
  sd::QueuedCmd c;
  while (cmdq.pop(c)) {
    if (now - c.t_ms > sd::CmdQueue::kMaxAgeMs) { net::publish_result(c.sub, false, "expired"); continue; }
    const char* why = "";
    bool ok = c.kind == sd::QueuedCmd::Key      ? ctl.cmd_key(c.key, &why)
            : c.kind == sd::QueuedCmd::Switch   ? ctl.cmd_switch(c.sym, c.key, c.on, &why)
            : c.kind == sd::QueuedCmd::Mode     ? ctl.cmd_mode(c.on, &why)
            : c.kind == sd::QueuedCmd::Clock && c.live ? ctl.cmd_clock_live(true, &why)
            : c.kind == sd::QueuedCmd::Clock    ? ctl.cmd_clock(c.hour, c.minute, c.probe, &why, c.year, c.month, c.day)
            : c.kind == sd::QueuedCmd::Sync     ? ctl.cmd_sync(&why)
                                                : ctl.cmd_set_temp(c.temp, &why);
    if (!ok) { net::publish_result(c.sub, false, why); continue; }
    return;
  }
}

// Recovery (e.g. LAN selected but unreachable, admin password forgotten): within the first 3 s after
// power-up (LED blinks fast) press BOOTSEL and hold it for 2 s -> all settings back to defaults.h,
// then the setup access point opens. Only read here: reading BOOTSEL stalls core 1, which is
// still waiting for bus::begin() at this point. (Holding BOOTSEL while plugging in starts the
// USB bootloader instead.)
static void recovery_window() {
  uint32_t t0 = millis(), held = 0;
  while (millis() - t0 < 3000 || held) {
    bool b = BOOTSEL;
    digitalWrite(LED_BUILTIN, ((millis() / 80) & 1) || b);
    if (b) {
      if (!held) held = millis();
      if (millis() - held >= 2000) {
        settings::clear();
        Serial.println("settings reset to defaults");
        for (int i = 0; i < 10; i++) { digitalWrite(LED_BUILTIN, i & 1); delay(100); }
        return;
      }
    } else held = 0;
    delay(20);
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_BUILTIN, OUTPUT);
  settings::load();  // also opens the flash storage used by the recovery reset
  recovery_window();
  settings::load();  // network settings from flash, otherwise defaults.h
  bus::begin();  // releases core 1; injection always on, jumper JP1 decides (G-C = press, C-P = read only)
  net::begin(on_command);
  web::begin(&spa, &fps, []() { return !ctl.busy() && !cmdq.size(); });
  web::set_command(on_command);
  clocksync::begin();
  ctl.set_time_source(clocksync::local);
  rp2040.wdt_begin(8000);
}

void loop() {
  static uint32_t t_pub = 0, t_wdt = 0, t_fps = 0, frames_fps = 0, last_hb = 0;
  uint32_t now = millis();

  sd::RawFrame f;
  while (bus::pop_frame(f)) {
    if (spa.update(f, now)) dirty = true;
  }

  if (ctl.tick(spa, now)) {
    net::publish_result(ctl.result_cmd, ctl.result_ok, ctl.result_detail);
    t_job_end = now;
    dirty = true;
  }
  run_queue(now);
  net::set_clock_trace(ctl.trace());

  // target temperature being driven to: Home Assistant shows it right away (state field target_temp)
  {
    static bool last_p = false;
    static float last_t = 0;
    float t = 0;
    bool p = cmdq.pending_temp(&t) || ctl.temp_target(&t);
    if (p != last_p || (p && t != last_t)) { net::set_target(p, t); last_p = p; last_t = t; dirty = true; }
  }

  // set temperature and clock are only on the bus while the panel shows them: read both once after start
  // (sync job: WARMER once - the first press only shows the set value, measured - then DISPLAY for the clock).
  // Only from the normal display, no panel key for 10 s, bus stable, read/write. Up to 3 tries, 10 min apart.
  static uint32_t t_probe = 0;
  static uint8_t probes = 0;
  static const int sym_set = sd::symbol_by_name("set_temp"), sym_c = sd::symbol_by_name("celsius");
  if ((!spa.set_temp_valid || !spa.clock_valid) && probes < 3 && now > 20000 && (probes == 0 || now - t_probe > 600000) &&
      !ctl.busy() && !cmdq.size() && spa.valid_streak > 500 && now - spa.keys_last_ms > 10000 && !bus::stats.fault &&
      bus::stats.jp1 == bus::JP1_READ_WRITE && spa.sym_active(sym_c) && !spa.sym_active(sym_set)) {
    const char* why = nullptr;
    probes++; t_probe = now;
    if (ctl.cmd_sync(&why)) Serial.println("reading set temperature and clock (sync)");
  }

  clock_auto(now);

  if (now - t_fps >= 2000) {
    // the first window after start is partial (capture starts later), so publish only from the second one
    if (t_fps == 0) { frames_fps = spa.frames; t_fps = now; }
    else fps = (spa.frames - frames_fps) * 1000.0f / (now - t_fps);
    frames_fps = spa.frames;
    t_fps = now;
  }

  net::loop();
  web::loop();
  if ((dirty && now - t_pub >= 500) || now - t_pub >= 30000) {
    net::publish_state(spa, fps);
    t_pub = now;
    dirty = false;
  }

  // LED: on = bus ok, fast blinking = fault lock; without bus a short flash every 2 s (firmware
  // runs), two flashes = setup access point active
  bool bus_ok = spa.have_frame && now - spa.last_frame_ms < 500;
  uint32_t ph = now % 2000;
  bool idle = ph < 60 || (net::setup_ap() && ph >= 250 && ph < 310);
  digitalWrite(LED_BUILTIN, bus::stats.fault ? ((now / 150) & 1) : bus_ok ? true : idle);

  // status line on the USB serial port every 5 s (for checking without network)
  static uint32_t t_log = 0;
  if (now - t_log >= 5000) {
    t_log = now;
    Serial.printf("net=%s ip=%s mqtt=%s frames=%lu fps=%.1f words=%lu resyncs=%lu partial=%u stalls=%lu\n",
                  net::link_name(), net::ip_address(), net::mqtt_connected() ? "on" : "off", (unsigned long)spa.frames,
                  (double)fps, (unsigned long)bus::stats.words, (unsigned long)bus::stats.resyncs,
                  (unsigned)bus::stats.last_partial, (unsigned long)bus::stats.rx_stalls);
  }

  // feed the watchdog only while core 1 is alive
  if (now - t_wdt >= 500) {
    uint32_t hb = bus::stats.heartbeat;
    if (hb != last_hb) rp2040.wdt_reset();
    last_hb = hb;
    t_wdt = now;
  }
}

void setup1() { bus::core1_setup(); }
void loop1() { bus::core1_loop(); }
