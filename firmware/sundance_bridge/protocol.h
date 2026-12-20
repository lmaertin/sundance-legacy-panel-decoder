// Sundance 880 panel bus: frame format and decoding (no Pico dependencies, testable on the host).
// Current findings: docs/protokoll.md. Levels: measured / plausible / open.
#pragma once
#include <stdint.h>
#include <stddef.h>

namespace sd {

constexpr int kKeyBits = 16;     // clocks 0..15: key bits on KEYS (measured)
constexpr int kDataBits = 80;    // clocks 16..95: display bits on DATA (measured)
constexpr int kFrameBits = 96;
constexpr int kWordsPerFrame = 12;  // PIO: 96 samples x 4 bits (DATA, KEYS_PANEL, KEYS_CTRL, 0)

// One frame as it comes from the bus (raw data, polarity not yet corrected).
struct RawFrame {
  uint32_t t_us;            // time of the first data word
  uint16_t keys_panel;      // bit n = KEYS from the panel at rising edge n (n = 0..15)
  uint16_t keys_ctrl;       // the same behind the OR gate (readback check)
  uint8_t data[10];         // DATA, clocks 16..95, MSB first per byte
  uint8_t echo_panel[10];   // KEYS from the panel during clocks 16..95 (= DATA of the previous frame, measured)
  uint8_t echo_ctrl[10];    // KEYS behind the gate during clocks 16..95
  uint16_t data_keys;       // DATA during clocks 0..15 (meaning open, only used for the echo check)
};

// 12 PIO words -> RawFrame. Sample i is in word i/8, nibble i%8: bit0 DATA, bit1 KEYS_PANEL, bit2 KEYS_CTRL.
void unpack_words(const uint32_t w[kWordsPerFrame], uint32_t t_us, RawFrame& f);

// Individual samples (e.g. from recordings): data/kp/kc, 96 values 0/1 each.
void pack_samples(const uint8_t* data, const uint8_t* kp, const uint8_t* kc, uint32_t t_us, RawFrame& f);

// Byte 5 bits 5/6 are 1 in both polarities (measured); key positions 0-4 and 15 never used (measured).
bool plausible(const RawFrame& f);

// Echo check: KEYS from the panel during clocks 16..95 == DATA of the previous frame (measured, 979/979 frames).
bool echo_matches(const RawFrame& prev, const RawFrame& cur);

// Readback check (KEYS_CTRL behind the OR gate):
// without injection, KEYS_CTRL must equal KEYS_PANEL in all 96 clocks.
bool ctrl_matches_panel(const RawFrame& f);
// with injection at position pos: key bit pos additionally set, everything else equal (echo included).
enum class InjectCheck : uint8_t { Ok, NotSeen, ExtraBits, EchoChanged };
InjectCheck check_injected(const RawFrame& f, int pos);
const char* inject_check_name(InjectCheck c);

// Polarity: every other frame is bitwise inverted, except byte 5 bits 5/6 (measured).
void normalize(const uint8_t raw[10], uint8_t out[10], bool* inverted);

inline int bitval(const uint8_t d[10], int byte, int bit) { return (d[byte] >> bit) & 1; }

// 7-segment, byte 9 left .. byte 6 right, bit0-6 = a-g, bit7 = dot, active low (measured).
struct DisplayText {
  char text[16];   // e.g. "30.6C", "12:45", " 2.1A"
  bool rotated;    // invert key: digits rotated (measured)
  bool clock;      // clock mode (dot after digit 4, measured)
  bool ok;         // all glyphs known
};
void decode_display(const uint8_t d[10], DisplayText& out);

// Temperature from the display text ("30.6C" -> 30.6). false if not a temperature text or the dot is missing.
bool parse_temperature(const char* text, float* value, char* unit);

// Number of dots in the text (decimal point missing in about 20 % of frames, measured).
int count_dots(const char* text);
// Compare texts ignoring dots.
bool same_digits(const char* a, const char* b);

// ---------------------------------------------------------------- Keys (all measured)
enum Key : uint8_t {
  KEY_BLOWER = 5, KEY_JETS1 = 6, KEY_JETS2 = 7, KEY_SELECT = 8, KEY_DISPLAY = 9,
  KEY_CYCLE = 10, KEY_MODE = 11, KEY_COOLER = 12, KEY_INVERT = 13, KEY_WARMER = 14,
};
constexpr uint8_t kKeyFirst = 5, kKeyLast = 14;
constexpr uint16_t kKeyMask = 0x7FE0;            // positions 5..14
const char* key_name(int pos);                   // "blower" .. "warmer", otherwise nullptr
int key_by_name(const char* name);               // -1 if unknown

// ---------------------------------------------------------------- Symbols (byte.bit, value when ON; measured)
struct SymBit { uint8_t byte, bit, on; };
struct Symbol { const char* name; uint8_t n; SymBit bits[2]; };
extern const Symbol kSymbols[];
extern const int kSymbolCount;
int symbol_by_name(const char* name);
bool symbol_on(const uint8_t d[10], const Symbol& s);

}  // namespace sd
