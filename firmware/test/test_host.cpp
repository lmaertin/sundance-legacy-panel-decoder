// Host test of the platform-independent firmware parts against recordings (output of dump_frames.py).
// Build and run: firmware/test/run_tests.sh
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <string>
#include <vector>
#include "../sundance_bridge/protocol.h"
#include "../sundance_bridge/spa_state.h"
#include "../sundance_bridge/controller.h"
#include "../sundance_bridge/cmd_queue.h"

using namespace sd;
static int failures = 0;
#define CHECK(c, ...) do { if (!(c)) { failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

// samples -> 12 PIO words as the capture SM delivers them (nibble: bit0 DATA, bit1 KEYS_P, bit2 KEYS_C)
static void to_words(const uint8_t* d, const uint8_t* p, const uint8_t* c, uint32_t w[12]) {
  memset(w, 0, 12 * 4);
  for (int i = 0; i < 96; i++) w[i >> 3] |= (uint32_t)(d[i] | (p[i] << 1) | (c[i] << 2)) << ((i & 7) * 4);
}

static void test_file(const char* path, bool verbose) {
  FILE* fp = fopen(path, "r");
  if (!fp) { printf("cannot open %s\n", path); failures++; return; }
  char line[512];
  int n = 0, text_ok = 0, bytes_ok = 0, plaus = 0, echo = 0, echo_n = 0;
  SpaState s;
  RawFrame prev; bool have_prev = false;
  std::string last_disp;
  SymState last_sym[16] = {};
  float last_water = -1, last_set = -1;
  while (fgets(line, sizeof line, fp)) {
    unsigned t; char ds[100], ks[100], rest[200];
    if (sscanf(line, "%u %96s %96s |%199[^\n]", &t, ds, ks, rest) != 4) continue;
    uint8_t d[96], k[96];
    for (int i = 0; i < 96; i++) { d[i] = ds[i] - '0'; k[i] = ks[i] - '0'; }
    // expected values: text|rotated|inverted|bytes
    char* f1 = strtok(rest, "|"); char* f2 = strtok(nullptr, "|"); char* f3 = strtok(nullptr, "|"); char* f4 = strtok(nullptr, "|");
    std::string exp_text = f1 ? f1 : "";
    bool exp_rot = f2 && atoi(f2), exp_inv = f3 && atoi(f3);

    RawFrame a, b;
    pack_samples(d, k, k, t * 1000u, a);
    uint32_t w[12];
    to_words(d, k, k, w);
    unpack_words(w, t * 1000u, b);
    CHECK(memcmp(&a, &b, sizeof a) == 0, "unpack_words != pack_samples (t=%u)", t);

    uint8_t norm[10]; bool inv;
    normalize(a.data, norm, &inv);
    char hex[21];
    for (int i = 0; i < 10; i++) snprintf(hex + 2 * i, 3, "%02X", norm[i]);
    if (inv == exp_inv && f4 && strcmp(hex, f4) == 0) bytes_ok++;
    DisplayText dt;
    decode_display(norm, dt);
    if (exp_text == dt.text && exp_rot == dt.rotated) text_ok++;
    else if (verbose && text_ok + 5 > n) printf("  text: C++ '%s' rot=%d, Python '%s' rot=%d\n", dt.text, dt.rotated, exp_text.c_str(), exp_rot);
    plaus += plausible(a);
    if (have_prev) { echo_n++; echo += echo_matches(prev, a); }
    CHECK(ctrl_matches_panel(a), "ctrl_matches_panel with KC=KP");
    prev = a; have_prev = true;
    n++;

    s.update(a, t);
    if (s.display_valid && last_disp != s.display.text) {
      if (verbose) printf("  %7.3fs display %s%s\n", t / 1000.0, s.display.text, s.display.rotated ? " (rotated)" : "");
      last_disp = s.display.text;
    }
    for (int i = 0; i < kSymbolCount; i++)
      if (s.sym[i] != last_sym[i]) {
        if (verbose && last_sym[i] != SymState::Unknown)
          printf("  %7.3fs symbol %-13s %s\n", t / 1000.0, kSymbols[i].name, sym_state_name(s.sym[i]));
        last_sym[i] = s.sym[i];
      }
    if (s.water_temp_valid && s.water_temp != last_water) { if (verbose) printf("  %7.3fs water temperature %.1f\n", t / 1000.0, s.water_temp); last_water = s.water_temp; }
    if (s.set_temp_valid && s.set_temp != last_set) { if (verbose) printf("  %7.3fs set temperature %.1f\n", t / 1000.0, s.set_temp); last_set = s.set_temp; }
  }
  fclose(fp);
  printf("%s: %d frames, text equal %d, bytes equal %d, plausible %d, echo %d/%d, last key %s\n", path, n, text_ok,
         bytes_ok, plaus, echo, echo_n, key_name(s.last_key) ? key_name(s.last_key) : "-");
  printf("  symbols at end:");
  for (int i = 0; i < kSymbolCount; i++) if (s.sym[i] != SymState::Off) printf(" %s=%s", kSymbols[i].name, sym_state_name(s.sym[i]));
  printf("\n");
  CHECK(n > 0, "no frames");
  CHECK(text_ok == n, "text differs in %d frames", n - text_ok);
  CHECK(bytes_ok == n, "bytes differ in %d frames", n - bytes_ok);
  CHECK(plaus == n, "%d implausible frames", n - plaus);
  CHECK(echo == echo_n, "echo differs in %d frames", echo_n - echo);
}

static void test_inject_check() {
  RawFrame f = {};
  f.data[5] = 0x60;
  CHECK(check_injected(f, 9) == InjectCheck::NotSeen, "not_seen");
  f.keys_ctrl = 1u << 9;
  CHECK(check_injected(f, 9) == InjectCheck::Ok, "ok");
  f.keys_ctrl |= 1u << 10;
  CHECK(check_injected(f, 9) == InjectCheck::ExtraBits, "extra");
  f.keys_ctrl = 1u << 9; f.echo_ctrl[3] = 1;
  CHECK(check_injected(f, 9) == InjectCheck::EchoChanged, "echo");
  f.echo_ctrl[3] = 0; f.keys_panel = 1u << 6; f.keys_ctrl = (1u << 6) | (1u << 9);
  CHECK(check_injected(f, 9) == InjectCheck::Ok, "ok with panel key");
  CHECK(!ctrl_matches_panel(f), "ctrl_matches_panel must differ");
}

static void test_temperature() {
  float v; char u;
  CHECK(parse_temperature("30.6C", &v, &u) && v > 30.55f && v < 30.65f && u == 'C', "30.6C");
  CHECK(!parse_temperature("306C", &v, &u), "reject 306C without dot");
  CHECK(!parse_temperature(" 2.1A", &v, &u), "2.1A");
  CHECK(!parse_temperature("12:45", &v, &u), "clock");
  CHECK(parse_temperature("101F", &v, &u) && v == 101 && u == 'F', "101F");
}

// ---------------------------------------------------------------- Controller with simulated spa
struct SimPort : PressPort {
  std::vector<int> presses; uint32_t pending = 0; bool has = false; bool fail = false;
  bool request(uint8_t pos, uint8_t, uint32_t id) override { presses.push_back(pos); pending = id; has = true; return true; }
  bool poll(uint32_t* id, bool* ok, const char** r) override {
    if (!has) return false;
    has = false; *id = pending; *ok = !fail; *r = fail ? "not_seen" : "ok"; return true;
  }
};

static SpaState ready_state() {
  SpaState s; s.valid_streak = 1000;
  for (auto& x : s.sym) x = SymState::Off;
  return s;
}

static void test_controller() {
  const char* why;
  { // key
    SimPort p; Controller c(p, 26, 40); SpaState s = ready_state();
    CHECK(c.cmd_key(KEY_DISPLAY, &why), "cmd_key");
    bool fin = false;
    for (uint32_t t = 1; t < 5000 && !fin; t += 10) fin = c.tick(s, t);
    CHECK(fin && c.result_ok && p.presses.size() == 1 && p.presses[0] == KEY_DISPLAY, "key display");
  }
  { // panel lock
    SimPort p; Controller c(p, 26, 40); SpaState s = ready_state();
    s.sym[symbol_by_name("lock")] = SymState::On;
    c.cmd_key(KEY_DISPLAY, &why);
    CHECK(c.tick(s, 1) && !c.result_ok && strcmp(c.result_detail, "panel_lock") == 0 && p.presses.empty(), "panel_lock");
  }
  { // panel key just pressed -> wait, then press
    SimPort p; Controller c(p, 26, 40); SpaState s = ready_state();
    s.keys_last_ms = 100;
    c.cmd_key(KEY_INVERT, &why);
    bool fin = false; uint32_t t;
    for (t = 101; t < 5000 && !fin; t += 10) fin = c.tick(s, t);
    CHECK(fin && c.result_ok && t > 100 + Controller::kPanelQuietMs, "wait after panel key");
  }
  { // switch pump on: symbol changes after the press
    SimPort p; Controller c(p, 26, 40); SpaState s = ready_state();
    int pi = symbol_by_name("pump1");
    c.cmd_switch("pump1", KEY_JETS1, true, &why);
    bool fin = false;
    for (uint32_t t = 1; t < 20000 && !fin; t += 10) {
      if (!p.presses.empty() && t > 300) s.sym[pi] = SymState::On;
      fin = c.tick(s, t);
    }
    CHECK(fin && c.result_ok && p.presses.size() == 1, "pump1 on (%s, %zu presses)", c.result_detail, p.presses.size());
    c.cmd_switch("pump1", KEY_JETS1, true, &why);
    fin = false;
    for (uint32_t t = 20000; t < 21000 && !fin; t += 10) fin = c.tick(s, t);
    CHECK(fin && c.result_ok && strcmp(c.result_detail, "already") == 0 && p.presses.size() == 1, "pump1 already on");
  }
  { // pump does not react -> error after 3 attempts
    SimPort p; Controller c(p, 26, 40); SpaState s = ready_state();
    c.cmd_switch("pump2", KEY_JETS2, true, &why);
    bool fin = false;
    for (uint32_t t = 1; t < 60000 && !fin; t += 10) fin = c.tick(s, t);
    CHECK(fin && !c.result_ok && p.presses.size() == 3, "pump2 not reached (%s, %zu)", c.result_detail, p.presses.size());
  }
  { // heat mode: MODE waits 6 s after a DISPLAY press (DISPLAY, MODE = clock/lock sequence), then toggles
    SimPort p; Controller c(p, 26, 40); SpaState s = ready_state();
    int mi = symbol_by_name("mode_standard");
    s.sym[mi] = SymState::On;
    s.last_key = KEY_DISPLAY; s.keys_last_ms = 1000;   // panel DISPLAY just pressed
    CHECK(c.cmd_mode(false, &why), "cmd_mode");
    bool fin = false; uint32_t t, t_press = 0;
    for (t = 1010; t < 30000 && !fin; t += 10) {
      if (!p.presses.empty() && !t_press) t_press = t;
      if (t_press && t > t_press + 300) s.sym[mi] = SymState::Off;
      fin = c.tick(s, t);
    }
    CHECK(fin && c.result_ok && p.presses.size() == 1 && p.presses[0] == KEY_MODE && t_press >= 1000 + Controller::kSeqMs,
          "mode economy after the DISPLAY window (%s, press at %u)", c.result_detail, (unsigned)t_press);
    CHECK(strcmp(c.result_cmd, "mode") == 0, "result_cmd mode");
  }
  { // injected DISPLAY then MODE key: MODE held back too
    SimPort p; Controller c(p, 26, 40); SpaState s = ready_state();
    c.cmd_key(KEY_DISPLAY, &why);
    bool fin = false; uint32_t t;
    for (t = 1; t < 5000 && !fin; t += 10) fin = c.tick(s, t);
    uint32_t t_disp = t;
    c.cmd_key(KEY_MODE, &why);
    fin = false;
    for (; t < 20000 && !fin; t += 10) fin = c.tick(s, t);
    CHECK(fin && p.presses.size() == 2 && t > t_disp + Controller::kSeqMs - 1000, "MODE after injected DISPLAY waits");
  }
  { // clock: simulated menu (12 h hour with AM/PM, minutes, wrap-around, stores 5 s after the last key)
    for (int probe = 0; probe < 2; probe++) {
      SimPort p; Controller c(p, 26, 40); SpaState s = ready_state();
      int st = symbol_by_name("set_time"), pmi = symbol_by_name("pm");
      int H = 21, M = 50, menu = 0, seq = 0;  // menu 0 normal, 1 hour, 2 minutes; seq counts DISPLAY, MODE
      uint32_t t_last = 0;
      auto show = [&](uint32_t t) {
        if (menu && t - t_last > 5000) menu = 0;
        s.display_valid = true;
        if (menu == 1) { int h12 = H % 12 == 0 ? 12 : H % 12; snprintf(s.display.text, sizeof s.display.text, "%2d.  ", h12); }
        else if (menu == 2) snprintf(s.display.text, sizeof s.display.text, "%02d", M);
        else snprintf(s.display.text, sizeof s.display.text, "27.0C");
        s.sym[st] = menu ? SymState::On : SymState::Off;
        s.sym[pmi] = menu == 1 && H >= 12 ? SymState::On : SymState::Off;
      };
      if (probe) CHECK(c.cmd_clock(0, 0, true, &why), "cmd_clock probe");
      else CHECK(c.cmd_clock(8, 5, false, &why), "cmd_clock");
      size_t seen = 0; bool fin = false; uint32_t t;
      for (t = 1000; t < 200000 && !fin; t += 10) {
        while (seen < p.presses.size()) {
          int k = p.presses[seen++]; t_last = t;
          if (menu == 0) { if (k == KEY_DISPLAY && seq == 0) seq = 1; else if (k == KEY_MODE && seq == 1) seq = 2;
                           else if (k == KEY_DISPLAY && seq == 2) { menu = 1; seq = 0; } else seq = 0; }
          else if (k == KEY_DISPLAY) menu = menu == 1 ? 2 : 0;
          else if (menu == 1) H = (H + (k == KEY_WARMER ? 1 : 23)) % 24;
          else if (menu == 2) M = (M + (k == KEY_WARMER ? 1 : 59)) % 60;
        }
        show(t);
        fin = c.tick(s, t);
      }
      if (probe) CHECK(fin && c.result_ok && H == 21 && M == 50 && strstr(c.trace(), "=9@"),
                       "clock probe (%s)", c.result_detail);
      else CHECK(fin && c.result_ok && H == 8 && M == 5, "clock 08:05 (%s, is %02d:%02d, %zu presses)", c.result_detail, H, M, p.presses.size());
    }
  }
  { // sync: WARMER shows the set temperature for 3 s, then DISPLAY shows the clock
    SimPort p; Controller c(p, 26, 40); SpaState s = ready_state();
    int ci = symbol_by_name("celsius"), si = symbol_by_name("set_temp");
    CHECK(c.cmd_sync(&why), "cmd_sync");
    size_t seen = 0; bool fin = false; uint32_t t, t_w = 0, t_d = 0;
    for (t = 1000; t < 60000 && !fin; t += 10) {
      while (seen < p.presses.size()) { int k = p.presses[seen++]; if (k == KEY_WARMER) t_w = t; if (k == KEY_DISPLAY) t_d = t; }
      bool setmode = t_w && t < t_w + 3000, clk = t_d && t < t_d + 3000;
      s.sym[si] = setmode ? SymState::On : SymState::Off;
      s.sym[ci] = setmode || clk ? SymState::Off : SymState::On;
      if (setmode) { s.set_temp = 28; s.set_temp_valid = true; s.set_temp_seen_ms = t; }
      if (clk) { strcpy(s.clock, "17:09"); s.clock_valid = true; s.clock_seen_ms = t; }
      fin = c.tick(s, t);
    }
    CHECK(fin && c.result_ok && p.presses.size() == 2 && p.presses[0] == KEY_WARMER && p.presses[1] == KEY_DISPLAY &&
          t_d > t_w + 3000, "sync (%s, %zu presses)", c.result_detail, p.presses.size());
  }
  { // clock with date: simulated menu hour, minute, month, day, year (2 digits), weekday
    SimPort p; Controller c(p, 26, 40); SpaState s = ready_state();
    int st = symbol_by_name("set_time"), pmi = symbol_by_name("pm");
    int v[6] = {21, 50, 1, 1, 24, 1};   // hour 24 h, minute, month, day, year, weekday
    int menu = 0, seq = 0; uint32_t t_last = 0;
    // three times in a row from 2000-01-01: ~55 date presses each, only possible because date fields are
    // exempt from the 60-per-10-minutes limit
    uint32_t t = 1000; size_t seen = 0; bool fin = false;
    for (int run = 0; run < 3; run++) {
    if (run) { v[2] = 1; v[3] = 1; v[4] = 0; v[5] = 1; v[0] = 17; v[1] = 9; t += 20000; }  // time already right: only the date moves
    fin = false;
    if (run < 2) CHECK(c.cmd_clock(17, 9, false, &why, 2026, 12, 20), "cmd_clock date");
    else {   // third run: live target from a time source (NTP)
      c.set_time_source([](int tt[6]) { tt[0] = 17; tt[1] = 9; tt[2] = 12; tt[3] = 20; tt[4] = 2026; tt[5] = 1; return true; });
      CHECK(c.cmd_clock_live(true, &why), "cmd_clock_live");
    }
    const int lo[6] = {0, 0, 1, 1, 0, 1}, n[6] = {24, 60, 12, 31, 100, 7};
    for (uint32_t t_end = t + 400000; t < t_end && !fin; t += 10) {
      while (seen < p.presses.size()) {
        int k = p.presses[seen++]; t_last = t;
        if (menu == 0) { if (k == KEY_DISPLAY && seq == 0) seq = 1; else if (k == KEY_MODE && seq == 1) seq = 2;
                         else if (k == KEY_DISPLAY && seq == 2) { menu = 1; seq = 0; } else seq = 0; }
        else if (k == KEY_DISPLAY) menu = menu == 6 ? 0 : menu + 1;
        else { int f = menu - 1, d = k == KEY_WARMER ? 1 : -1; v[f] = lo[f] + ((v[f] - lo[f] + d) % n[f] + n[f]) % n[f]; }
      }
      if (menu && t - t_last > 5000) menu = 0;
      s.display_valid = true;
      if (menu == 1) { int h12 = v[0] % 12 == 0 ? 12 : v[0] % 12; snprintf(s.display.text, sizeof s.display.text, "%2d.  ", h12); }
      else if (menu) snprintf(s.display.text, sizeof s.display.text, "  .%02d", v[menu - 1]);
      else snprintf(s.display.text, sizeof s.display.text, "27.0C");
      s.sym[st] = menu ? SymState::On : SymState::Off;
      s.sym[pmi] = menu == 1 && v[0] >= 12 ? SymState::On : SymState::Off;
      fin = c.tick(s, t);
    }
    CHECK(fin && c.result_ok && v[0] == 17 && v[1] == 9 && v[2] == 12 && v[3] == 20 && v[4] == 26 && v[5] == 1,
          "clock+date run %d (%s; %d:%d %d.%d.%d wd %d)", run, c.result_detail, v[0], v[1], v[3], v[2], v[4], v[5]);
    }
  }
  { // readback check fails
    SimPort p; p.fail = true; Controller c(p, 26, 40); SpaState s = ready_state();
    c.cmd_key(KEY_DISPLAY, &why);
    bool fin = false;
    for (uint32_t t = 1; t < 5000 && !fin; t += 10) fin = c.tick(s, t);
    CHECK(fin && !c.result_ok && strcmp(c.result_detail, "not_seen") == 0, "not_seen passed on");
  }
  { // set temperature: first press only shows it, then 0.5 steps (simulation, step size open)
    SimPort p; Controller c(p, 26, 40); SpaState s = ready_state();
    float sp = 37.0f; bool shown = false; uint32_t shown_until = 0; size_t seen = 0;
    s.set_temp_valid = true; s.set_temp = 37.0f; s.set_temp_seen_ms = 0;
    CHECK(c.cmd_set_temp(38.5f, &why), "cmd_set_temp");
    CHECK(!c.cmd_set_temp(38.0f, &why) && strcmp(why, "busy") == 0, "busy");
    bool fin = false; uint32_t t;
    for (t = 1000; t < 120000 && !fin; t += 10) {
      while (seen < p.presses.size()) {
        int k = p.presses[seen++];
        if (shown && t < shown_until) sp += (k == KEY_WARMER ? 0.5f : -0.5f);
        shown = true; shown_until = t + 3000;
      }
      if (shown && t < shown_until) { s.set_temp = sp; s.set_temp_seen_ms = t; }
      fin = c.tick(s, t);
    }
    CHECK(fin && c.result_ok && sp == 38.5f, "set temperature 38.5 (%s, is %.1f, %zu presses)", c.result_detail, sp, p.presses.size());
    Controller c2(p, 26, 40);
    CHECK(!c2.cmd_set_temp(45, &why) && strcmp(why, "out_of_range") == 0, "out_of_range");
  }
}

static void test_cmd_queue() {
  CmdQueue q;
  QueuedCmd k; k.kind = QueuedCmd::Key; k.key = KEY_WARMER;
  CHECK(q.push(k) && q.push(k), "two WARMER presses queued");
  QueuedCmd t; t.kind = QueuedCmd::Temp; t.temp = 27;
  CHECK(q.push(t), "temp queued");
  t.temp = 29;
  CHECK(q.push(t) && q.size() == 3, "second temp replaces the first (size %d)", q.size());
  QueuedCmd sw; sw.kind = QueuedCmd::Switch; strcpy(sw.sym, "pump1"); sw.on = true;
  q.push(sw); sw.on = false; q.push(sw);
  CHECK(q.size() == 4, "switch coalesced (size %d)", q.size());
  for (int i = q.size(); i < CmdQueue::kMax; i++) q.push(k);
  CHECK(!q.push(k), "full queue rejects");
  QueuedCmd o;
  q.pop(o); CHECK(o.kind == QueuedCmd::Key, "order 1");
  q.pop(o); CHECK(o.kind == QueuedCmd::Key, "order 2");
  q.pop(o); CHECK(o.kind == QueuedCmd::Temp && o.temp == 29, "latest temp");
  q.pop(o); CHECK(o.kind == QueuedCmd::Switch && !o.on, "latest switch state");
}

int main(int argc, char** argv) {
  bool verbose = getenv("VERBOSE") != nullptr;
  test_inject_check();
  test_temperature();
  test_controller();
  test_cmd_queue();
  for (int i = 1; i < argc; i++) test_file(argv[i], verbose);
  printf(failures ? "%d FAILURES\n" : "all tests ok\n", failures);
  return failures ? 1 : 0;
}
