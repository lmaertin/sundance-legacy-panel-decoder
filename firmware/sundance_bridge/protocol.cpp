#include "protocol.h"
#include <string.h>
#include <stdlib.h>

namespace sd {

// ---------------------------------------------------------------- Frames
static void put_bit(uint8_t* arr, int idx, int v) {  // idx 0 = MSB of byte 0
  if (v) arr[idx >> 3] |= (uint8_t)(0x80 >> (idx & 7));
}

void pack_samples(const uint8_t* data, const uint8_t* kp, const uint8_t* kc, uint32_t t_us, RawFrame& f) {
  memset(&f, 0, sizeof f);
  f.t_us = t_us;
  for (int i = 0; i < kKeyBits; i++) {
    if (kp[i]) f.keys_panel |= (uint16_t)(1u << i);
    if (kc[i]) f.keys_ctrl |= (uint16_t)(1u << i);
    if (data[i]) f.data_keys |= (uint16_t)(1u << i);
  }
  for (int i = 0; i < kDataBits; i++) {
    put_bit(f.data, i, data[kKeyBits + i]);
    put_bit(f.echo_panel, i, kp[kKeyBits + i]);
    put_bit(f.echo_ctrl, i, kc[kKeyBits + i]);
  }
}

void unpack_words(const uint32_t w[kWordsPerFrame], uint32_t t_us, RawFrame& f) {
  uint8_t d[kFrameBits], p[kFrameBits], c[kFrameBits];
  for (int i = 0; i < kFrameBits; i++) {
    uint32_t nib = (w[i >> 3] >> ((i & 7) * 4)) & 0xF;
    d[i] = nib & 1;
    p[i] = (nib >> 1) & 1;
    c[i] = (nib >> 2) & 1;
  }
  pack_samples(d, p, c, t_us, f);
}

bool plausible(const RawFrame& f) {
  if ((f.data[5] & 0x60) != 0x60) return false;
  if (f.keys_panel & ~kKeyMask) return false;
  return true;
}

bool echo_matches(const RawFrame& prev, const RawFrame& cur) {
  return memcmp(prev.data, cur.echo_panel, sizeof cur.echo_panel) == 0;
}

bool ctrl_matches_panel(const RawFrame& f) {
  return f.keys_ctrl == f.keys_panel && memcmp(f.echo_ctrl, f.echo_panel, sizeof f.echo_ctrl) == 0;
}

InjectCheck check_injected(const RawFrame& f, int pos) {
  uint16_t bit = (uint16_t)(1u << pos);
  if (!(f.keys_ctrl & bit)) return InjectCheck::NotSeen;
  if (f.keys_ctrl != (uint16_t)(f.keys_panel | bit)) return InjectCheck::ExtraBits;
  if (memcmp(f.echo_ctrl, f.echo_panel, sizeof f.echo_ctrl) != 0) return InjectCheck::EchoChanged;
  return InjectCheck::Ok;
}

const char* inject_check_name(InjectCheck c) {
  switch (c) {
    case InjectCheck::Ok: return "ok";
    case InjectCheck::NotSeen: return "not_seen";
    case InjectCheck::ExtraBits: return "extra_bits";
    default: return "echo_changed";
  }
}

void normalize(const uint8_t raw[10], uint8_t out[10], bool* inverted) {
  int ones = 0;
  for (int i = 0; i < 5; i++) ones += __builtin_popcount(raw[i]);
  bool inv = ones < 20;
  for (int i = 0; i < 10; i++) out[i] = inv ? (uint8_t)~raw[i] : raw[i];
  if (inv) out[5] = (uint8_t)((out[5] & 0x9F) | (raw[5] & 0x60));
  if (inverted) *inverted = inv;
}

// ---------------------------------------------------------------- 7-Segment
struct Glyph { char c; const char* segs; };
static const Glyph kGlyphs[] = {
  {'0', "abcdef"}, {'1', "bc"}, {'2', "abdeg"}, {'3', "abcdg"}, {'4', "bcfg"},
  {'5', "acdfg"}, {'6', "acdefg"}, {'7', "abc"}, {'8', "abcdefg"}, {'9', "abcdfg"},
  {'A', "abcefg"}, {'b', "cdefg"}, {'C', "adef"}, {'c', "deg"}, {'d', "bcdeg"},
  {'E', "adefg"}, {'F', "aefg"}, {'H', "bcefg"}, {'h', "cefg"}, {'i', "c"},
  {'J', "bcde"}, {'L', "def"}, {'n', "ceg"}, {'o', "cdeg"}, {'P', "abefg"},
  {'r', "eg"}, {'t', "defg"}, {'U', "bcdef"}, {'u', "cde"}, {'Y', "bcdfg"},
  {'-', "g"}, {'_', "d"}, {' ', ""},
  {'7', "abcf"},  // variant used by this panel (measured)
};

static char g_table[128];
static bool g_table_ready = false;

static void build_table() {
  memset(g_table, 0, sizeof g_table);
  for (const Glyph& g : kGlyphs) {
    uint8_t v = 0x7F;
    for (const char* s = g.segs; *s; s++) v &= (uint8_t)~(1u << (*s - 'a'));
    g_table[v & 0x7F] = g.c;
  }
  g_table_ready = true;
}

static uint8_t rot7(uint8_t x) {  // rotate glyph by 180 degrees: a<->d, b<->e, c<->f
  static const uint8_t kRot[7] = {3, 4, 5, 0, 1, 2, 6};
  uint8_t out = x & 0x80;
  for (int i = 0; i < 7; i++)
    if ((x >> kRot[i]) & 1) out |= (uint8_t)(1u << i);
  return out;
}

static bool render(const uint8_t seq[4], char* out) {
  bool ok = true;
  int n = 0;
  for (int i = 0; i < 4; i++) {
    char c = g_table[seq[i] & 0x7F];
    if (!c) { c = '?'; ok = false; }
    out[n++] = c;
    if (!(seq[i] & 0x80)) out[n++] = '.';
  }
  out[n] = 0;
  return ok;
}

static bool clock_text(const uint8_t d[10], char* out) {
  if (d[6] & 0x80) return false;  // dot after digit 4 off -> not a clock
  char c[4] = {g_table[d[9] & 0x7F], g_table[d[8] & 0x7F], g_table[d[7] & 0x7F], g_table[d[6] & 0x7F]};
  if (c[0] != ' ' && c[0] != '1' && c[0] != '0') return false;
  for (int i = 1; i < 4; i++)
    if (c[i] < '0' || c[i] > '9') return false;
  out[0] = c[0]; out[1] = c[1]; out[2] = ':'; out[3] = c[2]; out[4] = c[3]; out[5] = 0;
  return true;
}

void decode_display(const uint8_t d[10], DisplayText& o) {
  if (!g_table_ready) build_table();
  const uint8_t normal[4] = {d[9], d[8], d[7], d[6]};
  const uint8_t turned[4] = {rot7(d[6]), rot7(d[7]), rot7(d[8]), rot7(d[9])};
  char n[16], r[16];
  bool nok = render(normal, n);
  bool rok = render(turned, r);
  o.rotated = false;
  o.clock = false;
  if (nok || !rok) {
    if (clock_text(d, o.text)) { o.clock = true; o.ok = true; return; }
    strcpy(o.text, n);
    o.ok = nok;
    return;
  }
  strcpy(o.text, r);
  o.rotated = true;
  o.ok = true;
}

int count_dots(const char* t) {
  int n = 0;
  for (; *t; t++) n += (*t == '.');
  return n;
}

bool same_digits(const char* a, const char* b) {
  for (;;) {
    while (*a == '.') a++;
    while (*b == '.') b++;
    if (*a != *b) return false;
    if (!*a) return true;
    a++; b++;
  }
}

bool parse_temperature(const char* text, float* value, char* unit) {
  char buf[16];
  int n = 0;
  for (const char* t = text; *t && n < 15; t++)
    if (*t != ' ') buf[n++] = *t;
  buf[n] = 0;
  if (n < 3) return false;
  char u = buf[n - 1];
  if (u != 'C' && u != 'F') return false;
  buf[n - 1] = 0;
  int dots = 0, digits = 0;
  for (char* t = buf; *t; t++) {
    if (*t == '.') dots++;
    else if (*t >= '0' && *t <= '9') digits++;
    else return false;
  }
  if (digits < 2 || dots > 1) return false;
  if (u == 'C' && dots != 1) return false;  // Celsius always has tenths (measured); dot missing -> discard frame
  if (buf[n - 2] == '.' || buf[0] == '.') return false;
  *value = (float)atof(buf);
  if (unit) *unit = u;
  return true;
}

// ---------------------------------------------------------------- Keys
static const char* const kKeyNames[16] = {
  nullptr, nullptr, nullptr, nullptr, nullptr,
  "blower", "jets1", "jets2", "select", "display", "cycle", "mode", "cooler", "invert", "warmer",
  nullptr,
};

const char* key_name(int pos) { return (pos >= 0 && pos < 16) ? kKeyNames[pos] : nullptr; }

int key_by_name(const char* name) {
  for (int i = 0; i < 16; i++)
    if (kKeyNames[i] && strcmp(kKeyNames[i], name) == 0) return i;
  return -1;
}

// ---------------------------------------------------------------- Symbols (sundance_profile.json, as of 2026-12-12)
const Symbol kSymbols[] = {
  {"heater",        1, {{5, 1, 0}}},
  {"set_temp",      1, {{3, 0, 0}}},
  {"pump1",         2, {{1, 0, 0}, {2, 4, 0}}},
  {"pump2",         2, {{1, 1, 0}, {2, 6, 0}}},
  {"blower",        2, {{2, 3, 0}, {3, 6, 0}}},
  {"am",            1, {{0, 7, 0}}},
  {"pm",            1, {{0, 6, 0}}},
  {"set_time",      1, {{1, 2, 0}}},
  {"lock",          1, {{5, 0, 0}}},
  {"cycle_set",     1, {{4, 7, 0}}},
  {"clock",         1, {{3, 3, 0}}},
  {"duration",      1, {{3, 4, 0}}},
  {"celsius",       1, {{3, 2, 0}}},
  {"mode_standard", 2, {{2, 2, 0}, {5, 2, 1}}},
  {"sanitizer",     1, {{2, 1, 0}}},
  {"filter",        2, {{1, 4, 0}, {3, 7, 0}}},
};
const int kSymbolCount = sizeof kSymbols / sizeof kSymbols[0];

int symbol_by_name(const char* name) {
  for (int i = 0; i < kSymbolCount; i++)
    if (strcmp(kSymbols[i].name, name) == 0) return i;
  return -1;
}

bool symbol_on(const uint8_t d[10], const Symbol& s) {
  for (int i = 0; i < s.n; i++)
    if (bitval(d, s.bits[i].byte, s.bits[i].bit) != s.bits[i].on) return false;
  return true;
}

}  // namespace sd
