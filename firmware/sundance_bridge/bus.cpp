// PIO programs are built at runtime with pio_encode_* (no pioasm needed).
//
// Capture (SM clock = system clock):
//   wrap_target:
//     set y, 2                ; 3 x 32 = 96 clocks
//     wait 0 gpio STB
//     wait 1 gpio STB         ; frame starts with the rising STB edge (measured)
//   outer:
//     set x, 31
//   bit:
//     wait 0 gpio CLK
//     wait 1 gpio CLK         ; data changes 0.1-0.4 us AFTER the rising edge (measured) -> stable here
//     in pins, 3              ; GP2 DATA, GP3 KEYS_PANEL, GP4 KEYS_CTRL
//     in null, 1              ; 4 bits per sample -> 8 samples per word, 12 words per frame (autopush 32)
//     jmp x-- bit
//     jmp y-- outer
//   wrap
//
// Injection (SM clock 50 MHz, 20 ns per cycle), one word = key position - 1:
//     pull block
//     mov x, osr
//     wait 0 gpio STB
//     wait 1 gpio STB
//   skip:
//     wait 0 gpio CLK
//     wait 1 gpio CLK
//     jmp x-- skip            ; after rising edge n-1
//     nop [9]                 ; +200 ns (panel: about 210 ns, measured)
//     set pins, 1
//     wait 0 gpio CLK
//     wait 1 gpio CLK         ; rising edge n: the controller samples here (plausible)
//     nop [11]                ; +240 ns (panel releases at +250..290 ns, measured)
//     set pins, 0
//
// Timing basis: docs/protokoll.md 4.4.

#include "bus.h"
#include <Arduino.h>
#include <string.h>
#include <initializer_list>
#include "hardware/pio.h"
#include "hardware/clocks.h"
#include "hardware/sync.h"
#include "pico/util/queue.h"
#include "defaults.h"

namespace bus {

Stats stats = {};

static bool g_inject = false;  // set once in begin(), before core 1 starts; fixed until reboot

bool inject_enabled() { return g_inject; }

const char* jp1_name(uint8_t j) {
  return j == JP1_READ_WRITE ? "read_write" : j == JP1_READ_ONLY ? "read_only" : "unknown";
}

const char* result_name(Result r) {
  switch (r) {
    case Result::Ok: return "ok";
    case Result::Locked: return "inject_off";
    case Result::Fault: return "fault";
    case Result::BadRequest: return "bad_request";
    case Result::NotReady: return "not_ready";
    case Result::PanelKey: return "panel_key";
    case Result::NotSeen: return "not_seen";
    case Result::ExtraBits: return "extra_bits";
    case Result::EchoChanged: return "echo_changed";
    case Result::Busy: return "busy";
  }
  return "?";
}

struct Request {
  uint32_t id;
  uint8_t pos;
  uint8_t frames;
};

static queue_t q_frames, q_req, q_done;
static Diag g_diag;
static volatile uint32_t g_diag_req = 0, g_diag_done = 0, g_wave_target = 250, g_wave_delay = 0;
static uint32_t partial_words[sd::kWordsPerFrame];
static volatile bool g_ready = false;

// ---------------------------------------------------------------- Core 0
void begin() {
  g_inject = true;  // always on since 0.3.9; whether presses reach the controller is decided by jumper JP1
  // 1024 frames = 8 s: core 0 blocks while the web server sends a page (measured up to 6.8 s over weak WiFi,
  // large packets lost; 32 frames = 0.26 s were not enough, queue_drops rose)
  queue_init(&q_frames, sizeof(sd::RawFrame), 1024);
  queue_init(&q_req, sizeof(Request), 4);
  queue_init(&q_done, sizeof(Done), 8);
  __dmb();
  g_ready = true;
}

static volatile bool g_gp7_test = false;
static volatile uint8_t g_inj_wave = 0;  // diag: inject this key position (Display/Invert only) and record it
void diag_inject_next(uint8_t pos) { g_inj_wave = (pos == 9 || pos == 13) ? pos : 0; }
bool diag_run(uint32_t timeout_ms, uint32_t wave_target_us, uint32_t wave_delay_us, bool gp7_test) {
  g_gp7_test = gp7_test;
  g_wave_delay = wave_delay_us > 20000 ? 20000 : wave_delay_us;
  g_wave_target = wave_target_us < 20 ? 20 : wave_target_us > 20000 ? 20000 : wave_target_us;
  uint32_t want = g_diag_req + 1;
  __dmb();
  g_diag_req = want;
  uint32_t t0 = millis();
  while (g_diag_done != want) {
    if (millis() - t0 > timeout_ms) return false;
    delay(1);
  }
  __dmb();
  return true;
}
const Diag& diag() { return g_diag; }

bool pop_frame(sd::RawFrame& f) { return queue_try_remove(&q_frames, &f); }
bool pop_done(Done& d) { return queue_try_remove(&q_done, &d); }

bool request_press(uint8_t pos, uint8_t frames, uint32_t id) {
  Request r = {id, pos, frames};
  return queue_try_add(&q_req, &r);
}

// ---------------------------------------------------------------- PIO
static PIO cap_pio, inj_pio;
static uint cap_sm, inj_sm, cap_off, inj_off;
static uint16_t cap_prog[10], inj_prog[16];
static bool inj_ready = false;

static void setup_capture() {
  uint16_t* p = cap_prog;
  p[0] = pio_encode_set(pio_y, 2);
  p[1] = pio_encode_wait_gpio(false, PIN_STB);
  p[2] = pio_encode_wait_gpio(true, PIN_STB);
  p[3] = pio_encode_set(pio_x, 31);
  p[4] = pio_encode_wait_gpio(false, PIN_CLK);
  p[5] = pio_encode_wait_gpio(true, PIN_CLK);
  p[6] = pio_encode_in(pio_pins, 3);
  p[7] = pio_encode_in(pio_null, 1);
  p[8] = pio_encode_jmp_x_dec(4);
  p[9] = pio_encode_jmp_y_dec(3);
  pio_program_t prog = {};
  prog.instructions = cap_prog;
  prog.length = 10;
  prog.origin = -1;
  if (!pio_claim_free_sm_and_add_program(&prog, &cap_pio, &cap_sm, &cap_off)) panic("PIO capture");

  for (unsigned pin : {PIN_DATA, PIN_KEYS_P, PIN_KEYS_C, PIN_CLK, PIN_STB}) {
    gpio_init(pin);
    gpio_set_dir(pin, GPIO_IN);
    gpio_disable_pulls(pin);  // driven actively by the 4050
  }
  pio_sm_config c = pio_get_default_sm_config();
  sm_config_set_wrap(&c, cap_off, cap_off + 9);
  sm_config_set_in_pins(&c, PIN_DATA);
  sm_config_set_in_shift(&c, true, true, 32);  // shift right, autopush at 32 bits
  sm_config_set_fifo_join(&c, PIO_FIFO_JOIN_RX);
  sm_config_set_clkdiv(&c, 1.0f);
  pio_sm_init(cap_pio, cap_sm, cap_off, &c);
  pio_sm_set_enabled(cap_pio, cap_sm, true);
}

static void restart_capture() {
  pio_sm_set_enabled(cap_pio, cap_sm, false);
  pio_sm_clear_fifos(cap_pio, cap_sm);
  pio_sm_restart(cap_pio, cap_sm);
  pio_sm_exec(cap_pio, cap_sm, pio_encode_jmp(cap_off));
  cap_pio->fdebug = 1u << (PIO_FDEBUG_RXSTALL_LSB + cap_sm);
  pio_sm_set_enabled(cap_pio, cap_sm, true);
}

static void inject_pin_low_gpio() {
  gpio_init(PIN_INJECT);
  gpio_set_dir(PIN_INJECT, GPIO_OUT);
  gpio_put(PIN_INJECT, 0);
}

static void setup_inject() {
  uint16_t* p = inj_prog;
  // Word = key position - 1, put during the pause before the next STB.
  // A real STB is 84 us high; short glitches (40 ns, seen at the start of some display bursts) are skipped:
  // STB must still be high about 0.6 us after its rising edge (jmp pin = STB).
  p[0] = pio_encode_pull(false, true);
  p[1] = pio_encode_mov(pio_x, pio_osr);
  p[2] = pio_encode_wait_gpio(true, PIN_STB);
  p[3] = pio_encode_nop() | pio_encode_delay(31);
  p[4] = pio_encode_jmp_pin(6);
  p[5] = pio_encode_jmp(2);
  p[6] = pio_encode_wait_gpio(false, PIN_STB);
  p[7] = pio_encode_wait_gpio(false, PIN_CLK);
  p[8] = pio_encode_wait_gpio(true, PIN_CLK);
  p[9] = pio_encode_jmp_x_dec(7);
  p[10] = pio_encode_nop() | pio_encode_delay(9);
  p[11] = pio_encode_set(pio_pins, 1);
  p[12] = pio_encode_wait_gpio(false, PIN_CLK);
  p[13] = pio_encode_wait_gpio(true, PIN_CLK);
  p[14] = pio_encode_nop() | pio_encode_delay(11);
  p[15] = pio_encode_set(pio_pins, 0);
  pio_program_t prog = {};
  prog.instructions = inj_prog;
  prog.length = 16;
  prog.origin = -1;
  if (!pio_claim_free_sm_and_add_program(&prog, &inj_pio, &inj_sm, &inj_off)) panic("PIO inject");

  pio_sm_config c = pio_get_default_sm_config();
  sm_config_set_wrap(&c, inj_off, inj_off + 15);
  sm_config_set_jmp_pin(&c, PIN_STB);
  sm_config_set_set_pins(&c, PIN_INJECT, 1);
  sm_config_set_clkdiv(&c, (float)clock_get_hz(clk_sys) / 50e6f);  // 20 ns per cycle
  pio_sm_set_pins_with_mask(inj_pio, inj_sm, 0, 1u << PIN_INJECT);
  pio_sm_set_pindirs_with_mask(inj_pio, inj_sm, 1u << PIN_INJECT, 1u << PIN_INJECT);
  pio_gpio_init(inj_pio, PIN_INJECT);
  pio_sm_init(inj_pio, inj_sm, inj_off, &c);
  pio_sm_set_enabled(inj_pio, inj_sm, true);
  inj_ready = true;
}

// Put the injection SM to idle: clear FIFO, pin low, wait for a new word.
static void reset_inject() {
  if (!inj_ready) return;
  pio_sm_set_enabled(inj_pio, inj_sm, false);
  pio_sm_clear_fifos(inj_pio, inj_sm);
  pio_sm_restart(inj_pio, inj_sm);
  pio_sm_exec(inj_pio, inj_sm, pio_encode_set(pio_pins, 0));
  pio_sm_exec(inj_pio, inj_sm, pio_encode_jmp(inj_off));
  pio_sm_set_enabled(inj_pio, inj_sm, true);
}

static void latch_fault(Result why) {
  stats.fault_reason = (uint8_t)why;
  stats.fault = true;
  reset_inject();
  if (inj_ready) {  // disable the SM completely, drive the pin low via GPIO again
    pio_sm_set_enabled(inj_pio, inj_sm, false);
    inject_pin_low_gpio();
    inj_ready = false;
  }
}

// ---------------------------------------------------------------- Core 1
static uint32_t words[sd::kWordsPerFrame];
static int nwords = 0;
static uint32_t t_first = 0, t_last_word = 0, t_last_frame = 0;
static sd::RawFrame prev;
static bool have_prev = false;

static bool active = false, scheduled = false;
static uint32_t t_put = 0;
static Request cur;
static uint8_t frames_left = 0, frames_ok = 0;

static void finish(Result r) {
  Done d = {cur.id, r, cur.pos, frames_ok};
  queue_try_add(&q_done, &d);
  active = false;
  scheduled = false;
}

static void reject(const Request& r, Result why) {
  Done d = {r.id, why, r.pos, 0};
  queue_try_add(&q_done, &d);
}

static void schedule_next(uint16_t keys_panel) {
  if (!active) return;
  if (stats.fault) { finish(Result::Fault); return; }
  if (keys_panel & sd::kKeyMask) { finish(Result::PanelKey); return; }
  if (stats.streak < kReadyStreak) { finish(Result::NotReady); return; }
  if (frames_left == 0) { stats.jp1 = JP1_READ_WRITE; finish(Result::Ok); return; }
  if (!pio_sm_is_tx_fifo_empty(inj_pio, inj_sm)) {  // old word not consumed -> unclear state
    latch_fault(Result::NotReady);
    finish(Result::Fault);
    return;
  }
  pio_sm_put(inj_pio, inj_sm, (uint32_t)(cur.pos - 1));
  t_put = time_us_32();
  stats.put_stb = gpio_get(PIN_STB);
  stats.put_after_word_us = t_put - t_last_word;
  stats.put_pc = (uint8_t)(pio_sm_get_pc(inj_pio, inj_sm) - inj_off);
  scheduled = true;
  frames_left--;
}

static bool inj_this_frame = false;

// Path probe for jumper JP1 (see bus.h). Runs at the start of the bus pause, only while no press is active.
// Two equal results in a row change the state; a busy line (panel key, CLK moving) skips the probe.
static uint32_t t_probe_ms = 0;
static uint8_t probe_prev = JP1_UNKNOWN;
static void probe_jp1() {
  if (!inj_ready || stats.fault || active || stats.streak < kReadyStreak) return;
  uint32_t now_ms = time_us_32() / 1000;
  if (stats.jp1 != JP1_UNKNOWN && now_ms - t_probe_ms < kJp1ProbeMs) return;
  if (stats.jp1 == JP1_UNKNOWN && now_ms - t_probe_ms < 500) return;
  t_probe_ms = now_ms;
  busy_wait_us(300);                              // well behind the last key clock
  bool clk0 = gpio_get(PIN_CLK);
  if (gpio_get(PIN_KEYS_P) || gpio_get(PIN_KEYS_C)) return;   // panel is sending: try later
  pio_sm_set_enabled(inj_pio, inj_sm, false);
  inject_pin_low_gpio();
  gpio_put(PIN_INJECT, 1);
  busy_wait_us(15);
  bool c = gpio_get(PIN_KEYS_C), p = gpio_get(PIN_KEYS_P), moved = gpio_get(PIN_CLK) != clk0;
  gpio_put(PIN_INJECT, 0);
  busy_wait_us(5);
  pio_gpio_init(inj_pio, PIN_INJECT);             // back to the injection SM, pin low
  reset_inject();
  stats.jp1_probes = stats.jp1_probes + 1;
  if (moved || p) return;                         // not trustworthy
  uint8_t r = c ? JP1_READ_WRITE : JP1_READ_ONLY;
  if (r == probe_prev) stats.jp1 = r;
  probe_prev = r;
}

  // the key part of the current frame carried an injected bit

// Called as soon as the 16 key clocks of a frame are in (words 0 and 1), i.e. at the start of the
// ~7.4 ms pause. Readback of the key bits and the word for the next frame happen here, so the injection
// SM has the word long before the next STB (at the end of the frame the next STB follows the last display
// clock within 0.2-6 us, too short for core 1; measured 2026-12-19).
static void handle_keys() {
  uint16_t kp = 0, kc = 0;
  for (int i = 0; i < sd::kKeyBits; i++) {
    uint32_t nib = (words[i >> 3] >> ((i & 7) * 4)) & 0xF;
    if (nib & 2) kp |= (uint16_t)(1u << i);
    if (nib & 4) kc |= (uint16_t)(1u << i);
  }
  inj_this_frame = false;
  if (scheduled) {
    scheduled = false;
    inj_this_frame = true;
    stats.chk_us_since_put = time_us_32() - t_put;
    stats.chk_inj_pc = (uint8_t)(pio_sm_get_pc(inj_pio, inj_sm) - inj_off);
    stats.chk_tx_empty = pio_sm_is_tx_fifo_empty(inj_pio, inj_sm);
    stats.chk_ctrl = kc;
    stats.chk_panel = kp;
    uint16_t bit = (uint16_t)(1u << cur.pos);
    Result r = !(kc & bit) ? Result::NotSeen : kc != (uint16_t)(kp | bit) ? Result::ExtraBits : Result::Ok;
    if (r == Result::Ok) frames_ok++;
    else {
      if (r == Result::NotSeen && frames_ok == 0) {
        // nothing arrived at the controller: jumper JP1 on C-P (read only). Harmless, no lock.
        reset_inject();
        stats.jp1 = JP1_READ_ONLY;
      } else {
        latch_fault(r);
      }
      finish(r);
    }
  }

  if (!active) {
    Request r;
    if (queue_try_remove(&q_req, &r)) {
      if (!inject_enabled()) reject(r, Result::Locked);
      else if (stats.fault) reject(r, Result::Fault);
      else if (stats.ctrl_mismatch && time_us_32() - stats.mismatch_us < 1000000) reject(r, Result::NotReady);
      else if (r.pos < sd::kKeyFirst || r.pos > sd::kKeyLast || r.frames == 0 || r.frames > kMaxPressFrames)
        reject(r, Result::BadRequest);
      else {
        cur = r;
        active = true;
        frames_left = r.frames;
        frames_ok = 0;
      }
    }
  }
  schedule_next(kp);
  if (!active && !scheduled && !kp) probe_jp1();
}

static void handle_frame() {
  sd::RawFrame f;
  sd::unpack_words(words, t_first, f);
  stats.frames = stats.frames + 1;
  t_last_frame = time_us_32();

  bool ok = sd::plausible(f);
  stats.streak = ok ? stats.streak + 1 : 0;
  prev = f;
  have_prev = sd::plausible(f);

  if (inj_this_frame) {
    // injected frame: the display part behind the gate must equal the panel's
    if (memcmp(f.echo_ctrl, f.echo_panel, sizeof f.echo_ctrl) != 0) {
      latch_fault(Result::EchoChanged);
      if (active) finish(Result::EchoChanged);
    }
    inj_this_frame = false;
  } else if (!sd::ctrl_matches_panel(f)) {
    stats.ctrl_mismatch = stats.ctrl_mismatch + 1;
    // no lock (JP1 pulled or being changed); new presses wait until the readback is clean again
    stats.mismatch_us = time_us_32();
  }

  if (!queue_try_add(&q_frames, &f)) stats.queue_drops = stats.queue_drops + 1;
}

void core1_setup() {
  while (!g_ready) tight_loop_contents();
  inject_pin_low_gpio();
  setup_capture();
  if (inject_enabled()) setup_inject();
}

// ---------------------------------------------------------------- diagnostics (core 1)
static void run_diag() {
  Diag& d = g_diag;
  constexpr uint32_t kMask = 0x3fu << PIN_DATA;  // GP2..GP7
  d.pio_pc = (uint8_t)(pio_sm_get_pc(cap_pio, cap_sm) - cap_off);
  d.partial_n = stats.last_partial;
  memcpy(d.partial, partial_words, sizeof d.partial);

  // 1) count level changes for 10 ms
  uint32_t e[kDiagPins] = {};
  uint32_t n = 0, p = sio_hw->gpio_in & kMask;
  uint32_t t0 = time_us_32(), t1;
  do {
    for (int k = 0; k < 64; k++) {  // inner loop without timer reads (~ several MHz sample rate)
      uint32_t v = sio_hw->gpio_in & kMask;
      uint32_t x = (v ^ p) >> PIN_DATA;
      p = v;
      if (x) {
        if (x & 1) e[0]++;
        if (x & 2) e[1]++;
        if (x & 4) e[2]++;
        if (x & 8) e[3]++;
        if (x & 16) e[4]++;
        if (x & 32) e[5]++;
      }
    }
    n += 64;
    t1 = time_us_32();
  } while (t1 - t0 < 10000);
  d.window_us = t1 - t0;
  d.samples = n;
  for (int k = 0; k < kDiagPins; k++) {
    d.pin[k].gpio = PIN_DATA + k;
    d.pin[k].edges = e[k];
    d.pin[k].level = (p >> (PIN_DATA + k)) & 1;
  }

  // 2) waveform: stride so that it covers about g_wave_target us; trigger on rising STB (max. 30 ms)
  uint32_t per_us = n / (d.window_us ? d.window_us : 1);  // samples per us in loop 1 (rough)
  uint32_t stride = per_us * g_wave_target / kWaveSamples;
  if (stride < 1) stride = 1;
  uint32_t ts = time_us_32();
  d.triggered = false;
  if (g_inj_wave && inj_ready && !stats.fault) {  // wait for STB low, then hand the word to the injection SM
    while (time_us_32() - ts < 30000) if (!gpio_get(PIN_STB)) break;
    pio_sm_put(inj_pio, inj_sm, (uint32_t)(g_inj_wave - 1));
  }
  g_inj_wave = 0;
  while (time_us_32() - ts < 30000) {  // STB low ...
    if (!gpio_get(PIN_STB)) break;
  }
  while (time_us_32() - ts < 30000) {  // ... then high
    if (gpio_get(PIN_STB)) { d.triggered = true; break; }
  }
  d.wave_delay_us = g_wave_delay;
  if (g_wave_delay) busy_wait_us(g_wave_delay);
  uint32_t w0 = time_us_32();
  for (int i = 0; i < kWaveSamples; i++) {
    uint32_t v = 0;
    for (uint32_t k = 0; k < stride; k++) v = sio_hw->gpio_in;
    d.wave[i] = (uint8_t)((v >> PIN_DATA) & 0x3f);
  }
  d.wave_us = time_us_32() - w0;
  d.wave_n = kWaveSamples;

  // 3) is the input driven? With internal pull-up/-down a floating pin follows the pull, a driven pin does not.
  for (int k = 0; k < kDiagPins; k++) {
    unsigned pin = PIN_DATA + k;
    if (pin == PIN_INJECT) { d.pin[k].pull_up = d.pin[k].pull_down = -1; continue; }
    gpio_pull_up(pin);
    busy_wait_us(50);
    d.pin[k].pull_up = gpio_get(pin);
    gpio_pull_down(pin);
    busy_wait_us(50);
    d.pin[k].pull_down = gpio_get(pin);
    gpio_disable_pulls(pin);
  }
  busy_wait_us(50);


  // 4) optional: static test of the injection path GP7 -> R8 -> U2 -> JP1 (G-C) -> R5 -> 4050 -> GP4.
  // Done in the long bus pause (no CLK edges), where the controller does not sample KEYS.
  d.gp7_tested = false;
  if (g_gp7_test && inj_ready && !stats.fault) {
    uint32_t ts = time_us_32();
    bool trig = false;
    while (time_us_32() - ts < 30000) if (!gpio_get(PIN_STB)) break;
    while (time_us_32() - ts < 30000) if (gpio_get(PIN_STB)) { trig = true; break; }
    if (trig) {
      busy_wait_us(2000);
      pio_sm_set_enabled(inj_pio, inj_sm, false);
      inject_pin_low_gpio();
      bool clk0 = gpio_get(PIN_CLK), clk_moved = false;
      d.gp4_before = gpio_get(PIN_KEYS_C);
      gpio_put(PIN_INJECT, 1);
      uint32_t t0 = time_us_32();
      while (time_us_32() - t0 < 20) if (gpio_get(PIN_CLK) != clk0) clk_moved = true;
      d.gp4_during = gpio_get(PIN_KEYS_C);
      d.gp3_during = gpio_get(PIN_KEYS_P);
      while (time_us_32() - t0 < 30) if (gpio_get(PIN_CLK) != clk0) clk_moved = true;
      gpio_put(PIN_INJECT, 0);
      busy_wait_us(10);
      d.gp4_after = gpio_get(PIN_KEYS_C);
      d.gp7_in_pause = !clk_moved;
      d.gp7_tested = true;
      pio_gpio_init(inj_pio, PIN_INJECT);  // back to the injection SM, pin low
      reset_inject();
    }
  }
  g_gp7_test = false;

  // capture lost its place: start over without counting this as an error
  nwords = 0;
  have_prev = false;
  stats.streak = 0;
  restart_capture();
  d.seq = d.seq + 1;
}

void core1_loop() {
  stats.heartbeat = stats.heartbeat + 1;
  if (g_diag_req != g_diag_done) {
    uint32_t r = g_diag_req;
    if (!active) run_diag();  // never during an injected press
    __dmb();
    g_diag_done = r;
  }
  while (!pio_sm_is_rx_fifo_empty(cap_pio, cap_sm)) {
    uint32_t w = pio_sm_get(cap_pio, cap_sm);
    uint32_t now = time_us_32();
    if (nwords == 0) t_first = now;
    t_last_word = now;
    words[nwords++] = w;
    stats.words = stats.words + 1;
    if (nwords == 2) handle_keys();
    if (nwords == sd::kWordsPerFrame) {
      handle_frame();
      nwords = 0;
    }
  }
  uint32_t now = time_us_32();
  // Frame (measured, docs/protokoll.md 2.2): STB, 16 key clocks (= 2 words), pause of about 7.66 ms,
  // 80 display clocks (10 words, about 21 us between bytes). So a long gap is only normal after word 2;
  // anywhere else a gap > 2 ms means clocks were lost -> resync.
  uint32_t max_gap = nwords == 2 ? 9000 : 2000;
  if (nwords > 0 && now - t_last_word > max_gap) {
    stats.last_partial = (uint8_t)nwords;
    memcpy(partial_words, words, sizeof partial_words);
    nwords = 0;
    stats.resyncs = stats.resyncs + 1;
    stats.streak = 0;
    have_prev = false;
    restart_capture();
  }
  if (cap_pio->fdebug & (1u << (PIO_FDEBUG_RXSTALL_LSB + cap_sm))) {
    stats.rx_stalls = stats.rx_stalls + 1;
    nwords = 0;
    stats.streak = 0;
    have_prev = false;
    restart_capture();
  }
  // bus lost during a press (> 50 ms without a frame): abort at once, pin low
  if (active && now - t_last_frame > 50000) {
    reset_inject();
    finish(Result::NotReady);
  }
  if (!active && !inject_enabled()) {  // injection off: still answer requests
    Request r;
    if (now - t_last_frame > 50000 && queue_try_remove(&q_req, &r)) reject(r, Result::Locked);
  }
}

}  // namespace bus
