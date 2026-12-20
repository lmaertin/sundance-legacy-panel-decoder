// Queue for commands from Home Assistant / the admin panel. The spa takes one key press at a time and
// needs a pause between presses, but Home Assistant sends e.g. two WARMER presses or several set
// temperatures within a few hundred ms. Commands wait here and are started one after the other.
// - Key presses are kept in order (repeats are the point: WARMER 2x, setting the clock).
// - Set temperature: only the latest target counts (a queued one is replaced; a running one is retargeted
//   by the caller).
// - Switches: only the latest wanted state per switch counts.
// - At most kMax entries; older than kMaxAgeMs when their turn comes = dropped ("expired").
// No Pico dependencies (host tests).
#pragma once
#include <stdint.h>
#include <string.h>

namespace sd {

struct QueuedCmd {
  enum Kind : uint8_t { Key, Switch, Temp, Mode, Clock, Sync } kind = Key;
  int key = -1;          // Key: key position; Switch: key that toggles it
  char sym[12] = {};     // Switch: symbol name (pump1, pump2, blower)
  bool on = false;       // Switch: wanted state; Mode: true = standard, false = economy
  float temp = 0;        // Temp: target
  int8_t hour = 0, minute = 0, month = -1, day = -1;  // Clock: target (probe: only read)
  int16_t year = -1;     // Clock: > 0 = set the date too
  bool probe = false;
  bool live = false;     // Clock: target = NTP time of the bridge (with date)
  uint32_t t_ms = 0;     // time queued
  char sub[24] = {};     // command name for the result ("key", "switch/pump1", "set_temp")
};

class CmdQueue {
 public:
  static constexpr int kMax = 8;                  // 8 presses = enough for clock setting steps, ~8 s of work
  static constexpr uint32_t kMaxAgeMs = 30000;    // older commands are stale (state changed meanwhile)
  static constexpr uint32_t kGapMs = 800;         // pause between two commands (key released, panel settled)

  // false = queue full (command rejected)
  bool push(const QueuedCmd& c) {
    for (int i = 0; i < n_; i++) {
      QueuedCmd& q = at(i);
      if (c.kind == QueuedCmd::Temp && q.kind == QueuedCmd::Temp) { q.temp = c.temp; q.t_ms = c.t_ms; return true; }
      if (c.kind == QueuedCmd::Mode && q.kind == QueuedCmd::Mode) { q.on = c.on; q.t_ms = c.t_ms; return true; }
      if (c.kind == QueuedCmd::Clock && q.kind == QueuedCmd::Clock) { q = c; return true; }
      if (c.kind == QueuedCmd::Sync && q.kind == QueuedCmd::Sync) return true;
      if (c.kind == QueuedCmd::Switch && q.kind == QueuedCmd::Switch && strcmp(q.sym, c.sym) == 0) {
        q.on = c.on; q.t_ms = c.t_ms; return true;
      }
    }
    if (n_ >= kMax) return false;
    buf_[(head_ + n_) % kMax] = c;
    n_++;
    return true;
  }
  bool pop(QueuedCmd& out) {
    if (!n_) return false;
    out = buf_[head_];
    head_ = (head_ + 1) % kMax;
    n_--;
    return true;
  }
  int size() const { return n_; }
  // target of a queued set temperature command (there is at most one)
  bool pending_temp(float* t) const {
    for (int i = 0; i < n_; i++) {
      const QueuedCmd& q = buf_[(head_ + i) % kMax];
      if (q.kind == QueuedCmd::Temp) { *t = q.temp; return true; }
    }
    return false;
  }
  void clear() { n_ = 0; }

 private:
  QueuedCmd& at(int i) { return buf_[(head_ + i) % kMax]; }
  QueuedCmd buf_[kMax];
  int head_ = 0, n_ = 0;
};

}  // namespace sd
