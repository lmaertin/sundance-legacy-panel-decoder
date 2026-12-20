// WiFi or LAN (W5500), MQTT with Home Assistant discovery.
#pragma once
#include "spa_state.h"
#include "controller.h"

namespace net {

typedef void (*CommandHandler)(const char* sub, const char* payload);  // sub e.g. "key", "switch/pump1", "set_temp"

void begin(CommandHandler h);
void loop();
bool mqtt_connected();
const char* link_name();  // "wifi", "lan", "ap" (setup access point) or "none"
const char* ip_address();
bool setup_ap();          // setup access point active (captive portal, no login needed)

// WiFi scan (WiFi mode and setup AP only; in LAN mode WiFi stays off). scan_start() begins an
// asynchronous scan and returns false in LAN mode. scan_json() writes
// {"state":"running|done|off","nets":[{"ssid":"..","rssi":-60,"enc":true},...]}, strongest first.
bool scan_start();
int scan_json(char* out, size_t size);
bool has_ip();

// State as JSON (same content as sundance/state); returns the length.
int state_json(const sd::SpaState& s, float frames_per_s, char* out, size_t size);

// Before the MQTT identity changes (base topic, device id, discovery prefix): remove the retained
// discovery entries, state and status under the current settings, then disconnect.
void retire_mqtt();

void publish_state(const sd::SpaState& s, float frames_per_s);
// set temperature that is being driven to (queued or running job); reported as target_temp so Home Assistant
// shows the new target at once instead of the intermediate set values. pending=false: target_temp = set_temp.
void set_target(bool pending, float t);
void set_clock_trace(const char* t);   // last clock job trace (diagnosis), shown as clock_trace
void publish_result(const char* cmd, bool ok, const char* detail);

}  // namespace net
