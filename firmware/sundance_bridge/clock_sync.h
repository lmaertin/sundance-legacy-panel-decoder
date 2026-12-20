// Time from NTP (lwIP SNTP) in the local time zone (CLOCK_TZ), for setting the spa clock.
#pragma once
#include <stdint.h>

namespace clocksync {

void begin();                       // time zone
void loop(uint32_t now, bool net_up);  // starts SNTP once the network is up; again after a server change
void restart();                     // after the NTP server setting changed
bool valid();                       // NTP time received
// hour, minute, month, day, year, weekday (1 = Sunday .. 7 = Saturday) in local time; false while not valid
bool local(int t[6]);
const char* server_state();         // "ok", "waiting", "dns_failed", "off" (no network yet)

// status of the automatic spa clock sync (shown in the state and on the System page)
void set_status(const char* s);
const char* status();
uint32_t status_ms();

}  // namespace clocksync
