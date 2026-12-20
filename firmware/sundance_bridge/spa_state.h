// Spa state from the frame stream (no Pico dependencies, testable on the host).
#pragma once
#include "protocol.h"

namespace sd {

enum class SymState : uint8_t { Unknown, Off, On, Blink };
const char* sym_state_name(SymState s);

class SpaState {
 public:
  static constexpr int kLongWindow = 250;   // about 2 s (a frame every 8.04 ms, measured)
  static constexpr int kShortWindow = 16;   // about 130 ms
  static constexpr int kDotWindow = 8;      // dot flicker: best variant out of 8 frames
  static constexpr uint32_t kWaterStableMs = 5000;  // boot display counts down from 40.0C -> report only stable values

  void reset();
  // Returns true if something worth reporting has changed.
  bool update(const RawFrame& raw, uint32_t now_ms);

  // --- Bus
  uint32_t frames = 0, implausible = 0;
  bool have_frame = false;
  uint32_t last_frame_ms = 0;
  uint32_t valid_streak = 0;            // consecutive plausible frames

  // --- Display
  uint8_t data[10] = {};                // normalized bytes of the last frame
  DisplayText display = {};             // stable display (4 equal frames, best dot variant)
  bool display_valid = false;

  // --- Values
  bool water_temp_valid = false;
  float water_temp = 0;
  bool set_temp_valid = false;
  float set_temp = 0;
  uint32_t set_temp_seen_ms = 0;        // last frame in set-temperature mode
  bool clock_valid = false;
  char clock[8] = {};
  uint32_t clock_seen_ms = 0;           // last frame that showed the clock (with AM/PM)

  // --- Panel keys
  uint16_t keys_now = 0;                // pressed in this frame
  uint32_t keys_last_ms = 0;            // last frame with a panel key pressed
  int last_key = -1;
  // history of key presses, newest first; every bit 0..15 counts (unknown positions too, for diagnosis)
  struct KeyEvent { int8_t key; uint32_t t_ms; uint32_t dur_ms; bool held; bool ctrl; };  // ctrl: seen on KEYS_CTRL (GP4) too
  static constexpr int kKeyLog = 12;
  KeyEvent key_log[kKeyLog] = {};
  int key_log_n = 0;
  uint16_t keys_raw_now = 0;            // all 16 key bits of the last frame

  // --- Symbols
  SymState sym[16] = {};
  bool sym_active(int idx) const;       // short window: currently on
  SymState symbol(const char* name) const;

 private:
  void push_sym(int idx, bool v);
  uint8_t long_bits_[16][(kLongWindow + 7) / 8] = {};
  uint16_t long_count_[16] = {};
  uint16_t short_bits_[16] = {};
  int long_pos_ = 0, long_fill_ = 0, short_fill_ = 0;

  RawFrame prev_ = {};
  bool have_prev_ = false;

  char cand_[kDotWindow][16] = {};
  int cand_n_ = 0;
  bool cand_rot_ = false, cand_clock_ = false;

  float water_cand_ = -1000;
  uint32_t water_cand_since_ = 0;
};

}  // namespace sd
