// Bus interface on the Pico 2 W: PIO capture and injection (off unless switched on in the admin panel), runs on core 1.
#pragma once
#include "protocol.h"

namespace bus {

// Pins (docs/hardware_controller.md, section 3.2)
constexpr unsigned PIN_DATA = 2;     // 3Y  -> DATA
constexpr unsigned PIN_KEYS_P = 3;   // 4Y  -> KEYS from the panel
constexpr unsigned PIN_KEYS_C = 4;   // 5Y  -> KEYS behind the gate (readback check)
constexpr unsigned PIN_CLK = 5;      // 1Y
constexpr unsigned PIN_STB = 6;      // 2Y
constexpr unsigned PIN_INJECT = 7;   // -> 1 kOhm (R8) -> 74HCT32 input B

// Jumper JP1: G-C = read/write (presses reach the controller), C-P = read-only.
// Core 1 finds out by itself: every kJp1ProbeMs it drives GP7 high for 15 us in the long bus pause after the key
// clocks (no CLK edges there, the controller does not sample KEYS) and reads KEYS ctrl (GP4) back.
// High = the gate output reaches the controller side (G-C), low = KEYS ctrl is wired to the panel (C-P).
enum Jp1 : uint8_t { JP1_UNKNOWN = 0, JP1_READ_WRITE = 1, JP1_READ_ONLY = 2 };
constexpr uint32_t kJp1ProbeMs = 5000;
const char* jp1_name(uint8_t j);          // "unknown", "read_write", "read_only"

constexpr uint8_t kMaxPressFrames = 40;     // hard upper limit per press (about 320 ms)
constexpr uint32_t kReadyStreak = 125;      // about 1 s of error-free frames before any injection

enum class Result : uint8_t {
  Ok,            // all frames injected and confirmed by the readback check
  Locked,        // (unused since 0.3.9: injection is always on, jumper JP1 decides)
  Fault,         // fault lock active (until reboot)
  BadRequest,    // position not 5..14, or frames 0/too many
  NotReady,      // bus not stable / bus lost
  PanelKey,      // a key is being pressed on the panel -> aborted
  NotSeen,       // bit did not arrive behind the gate: jumper JP1 on C-P (read only), no fault lock
  ExtraBits,     // key bits behind the gate differ from what was expected
  EchoChanged,   // echo part changed
  Busy,          // request queue full
};
const char* result_name(Result r);

struct Done {
  uint32_t id;
  Result result;
  uint8_t pos;
  uint8_t frames_ok;
};

struct Stats {
  volatile uint32_t frames;         // complete frames
  volatile uint32_t resyncs;        // incomplete frames discarded
  volatile uint32_t rx_stalls;      // PIO FIFO full (core 1 too slow)
  volatile uint32_t queue_drops;    // core 0 does not fetch frames fast enough
  volatile uint32_t ctrl_mismatch;  // readback differs without injection
  volatile uint32_t streak;         // consecutive plausible frames
  volatile uint32_t heartbeat;      // counts up in every core 1 loop
  volatile uint32_t words;          // PIO words received in total (8 clocks each)
  volatile uint8_t last_partial;    // words of the last incomplete frame (0..11)
  volatile uint32_t mismatch_us;     // time of the last readback mismatch without injection (time_us_32)
  volatile uint16_t chk_ctrl, chk_panel;  // key bits of the last readback frame (diagnosis)
  volatile uint32_t chk_us_since_put;     // time between putting the word and the readback
  volatile uint8_t chk_inj_pc, chk_tx_empty;  // injection SM state at the readback
  volatile uint8_t put_stb, put_pc;           // STB level and SM pc when the word was put
  volatile uint32_t put_after_word_us;        // time from the last capture word to the put
  volatile uint8_t jp1;             // Jp1: position of jumper JP1, from the path probe and from presses
  volatile uint32_t jp1_probes;     // path probes done (debug)
  volatile bool fault;              // fault lock for injection
  volatile uint8_t fault_reason;    // Result that triggered the lock
};
extern Stats stats;

// ---------------------------------------------------------------- diagnostics (debug page)
// Run on core 1 on request; capture is paused for about 50 ms and restarted afterwards (not counted as errors).
constexpr int kDiagPins = 6;          // GP2..GP7: DATA, KEYS_P, KEYS_C, CLK, STB, INJECT
constexpr int kWaveSamples = 4096;
struct PinDiag {
  uint8_t gpio;
  uint8_t level;                       // level at the end of the window
  uint32_t edges;                      // level changes during the counting window
  int8_t pull_up, pull_down;           // level with internal pull-up / pull-down (-1 = not tested, output pin)
};
struct Diag {
  uint32_t seq;                        // counts up with every run
  uint32_t window_us, samples;         // counting window: length and number of samples
  PinDiag pin[kDiagPins];
  uint8_t pio_pc;                      // capture SM program counter (relative): 1/2 = waits for STB, 4/5 = waits for CLK
  uint8_t partial_n;                   // words of the last incomplete frame
  uint32_t partial[12];
  bool triggered;                      // waveform starts at a rising STB edge (+ delay)
  uint32_t wave_delay_us;              // delay after the trigger
  uint32_t wave_us;                    // duration of the waveform
  uint16_t wave_n;
  uint8_t wave[kWaveSamples];          // bit k = GPIO 2+k
  // static path test (only on request): GP7 high for 30 us in the bus pause 2 ms after STB, KEYS ctrl (GP4) read back
  bool gp7_tested;
  uint8_t gp4_before, gp4_during, gp4_after, gp3_during;
  bool gp7_in_pause;                   // no CLK edge during the test (otherwise result is not trustworthy)
};
// Core 0: start a run and wait for it (max. timeout_ms). The result stays valid until the next run.
bool diag_run(uint32_t timeout_ms, uint32_t wave_target_us, uint32_t wave_delay_us = 0, bool gp7_test = false);
const Diag& diag();
void diag_inject_next(uint8_t pos);   // next diag_run injects key pos (9 Display, 13 Invert) in the recorded frame

bool inject_enabled();                 // switched on for this run (setting + allowed)?

// Core 0
void begin();               // in setup(): create queues, set injection on/off, release core 1
bool pop_frame(sd::RawFrame& f);
bool request_press(uint8_t pos, uint8_t frames, uint32_t id);
bool pop_done(Done& d);

// Core 1
void core1_setup();
void core1_loop();

}  // namespace bus
