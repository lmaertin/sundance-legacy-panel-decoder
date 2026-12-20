#include "controller.h"
#include <stdio.h>
#include <string.h>

namespace sd {

static float fabs_(float x) { return x < 0 ? -x : x; }

bool Controller::done(bool ok, const char* detail) {
  result_ok = ok;
  snprintf(result_detail, sizeof result_detail, "%s", detail);
  job_ = Job::None;
  seq_ok_ = false;
  step_ = Step::Start;
  return true;
}

bool Controller::rate_ok(uint32_t now) {
  // ring buffer of the last kRateLimit presses: the oldest must be > 10 min ago
  uint32_t oldest = press_times_[press_idx_];
  return oldest == 0 || now - oldest > 600000u;
}

bool Controller::cmd_key(int pos, const char** why) {
  if (busy()) { *why = "busy"; return false; }
  if (pos < kKeyFirst || pos > kKeyLast) { *why = "bad_key"; return false; }
  job_ = Job::Key; step_ = Step::Start; key_ = pos; result_cmd = key_name(pos);
  return true;
}

bool Controller::cmd_switch(const char* symbol, int key, bool on, const char** why) {
  if (busy()) { *why = "busy"; return false; }
  int idx = symbol_by_name(symbol);
  if (idx < 0 || key < kKeyFirst || key > kKeyLast) { *why = "bad_switch"; return false; }
  job_ = Job::Switch; step_ = Step::Start; sym_ = idx; key_ = key; want_on_ = on; tries_ = 0;
  result_cmd = kSymbols[idx].name;
  return true;
}

bool Controller::cmd_mode(bool standard, const char** why) {
  if (!cmd_switch("mode_standard", KEY_MODE, standard, why)) return false;
  result_cmd = "mode";
  return true;
}

bool Controller::cmd_clock(int hour, int minute, bool probe, const char** why, int year, int month, int day) {
  if (busy()) { *why = "busy"; return false; }
  bool date = year > 0;
  if (!probe && (hour < 0 || hour > 23 || minute < 0 || minute > 59)) { *why = "bad_time"; return false; }
  if (!probe && date && (year < 2000 || year > 2099 || month < 1 || month > 12 || day < 1 || day > 31)) {
    *why = "bad_date"; return false;
  }
  job_ = Job::Clock; step_ = Step::Start; cstep_ = CStep::Disp1; seq_ok_ = true;
  c_t_[0] = hour; c_t_[1] = minute; c_t_[2] = month; c_t_[3] = day; c_t_[4] = year; c_t_[5] = 0;
  if (date && !probe) {
    // weekday 1 = Sunday .. 7 = Saturday (manual); Sakamoto's method
    static const int t[] = {0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4};
    int y = year - (month < 3);
    c_t_[5] = (y + y / 4 - y / 100 + y / 400 + t[month - 1] + day) % 7 + 1;
  }
  c_last_ = date ? 5 : 1;
  c_field_ = 0; c_changed_ = false; c_live_ = false;
  c_probe_ = probe; c_dir_ = 0; c_prev_ = -1; c_flips_ = 0; c_wait_change_ = false; c_wait_field_ = false;
  c_extra_disp_ = false;
  presses_ = 0; t_job_ = 0; trace_[0] = 0; trace_last_ = -2;
  result_cmd = "clock";
  return true;
}

bool Controller::cmd_clock_live(bool date, const char** why) {
  int t[6];
  if (!time_src_ || !time_src_(t)) { *why = "no_time"; return false; }
  if (!cmd_clock(t[0], t[1], false, why, date ? t[4] : -1, t[2], t[3])) return false;
  c_live_ = true;
  return true;
}

void Controller::trace_add(const char* fmt, int a, int b) {
  size_t l = strlen(trace_);
  if (l + 12 >= sizeof trace_) return;
  snprintf(trace_ + l, sizeof trace_ - l, fmt, a, b);
}

int Controller::read_number(const SpaState& s) {
  if (!s.display_valid) return -1;
  int v = 0, n = 0;
  for (const char* p = s.display.text; *p; p++) {
    if (*p >= '0' && *p <= '9') { v = v * 10 + (*p - '0'); n++; }
    else if (*p != ' ' && *p != '.') return -1;   // letters, colon: not a plain number (menu shows " 2." , measured)
  }
  return n >= 1 && n <= 4 ? v : -1;              // up to 4 digits (year, format not measured yet)
}

// field names for results and the trace
static const char* const kFieldName[] = {"hour", "minute", "month", "day", "year", "weekday"};

bool Controller::tick_clock(const SpaState& s, uint32_t now) {
  if (!t_job_) t_job_ = now ? now : 1;
  if (now - t_job_ > 180000) return done(false, "clock_timeout");
  static const int set_time = symbol_by_name("set_time"), pm = symbol_by_name("pm");
  bool in_menu = s.sym_active(set_time);
  { int v = in_menu ? read_number(s) : -1; if (v != trace_last_) { trace_add("=%d@%d ", v, (int)((now - t_job_) / 100)); trace_last_ = v; } }
  // a finished press: wait for the value to change (WARMER/COOLER), or for the next field (DISPLAY)
  if (step_ == Step::Settle) {
    if (c_wait_field_) {
      // next field: its value may equal the previous one, so wait for a change or 1.5 s at most
      int v = read_number(s);
      if ((v >= 0 && v != c_prev_) || now - t_step_ > 1500) {
        c_wait_field_ = false; t_step_ = now;
        trace_add("[%d]@%d ", c_field_, (int)((now - t_job_) / 100));
      }
      return false;
    }
    if (c_wait_change_) {
      int v = read_number(s);
      // the spa ignores a key that follows the last change too quickly (measured 2026-12-20: a press 0.2 s
      // after the change had no effect), so pause kClockGapMs after every change
      if (v >= 0 && v != c_prev_) { c_wait_change_ = false; c_flips_ = 0; t_step_ = now; return false; }
      else if (now - t_step_ > kMenuWaitMs) {
        // value did not move: try the same direction once more, then the other one (no wrap-around at the end)
        c_wait_change_ = false; step_ = Step::Start;
        if (++c_flips_ > 4) {
          char b[24]; snprintf(b, sizeof b, "%s_stuck", kFieldName[c_field_]); return done(false, b);
        }
        if (c_flips_ % 2 == 0) c_dir_ = -c_dir_;
      } else return false;
    } else {
      if (now - t_step_ < kClockGapMs) return false;
      step_ = Step::Start;
    }
  }
  if (step_ != Step::WaitQuiet && step_ != Step::Start) return false;
  switch (cstep_) {
    case CStep::Disp1:
      if (step_ == Step::Start && (in_menu || !s.display_valid)) return done(false, "display_busy");
      { bool r = start_press(s, now, KEY_DISPLAY); if (step_ == Step::Pressing) cstep_ = CStep::Mode; return r; }
    case CStep::Mode:
      { bool r = start_press(s, now, KEY_MODE); if (step_ == Step::Pressing) cstep_ = CStep::Disp2; return r; }
    case CStep::Disp2:
      { bool r = start_press(s, now, KEY_DISPLAY); if (step_ == Step::Pressing) { cstep_ = CStep::WaitMenu; t_step_ = now; } return r; }
    case CStep::WaitMenu:
      if (!in_menu || read_number(s) < 0) {
        if (now - t_step_ > kMenuWaitMs) return done(false, "no_clock_menu");
        return false;
      }
      cstep_ = CStep::Field;
      trace_add("[%d]@%d ", 0, (int)((now - t_job_) / 100));
      // fall through
    case CStep::Field: {
      if (!in_menu) return done(false, "menu_closed");
      int raw = read_number(s);
      if (raw < 0) return done(false, "unreadable");
      if (c_live_ && time_src_) {   // follow the clock (minute may roll over while the job runs)
        int t[6];
        if (time_src_(t)) for (int i = 0; i < 6; i++) if (i != 4 || c_last_ > 1) c_t_[i] = t[i];
      }
      int f = c_field_, v = raw, target = c_t_[f], range = 0;
      switch (f) {
        case 0: if (raw > 12) return done(false, "hour_unreadable");
                v = raw % 12 + (s.sym_active(pm) ? 12 : 0); range = 24; break;   // 12 h display + AM/PM (measured)
        case 1: range = 60; break;
        case 2: range = 12; break;
        case 3: range = 31; break;
        case 4: if (raw < 100) target %= 100; range = 0; break;                  // 2 or 4 digits: not measured
        case 5: range = 7; break;
      }
      if (c_probe_ || v == target) {
        c_prev_ = raw; c_dir_ = 0; c_flips_ = 0;
        if (f >= c_last_) { cstep_ = CStep::WaitExit; t_step_ = now; return false; }
        bool r = start_press(s, now, KEY_DISPLAY);
        if (step_ == Step::Pressing) { c_field_++; c_wait_field_ = true; }
        return r;
      }
      if (!c_dir_) {
        if (range) {
          int up = ((target - v) % range + range) % range;
          c_dir_ = up <= range / 2 ? 1 : -1;
        } else c_dir_ = target > v ? 1 : -1;
      }
      if (++presses_ > (c_last_ > 1 ? kMaxDatePresses : kMaxClockPresses)) return done(false, "too_many_presses");
      c_prev_ = raw; c_changed_ = true;
      bool r = start_press(s, now, c_dir_ > 0 ? KEY_WARMER : KEY_COOLER);
      if (step_ == Step::Pressing) c_wait_change_ = true;
      return r;
    }
    case CStep::WaitExit:
      // The spa stores 5 s after the last key and goes back to normal. Measured 2026-12-20: after the minutes
      // were changed the menu stayed open (> 20 s); one more DISPLAY (month field) and the spa went back and
      // stored the time 5 s later. Without changes it left by itself.
      if (in_menu) {
        if (!c_extra_disp_ && now - t_step_ > 7000) {
          bool r = start_press(s, now, KEY_DISPLAY);
          if (step_ == Step::Pressing) { c_extra_disp_ = true; trace_add("X%d@%d ", 0, (int)((now - t_job_) / 100)); }
          return r;
        }
        if (now - t_step_ > 15000) return done(false, "menu_stays");
        return false;
      }
      if (c_probe_) return done(true, c_last_ > 1 ? "probe date: see clock_trace" : "probe: see clock_trace");
      {
        char b[40];
        if (c_last_ > 1) snprintf(b, sizeof b, "set %04d-%02d-%02d %02d:%02d", c_t_[4], c_t_[2], c_t_[3], c_t_[0], c_t_[1]);
        else snprintf(b, sizeof b, "set %02d:%02d", c_t_[0], c_t_[1]);
        return done(true, b);
      }
  }
  return false;
}

bool Controller::cmd_sync(const char** why) {
  if (busy()) { *why = "busy"; return false; }
  job_ = Job::Sync; step_ = Step::Start; sstep_ = SStep::Warmer; t_job_ = 0;
  result_cmd = "sync";
  return true;
}

bool Controller::tick_sync(const SpaState& s, uint32_t now) {
  if (!t_job_) t_job_ = now ? now : 1;
  if (now - t_job_ > 30000) return done(false, "sync_timeout");
  static const int set_temp = symbol_by_name("set_temp"), set_time = symbol_by_name("set_time"),
                   celsius = symbol_by_name("celsius");
  if (step_ == Step::Settle) { t_sync_ = t_step_; step_ = Step::Start; }  // press finished at t_step_
  char b[48];
  switch (sstep_) {
    case SStep::Warmer:
      // only from the normal display (water temperature), never inside a menu
      if (step_ == Step::Start && (s.sym_active(set_time) || !s.sym_active(celsius)))
        return done(false, "display_busy");
      if (s.sym_active(set_temp)) { sstep_ = SStep::WaitTemp; t_sync_ = now; return false; }  // already shown
      { bool r = start_press(s, now, KEY_WARMER); if (step_ == Step::Pressing) sstep_ = SStep::WaitTemp; return r; }
    case SStep::WaitTemp:
      if (step_ != Step::Start) return false;
      if (s.set_temp_valid && s.set_temp_seen_ms >= t_sync_) { sstep_ = SStep::WaitBack; t_sync_ = now; return false; }
      if (now - t_sync_ > 4000) { sstep_ = SStep::WaitBack; t_sync_ = now; }
      return false;
    case SStep::WaitBack:  // set temperature display goes back by itself after a few seconds
      if (s.sym_active(set_temp) && now - t_sync_ < 10000) return false;
      sstep_ = SStep::Display;
      return false;
    case SStep::Display:
      { bool r = start_press(s, now, KEY_DISPLAY); if (step_ == Step::Pressing) sstep_ = SStep::WaitClock; return r; }
    case SStep::WaitClock:
      if (step_ != Step::Start) return false;
      if (s.clock_valid && s.clock_seen_ms >= t_sync_) {
        // clock in 24 h plus what the panel showed: 12 h with AM/PM, e.g. "clock 17:52 (5:52 PM)"
        int h = 0, m = 0;
        sscanf(s.clock, "%d:%d", &h, &m);
        char c[24];
        snprintf(c, sizeof c, "clock %s (%d:%02d %s)", s.clock, h % 12 ? h % 12 : 12, m, h >= 12 ? "PM" : "AM");
        if (s.set_temp_valid) snprintf(b, sizeof b, "set %.1f, %s", (double)s.set_temp, c);
        else snprintf(b, sizeof b, "set temp not read, %s", c);
        return done(s.set_temp_valid, b);
      }
      if (now - t_sync_ > 4000) return done(false, s.set_temp_valid ? "no_clock" : "nothing_read");
      return false;
  }
  return false;
}

bool Controller::cmd_set_temp(float target, const char** why) {
  if (busy()) { *why = "busy"; return false; }
  if (!(target >= tmin_ && target <= tmax_)) { *why = "out_of_range"; return false; }
  job_ = Job::Temp; step_ = Step::Start; target_ = target; presses_ = 0;
  last_val_ = -1000; last_dir_ = 0; same_count_ = 0;
  result_cmd = "set_temp";
  return true;
}

bool Controller::retarget(float target) {
  if (job_ != Job::Temp || !(target >= tmin_ && target <= tmax_)) return false;
  target_ = target;
  last_val_ = -1000; last_dir_ = 0; same_count_ = 0;
  return true;
}

bool Controller::start_press(const SpaState& s, uint32_t now, int pos) {
  if (s.symbol("lock") == SymState::On) return done(false, "panel_lock");
  if (s.valid_streak < 125) return done(false, "bus_not_ready");
  if (s.keys_now || (s.keys_last_ms && now - s.keys_last_ms < kPanelQuietMs)) {
    if (step_ != Step::WaitQuiet) { step_ = Step::WaitQuiet; t_step_ = now; }
    else if (now - t_step_ > 5000) return done(false, "panel_busy");
    return false;
  }
  if (pos == KEY_MODE && !seq_ok_) {
    bool disp = (t_display_ && now - t_display_ < kSeqMs) ||
                (s.last_key == KEY_DISPLAY && s.keys_last_ms && now - s.keys_last_ms < kSeqMs);
    if (disp) return false;  // try again in the next tick; the window ends by itself
  }
  // date fields (month .. weekday) are exempt from the 10-minute limit: after a power cut the spa starts at
  // 2000-01-02 (measured) and needs ~50 presses for the date alone. The job itself is capped (kMaxDatePresses),
  // and it only gets here after hour and minute passed the normal limit.
  bool exempt = job_ == Job::Clock && c_field_ >= 2;
  if (!exempt && !rate_ok(now)) return done(false, "rate_limit");
  if (!port_.request((uint8_t)pos, kPressFrames, ++press_id_)) return done(false, "queue_full");
  if (!exempt) {
    press_times_[press_idx_] = now ? now : 1;
    press_idx_ = (press_idx_ + 1) % kRateLimit;
  }
  if (job_ == Job::Clock) trace_add("%c@%d ", pos == KEY_DISPLAY ? 'D' : pos == KEY_MODE ? 'M' : pos == KEY_WARMER ? 'W' : pos == KEY_COOLER ? 'C' : '?', (int)((now - t_job_) / 100));
  if (pos == KEY_DISPLAY) t_display_ = now ? now : 1;
  key_ = pos;
  step_ = Step::Pressing;
  t_step_ = now;
  return false;
}

bool Controller::tick(const SpaState& s, uint32_t now) {
  if (job_ == Job::None) {
    uint32_t id; bool ok; const char* why;
    while (port_.poll(&id, &ok, &why)) {}  // discard late results
    return false;
  }

  if (step_ == Step::Pressing) {
    uint32_t id; bool ok; const char* why;
    while (port_.poll(&id, &ok, &why)) {
      if (id != press_id_) continue;
      if (!ok) return done(false, why);
      if (job_ == Job::Key) return done(true, "ok");
      step_ = Step::Settle;
      t_step_ = now;
      return false;
    }
    if (now - t_step_ > 2000) return done(false, "no_reply");
    return false;
  }

  if (job_ == Job::Key) return start_press(s, now, key_);
  if (job_ == Job::Clock) return tick_clock(s, now);
  if (job_ == Job::Sync) return tick_sync(s, now);

  if (job_ == Job::Switch) {
    SymState st = s.sym[sym_];
    if (step_ == Step::Settle) {
      if (st == before_ && now - t_step_ < kToggleWaitMs) return false;
      step_ = Step::Start;
    }
    SymState want = want_on_ ? SymState::On : SymState::Off;
    if (st == want) return done(true, tries_ ? "ok" : "already");
    if (st != SymState::On && st != SymState::Off) return done(false, "state_unknown");
    if (tries_ >= kMaxToggleTries) return done(false, "not_reached");
    if (step_ != Step::WaitQuiet) { before_ = st; }
    bool r = start_press(s, now, key_);
    if (step_ == Step::Pressing) tries_++;
    return r;
  }

  // Job::Temp: set temperature via WARMER/COOLER, read the displayed set value each time
  if (step_ == Step::Settle) {
    if (now - t_step_ < kSettleMs) return false;
    step_ = Step::Start;
  }
  bool fresh = s.set_temp_valid && now - s.set_temp_seen_ms < 300;
  int dir;
  if (fresh) {
    float v = s.set_temp, diff = target_ - v;
    if (fabs_(diff) < 0.05f) return done(true, "ok");
    dir = diff > 0 ? 1 : -1;
    if (last_dir_ && dir != last_dir_) {
      char buf[40];
      snprintf(buf, sizeof buf, "closest %.1f", (double)v);
      return done(true, buf);
    }
    if (v == last_val_ && dir == last_dir_) {
      if (++same_count_ >= 3) return done(false, "limit");
    } else same_count_ = 0;
    if (step_ != Step::WaitQuiet) { last_val_ = v; last_dir_ = dir; }
  } else {
    // set temperature not shown yet: the first press shows it (direction from the last known value)
    dir = (s.set_temp_valid && s.set_temp > target_) ? -1 : 1;
  }
  if (presses_ >= kMaxTempPresses) return done(false, "too_many_presses");
  bool r = start_press(s, now, dir > 0 ? KEY_WARMER : KEY_COOLER);
  if (step_ == Step::Pressing) presses_++;
  return r;
}

}  // namespace sd
