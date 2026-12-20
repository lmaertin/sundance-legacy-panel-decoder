#include <stdio.h>
#include "spa_state.h"
#include <string.h>

namespace sd {

const char* sym_state_name(SymState s) {
  switch (s) {
    case SymState::Off: return "off";
    case SymState::On: return "on";
    case SymState::Blink: return "blink";
    default: return "unknown";
  }
}

void SpaState::reset() { *this = SpaState(); }

bool SpaState::sym_active(int idx) const {
  if (idx < 0) return false;
  // no frames yet (start, host tests without frames): fall back to the long-window state
  if (short_fill_ < kShortWindow) return sym[idx] == SymState::On || sym[idx] == SymState::Blink;
  return __builtin_popcount(short_bits_[idx]) >= kShortWindow - 2;
}

SymState SpaState::symbol(const char* name) const {
  int i = symbol_by_name(name);
  return i < 0 ? SymState::Unknown : sym[i];
}

// Long window stores edges (value != previous value): >= 3 edges in about 2 s = blinking (e.g. filter reminder).
// Short window stores values: >= 14 of 16 on = on, <= 2 = off.
void SpaState::push_sym(int idx, bool v) {
  uint16_t prev = short_bits_[idx];
  bool edge = short_fill_ > 0 && ((prev & 1) != (uint16_t)v);
  short_bits_[idx] = (uint16_t)((prev << 1) | (v ? 1 : 0));

  uint8_t& byte = long_bits_[idx][long_pos_ >> 3];
  uint8_t mask = (uint8_t)(1u << (long_pos_ & 7));
  if (long_fill_ >= kLongWindow && (byte & mask)) long_count_[idx]--;
  if (edge) { byte |= mask; long_count_[idx]++; } else byte &= (uint8_t)~mask;
}

bool SpaState::update(const RawFrame& raw, uint32_t now_ms) {
  frames++;
  have_frame = true;
  last_frame_ms = now_ms;
  bool changed = false;

  if (!plausible(raw)) {
    implausible++;
    valid_streak = 0;
    have_prev_ = false;
    return false;
  }
  valid_streak++;
  prev_ = raw;
  have_prev_ = true;

  // Key history over all 16 bits: press = new entry, release = duration
  uint16_t kr = raw.keys_panel;
  if (kr != keys_raw_now) {
    uint16_t down = kr & (uint16_t)~keys_raw_now, up = keys_raw_now & (uint16_t)~kr;
    for (int i = 0; i < key_log_n; i++)
      if (key_log[i].held && (up & (1u << key_log[i].key))) {
        key_log[i].held = false;
        key_log[i].dur_ms = now_ms - key_log[i].t_ms;
      }
    for (int b = 0; b < 16; b++)
      if (down & (1u << b)) {
        if (key_log_n < kKeyLog) key_log_n++;
        for (int i = key_log_n - 1; i > 0; i--) key_log[i] = key_log[i - 1];
        key_log[0] = KeyEvent{(int8_t)b, now_ms, 0, true, false};
      }
    keys_raw_now = kr;
    changed = true;
  }
  for (int i = 0; i < key_log_n; i++)
    if (key_log[i].held && (raw.keys_ctrl & (1u << key_log[i].key))) key_log[i].ctrl = true;

  // Panel keys
  uint16_t k = raw.keys_panel & kKeyMask;
  if (k != keys_now) {
    uint16_t pressed = k & (uint16_t)~keys_now;
    for (int i = kKeyFirst; i <= kKeyLast; i++)
      if (pressed & (1u << i)) { last_key = i; break; }
    keys_now = k;
    changed = true;
  }
  if (k) keys_last_ms = now_ms;

  // Symbols
  bool inv;
  normalize(raw.data, data, &inv);
  for (int i = 0; i < kSymbolCount; i++) push_sym(i, symbol_on(data, kSymbols[i]));
  long_pos_ = (long_pos_ + 1) % kLongWindow;
  if (long_fill_ < kLongWindow) long_fill_++;
  if (short_fill_ < kShortWindow) short_fill_++;
  if (short_fill_ >= kShortWindow) {
    for (int i = 0; i < kSymbolCount; i++) {
      SymState s = sym[i];
      int on = __builtin_popcount(short_bits_[i]);
      if (long_count_[i] >= 3) s = SymState::Blink;
      else if (on >= kShortWindow - 2) s = SymState::On;
      else if (on <= 2) s = SymState::Off;
      if (s != sym[i]) { sym[i] = s; changed = true; }
    }
  }

  // Display: accept only after 4 equal frames, take the variant with the most dots
  DisplayText dt;
  decode_display(data, dt);
  if (cand_n_ > 0 && same_digits(cand_[0], dt.text) && cand_rot_ == dt.rotated && cand_clock_ == dt.clock) {
    if (cand_n_ < kDotWindow) strcpy(cand_[cand_n_++], dt.text);
    else {
      memmove(cand_[1], cand_[2], sizeof(cand_[0]) * (kDotWindow - 2));  // cand_[0] stays the reference
      strcpy(cand_[kDotWindow - 1], dt.text);
    }
  } else {
    strcpy(cand_[0], dt.text);
    cand_n_ = 1;
    cand_rot_ = dt.rotated;
    cand_clock_ = dt.clock;
  }
  if (cand_n_ >= 4 && dt.ok) {
    int best = 0;
    for (int i = 1; i < cand_n_; i++)
      if (count_dots(cand_[i]) > count_dots(cand_[best])) best = i;
    if (!display_valid || strcmp(display.text, cand_[best]) != 0 || display.rotated != dt.rotated) {
      strcpy(display.text, cand_[best]);
      display.rotated = dt.rotated;
      display.clock = dt.clock;
      display.ok = true;
      display_valid = true;
      changed = true;
    }
  }

  // Values from the stable display
  if (display_valid) {
    float v; char unit;
    bool is_temp = !display.clock && parse_temperature(display.text, &v, &unit) && unit == 'C';
    bool set_mode = sym_active(symbol_by_name("set_temp"));
    if (is_temp && set_mode) {
      if (!set_temp_valid || set_temp != v) { set_temp = v; set_temp_valid = true; changed = true; }
      set_temp_seen_ms = now_ms;
      water_cand_ = -1000;
    } else if (is_temp && sym_active(symbol_by_name("celsius"))) {
      // small changes (<= 0.2 degrees, normal toggling 30.5/30.6) apply at once, large ones only after 5 s of stability
      if (water_temp_valid && v != water_temp && v - water_temp <= 0.21f && water_temp - v <= 0.21f) {
        water_temp = v; water_cand_ = v; water_cand_since_ = now_ms; changed = true;
      } else if (v != water_cand_) { water_cand_ = v; water_cand_since_ = now_ms; }
      else if (now_ms - water_cand_since_ >= kWaterStableMs && (!water_temp_valid || water_temp != v)) {
        water_temp = v; water_temp_valid = true; changed = true;
      }
    } else {
      water_cand_ = -1000;
    }
    // clock mode shows 12 h ("5:05") with the AM or PM symbol (both measured); report 24 h ("17:05").
    // Neither symbol on yet (first frames, AM blinks when the menu opens): wait for the next frame.
    if (display.clock && !display.rotated) {
      static const int s_am = symbol_by_name("am"), s_pm = symbol_by_name("pm");
      bool pm = sym_active(s_pm), am = sym_active(s_am);
      int h = -1, m = -1;
      if ((am != pm) && sscanf(display.text, "%d:%d", &h, &m) == 2 && h >= 1 && h <= 12 && m >= 0 && m <= 59) {
        char c24[8];
        snprintf(c24, sizeof c24, "%02d:%02d", h % 12 + (pm ? 12 : 0), m);
        clock_seen_ms = now_ms;
        if (strcmp(clock, c24) != 0) { strcpy(clock, c24); clock_valid = true; changed = true; }
      }
    }
  }
  return changed;
}

}  // namespace sd
