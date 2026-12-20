// Admin panel (HTTP, port 80), split into pages: status, network, MQTT, Home Assistant, control (injection on/off), system.
// Reachable on the setup access point (192.168.4.1) and on the normal network. Basic auth ADMIN_USER / admin password.
#pragma once
#include "spa_state.h"

namespace web {

typedef bool (*SaveAllowed)();  // false while a key press is being injected (flash writes stall core 1)

void begin(const sd::SpaState* spa, const float* fps, SaveAllowed save_allowed);
typedef void (*CommandFn)(const char* sub, const char* payload);  // same as the MQTT commands
void set_command(CommandFn fn);   // buttons on page Control, POST /api/key?name=<key>
void loop();                    // call from loop() on core 0

}  // namespace web
