// Commands from Home Assistant -> key sequences. Works only with what the bus shows
// (read the state first, then press, then check the result). No Pico dependencies.
#pragma once
#include "spa_state.h"

namespace sd {

// Injection interface (on the Pico: bus::request_press / bus::pop_done).
struct PressPort {
  virtual bool request(uint8_t pos, uint8_t frames, uint32_t id) = 0;
  // Result of a press: true if one is available; ok = confirmed by the readback check
  virtual bool poll(uint32_t* id, bool* ok, const char** reason) = 0;
  virtual ~PressPort() {}
};

class Controller {
 public:
  static constexpr uint8_t kPressFrames = 25;          // about 200 ms, like a short press (plausible)
  static constexpr uint32_t kPanelQuietMs = 1500;      // no panel key for this long before injecting
  static constexpr uint32_t kSettleMs = 700;           // wait time after a press
  static constexpr uint32_t kToggleWaitMs = 4000;      // max. wait for a symbol change
  static constexpr int kMaxToggleTries = 3;
  static constexpr int kMaxTempPresses = 40;
  static constexpr int kRateLimit = 60;                // presses per 10 minutes (safety limit)
  // DISPLAY followed by MODE within 5 s opens the clock setting (DISPLAY, MODE, DISPLAY) or the key lock
  // (DISPLAY, MODE, WARMER) - manual, plausible. MODE is therefore held back for kSeqMs after any DISPLAY
  // press (panel or injected), so a mode change can never become the start of such a sequence.
  static constexpr uint32_t kSeqMs = 6000;

  Controller(PressPort& port, float temp_min, float temp_max) : port_(port), tmin_(temp_min), tmax_(temp_max) {}

  // Commands; false + reason if rejected immediately
  bool cmd_key(int pos, const char** why);
  bool cmd_switch(const char* symbol, int key, bool on, const char** why);
  bool cmd_set_temp(float target, const char** why);
  // Spa clock (manual 12.3, plausible): DISPLAY, MODE, DISPLAY within 5 s opens the hour (12 h display with AM/PM),
  // WARMER/COOLER = +/- 1 h, DISPLAY = minutes, WARMER/COOLER = +/- 1 min, 5 s without a key = stored.
  // hour 0..23, minute 0..59. probe = only open the menu, read hour and minutes, change nothing (detail = what was seen).
  // with year > 0 also the date (manual 12.4): DISPLAY after the minutes = month, day, year, weekday (1 = Sunday);
  // the weekday is computed. probe with year > 0 walks through all fields.
  bool cmd_clock(int hour, int minute, bool probe, const char** why, int year = -1, int month = -1, int day = -1);
  // Live target (NTP): the targets are taken from the time source before each field, so a job that takes a
  // minute still ends on the current time. src fills hour, minute, month, day, year, weekday (1 = Sunday)
  // and returns false while no valid time is there.
  typedef bool (*TimeSource)(int t[6]);
  void set_time_source(TimeSource src) { time_src_ = src; }
  bool cmd_clock_live(bool date, const char** why);
  static constexpr uint32_t kMenuWaitMs = 3000;   // max. wait for the menu / a changed value after a press
  static constexpr int kMaxClockPresses = 50;
  static constexpr int kMaxDatePresses = 160;          // time + date job (worst case ~140: 12+30+6+15+73+3, year counted straight)
  static constexpr uint32_t kClockGapMs = 800;     // pause after a press / a change before the next press

  // Read what the bus only shows on request (after a restart): WARMER once (the first press only shows the
  // set temperature, measured), wait until the panel is back, then DISPLAY once (shows the clock, measured).
  bool cmd_sync(const char** why);

  // heat mode via MODE (toggles STANDARD <-> economy, measured 2026-12-12); checked with the mode_standard symbol
  bool cmd_mode(bool standard, const char** why);
  // running set temperature job: continue towards a new target (false if none is running)
  bool retarget(float target);

  // call regularly; true when a command has finished (result in result_*)
  bool tick(const SpaState& s, uint32_t now_ms);

  bool busy() const { return job_ != Job::None; }
  // clock job trace (diagnosis): key letters with time in 0.1 s since the job start, "=n" displayed number changes
  const char* trace() const { return trace_; }
  // target of a running set temperature job
  bool temp_target(float* t) const { if (job_ != Job::Temp) return false; *t = target_; return true; }
  const char* result_cmd = "";
  bool result_ok = false;
  char result_detail[64] = {};

 private:
  enum class Job : uint8_t { None, Key, Switch, Temp, Clock, Sync };
  enum class SStep : uint8_t { Warmer, WaitTemp, WaitBack, Display, WaitClock };
  bool tick_sync(const SpaState& s, uint32_t now);
  SStep sstep_ = SStep::Warmer;
  uint32_t t_sync_ = 0;
  // clock job phases
  enum class CStep : uint8_t { Disp1, Mode, Disp2, WaitMenu, Field, WaitExit };
  bool tick_clock(const SpaState& s, uint32_t now);
  static int read_number(const SpaState& s);   // 1..2 digit number on the display, -1 if none
  enum class Step : uint8_t { Start, WaitQuiet, Pressing, Settle };

  bool start_press(const SpaState& s, uint32_t now, int pos);
  bool done(bool ok, const char* detail);
  bool rate_ok(uint32_t now);

  PressPort& port_;
  float tmin_, tmax_;
  Job job_ = Job::None;
  Step step_ = Step::Start;
  uint32_t t_step_ = 0, press_id_ = 0;
  int key_ = -1, sym_ = -1, tries_ = 0, presses_ = 0;
  bool want_on_ = false;
  SymState before_ = SymState::Unknown;
  float target_ = 0, last_val_ = 0;
  int last_dir_ = 0, same_count_ = 0;
  uint32_t press_times_[kRateLimit] = {};
  int press_idx_ = 0;
  uint32_t t_display_ = 0;   // last injected DISPLAY press
  bool seq_ok_ = false;      // clock job: DISPLAY, MODE allowed
  CStep cstep_ = CStep::Disp1;
  TimeSource time_src_ = nullptr;
  bool c_live_ = false;
  int c_t_[6] = {};          // targets: hour, minute, month, day, year, weekday
  int c_field_ = 0, c_last_ = 1, c_dir_ = 0, c_prev_ = -1, c_flips_ = 0;
  bool c_probe_ = false, c_wait_change_ = false, c_wait_field_ = false, c_extra_disp_ = false, c_changed_ = false;
  uint32_t t_job_ = 0;
  char trace_[320] = {};
  int trace_last_ = -2;
  void trace_add(const char* fmt, int a, int b);
};

}  // namespace sd
