#include "web.h"
#include <Arduino.h>
#include <WebServer.h>
#include "net.h"
#include "bus.h"
#include "clock_sync.h"
#include "settings.h"
#include "defaults.h"
#include "version.h"
#include "icons.h"
#include <LittleFS.h>
#include <Updater.h>
#include <StreamString.h>

// Pages: /           status (live, /api/state every 2 s)
//        /network    WiFi or LAN, WiFi scan, DHCP or fixed address, hostname
//        /mqtt       broker, login, base topic
//        /ha         Home Assistant discovery
//        /control    redirects to / (Monitor & Control)
//        /debug      bus diagnostics: pin levels, edge counts, driven/floating test, waveform, PIO state
//        /system     bus access (jumper JP1), admin password, firmware update (.bin upload), reboot, reset
//        /a/app.css  shared style of all pages (no login, cached per firmware version)
//        /i/icons.svg  panel key and LCD symbol icons, one SVG sprite (icons.h, gzipped, no login, cached)
// API:   GET /api/debug[?wave=us&delay=us] (runs a diagnostic, pauses capture ~50 ms), GET /api/state, GET /api/scan, GET /api/info, POST /api/update (multipart field "firmware", .bin)
// Every form posts to /save/<page>; network, MQTT, HA and control changes reboot the bridge.
// Setup access point: no login (joining the AP already needs the admin password), and every unknown
// address or foreign host name is redirected to /network, so phones open it by themselves (captive portal).

namespace web {

static WebServer server(80);
static bool started = false;
static const sd::SpaState* g_spa = nullptr;
static const float* g_fps = nullptr;
static SaveAllowed g_save_allowed = nullptr;
static CommandFn g_command = nullptr;
void set_command(CommandFn fn) { g_command = fn; }
static uint32_t reboot_at = 0;
static char json[2600];  // state (~1 KB) or scan list (up to 24 networks)

static bool auth() {
  if (net::setup_ap()) return true;  // the AP itself is protected with the admin password
  if (server.authenticate(ADMIN_USER, settings::cfg.admin_pass)) return true;
  server.requestAuthentication(BASIC_AUTH, "Sundance bridge");
  return false;
}

static String esc(const char* s) {  // HTML escaping for attribute values and text
  String o;
  for (; *s; s++) {
    switch (*s) {
      case '&': o += "&amp;"; break;
      case '<': o += "&lt;"; break;
      case '>': o += "&gt;"; break;
      case '"': o += "&quot;"; break;
      case '\'': o += "&#39;"; break;
      default: o += *s;
    }
  }
  return o;
}

static String ipstr(const uint8_t a[4]) {
  if (!a[0] && !a[1] && !a[2] && !a[3]) return String();
  return String(a[0]) + "." + a[1] + "." + a[2] + "." + a[3];
}

// "" -> 0.0.0.0 if allow_empty; false if not a valid dotted address
static bool parse_ip(const String& s, uint8_t out[4], bool allow_empty) {
  if (s.length() == 0) { memset(out, 0, 4); return allow_empty; }
  IPAddress a;
  if (!a.fromString(s)) return false;
  for (int i = 0; i < 4; i++) out[i] = a[i];
  return true;
}

static bool plain_text(const String& s) {  // used inside JSON: no quotes, backslashes or control chars
  for (size_t i = 0; i < s.length(); i++) {
    unsigned char ch = (unsigned char)s[i];
    if (ch == 34 || ch == 92 || ch < 32) return false;
  }
  return true;
}

// Setup AP: requests for other host names (captive portal checks of phones and laptops) go to /network.
static bool captive_redirect() {
  if (!net::setup_ap()) return false;
  String host = server.hostHeader();
  int colon = host.indexOf(':');
  if (colon >= 0) host = host.substring(0, colon);
  if (host == net::ip_address()) return false;
  server.sendHeader("Location", String("http://") + net::ip_address() + "/network", true);
  server.sendHeader("Cache-Control", "no-store");
  server.send(302, "text/plain", "");
  return true;
}

static bool default_admin_pass() { return strcmp(settings::cfg.admin_pass, DEFAULT_ADMIN_PASS) == 0; }

// ---------------------------------------------------------------- layout
static const char kCss[] =
    ":root{--bg:#f4f5f7;--card:#fff;--fg:#1c2230;--mut:#6b7280;--line:#e4e6eb;--acc:#0a66c2;--acc2:#e8f1fb;"
    "--ok:#1a7f37;--okbg:#e6f4ea;--bad:#c62828;--badbg:#fdecea;--warn:#9a5b00;--warnbg:#fff4e0;--lcd:#1f2a1f;--lcdfg:#9cff8a}"
    "@media(prefers-color-scheme:dark){:root{--bg:#12151b;--card:#1b2029;--fg:#e6e8ec;--mut:#9aa3b2;--line:#2b313c;"
    "--acc:#5aa6f0;--acc2:#1d2b3d;--okbg:#16301f;--badbg:#3a1d1d;--warnbg:#3a2d14;--ok:#5fd07a;--bad:#ff7b72;--warn:#f0b35a}}"
    "*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);"
    "font:15px/1.45 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif}"
    "header{background:var(--card);border-bottom:1px solid var(--line);position:sticky;top:0;z-index:2}"
    ".top{max-width:760px;margin:auto;padding:12px 16px 0;display:flex;align-items:center;gap:8px;flex-wrap:wrap}"
    ".brand{font-weight:650;font-size:17px;margin-right:auto}.brand small{color:var(--mut);font-weight:400}"
    ".pill{font-size:12px;padding:2px 9px;border-radius:99px;background:var(--line);color:var(--mut);white-space:nowrap}"
    ".pill.ok{background:var(--okbg);color:var(--ok)}.pill.bad{background:var(--badbg);color:var(--bad)}"
    ".pill.warn{background:var(--warnbg);color:var(--warn)}"
    "nav{max-width:760px;margin:auto;padding:0 10px;display:flex;gap:2px;overflow-x:auto}"
    "nav a{padding:10px 10px 9px;color:var(--mut);text-decoration:none;border-bottom:2px solid transparent;white-space:nowrap}"
    "nav a.on{color:var(--acc);border-color:var(--acc);font-weight:600}"
    "main{max-width:760px;margin:auto;padding:16px}"
    "footer{max-width:760px;margin:0 auto;padding:4px 16px 24px;text-align:center;font-size:12px;color:var(--mut)}"
    "footer a{color:var(--mut)}"
    ".card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin-bottom:14px}"
    "h2{font-size:15px;margin:0 0 12px;font-weight:650}p{margin:.4em 0}.mut{color:var(--mut);font-size:13px}"
    ".grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}"
    ".tile{border:1px solid var(--line);border-radius:10px;padding:10px 12px}"
    ".tile .k{font-size:12px;color:var(--mut)}.tile .v{font-size:24px;font-weight:600;margin-top:2px}"
    ".lcd{font-family:ui-monospace,Menlo,monospace;background:var(--lcd);color:var(--lcdfg);border-radius:6px;"
    "padding:2px 10px;display:inline-block;letter-spacing:2px;white-space:pre}"
    ".cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:0 14px}"
    "table{border-collapse:collapse;width:100%;font-size:14px}td{padding:5px 0;border-bottom:1px solid var(--line)}"
    "td:last-child{text-align:right;font-variant-numeric:tabular-nums}tr:last-child td{border:0}"
    "label{display:block;margin:12px 0 4px;font-size:13px;color:var(--mut)}"
    ".hint{display:block;font-size:12px;color:var(--mut);margin-top:3px;min-height:0}.hint.bad{color:#c62828;font-weight:600}"
    "input.bad{border-color:#c62828!important;outline-color:#c62828}"
    "input[type=text],input[type=password],input[type=number],input[type=date],input[type=time]{width:100%;padding:9px 11px;"
    "font-size:15px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--fg);font-family:inherit}"
    ":root{color-scheme:light dark}"
    // spa clock box: current clock on its own line, then date, time and Set in one row (wraps on narrow screens)
    ".clk{display:block;font-size:28px;margin:6px 0 2px}.crow{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:8px 0 4px}"
    ".crow input{width:auto;flex:1 1 96px;min-width:0;padding:9px 8px}.crow button{flex:none}#cd{flex:1.4 1 128px}#cst.wait .clk{animation:pl 1s infinite}"
    "input:focus{outline:2px solid var(--acc);border-color:transparent}"
    ".row2{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:0 12px}"
    ".sw{display:flex;align-items:center;gap:10px;margin:14px 0 4px;color:var(--fg);font-size:15px;cursor:pointer}"
    ".sw input{appearance:none;-webkit-appearance:none;width:40px;height:23px;border-radius:99px;background:var(--line);"
    "position:relative;flex:none;cursor:pointer;transition:.15s;margin:0}"
    ".sw input:before{content:'';position:absolute;width:19px;height:19px;border-radius:50%;background:#fff;top:2px;left:2px;"
    "transition:.15s;box-shadow:0 1px 2px #0004}.sw input:checked{background:var(--acc)}.sw input:checked:before{left:19px}"
    ".seg{display:inline-flex;border:1px solid var(--line);border-radius:9px;overflow:hidden}"
    ".seg input{display:none}.seg label{margin:0;padding:8px 16px;cursor:pointer;color:var(--fg);font-size:14px}"
    ".seg input:checked+label{background:var(--acc);color:#fff}"
    ".btns{display:flex;gap:10px;flex-wrap:wrap;margin-top:18px}.btns form{margin:0}"
    // panel keys (Control card): the key drawings from the spa, label below; lift on hover
    ".keys{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:14px 10px}"
    ".kgrp .k{font-size:12px;color:var(--mut);margin:0 0 4px 2px}.kgrp .row{display:flex;gap:6px;flex-wrap:wrap}"
    ".key{display:flex;flex-direction:column;align-items:center;gap:3px;padding:6px 6px 5px;border:1px solid transparent;"
    "border-radius:12px;background:none;transition:transform .12s,background .12s,box-shadow .12s,border-color .12s}"
    ".key svg{width:88px;height:40px;display:block}"
    ".key span{font-size:12px;color:var(--mut);line-height:1.2}"
    "@media(hover:hover){.key:hover:not(:disabled){background:var(--acc2);transform:translateY(-2px);box-shadow:0 4px 12px #0000001f}"
    ".key:hover:not(:disabled) span{color:var(--acc)}}"
    ".key:active:not(:disabled){transform:translateY(0) scale(.97);box-shadow:none}"
    ".key:focus-visible{outline:2px solid var(--acc);outline-offset:1px}"
    ".key.on{border-color:var(--ok);background:var(--okbg)}.key.on span{color:var(--ok);font-weight:600}"
    ".key.wait{cursor:progress;animation:pl 1s infinite}.key:disabled{opacity:1}@keyframes pl{50%{opacity:.4}}"
    ".key.okb{border-color:var(--ok);background:var(--okbg)}.key.bad{border-color:var(--bad);background:var(--badbg)}"
    // LCD symbols (Display card): icon (SVG with fill=currentColor, takes the text colour) and name; off = faint
    ".syms{display:flex;flex-wrap:wrap;gap:6px;margin-top:14px}"
    ".sy{display:inline-flex;align-items:center;gap:6px;font-size:12px;padding:4px 10px 4px 7px;border-radius:99px;"
    "border:1px solid var(--line);color:var(--mut);opacity:.45;transition:opacity .2s,background .2s}"
    ".sy svg{width:18px;height:18px;flex:none}"
    ".sy.on{opacity:1;background:var(--acc2);border-color:transparent;color:var(--acc)}"
    ".sy.blink{opacity:1;background:var(--warnbg);border-color:transparent;color:var(--warn);animation:pl 1.2s infinite}"
    // Control card: target temperature stepper and heat mode selector
    ".set{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px;margin-bottom:18px}"
    ".sbox{border:1px solid var(--line);border-radius:12px;padding:12px 14px}.sbox .k{font-size:12px;color:var(--mut)}"
    ".step{display:flex;align-items:center;gap:12px;margin:6px 0 4px}.step b{font-size:28px;min-width:96px;text-align:center}"
    ".rnd{width:44px;height:44px;border-radius:50%;font-size:22px;line-height:1;padding:0;transition:transform .12s,background .12s}"
    "@media(hover:hover){.rnd:hover:not(:disabled){background:var(--acc2);color:var(--acc);transform:scale(1.06)}"
    ".seg button:hover:not(.sel):not(:disabled){background:var(--acc2);color:var(--acc)}}"
    ".seg{display:inline-flex;border:1px solid var(--line);border-radius:10px;overflow:hidden;margin:8px 0 4px}"
    ".seg button{border:0;border-radius:0;background:none;padding:8px 16px;min-width:0}.seg button+button{border-left:1px solid var(--line)}"
    ".seg button.sel{background:var(--acc);color:#fff}.seg button.wait,.step.wait b{animation:pl 1s infinite}"
    ".sbox .mut{font-size:12px;min-height:1.3em}h3.sub{font-size:13px;color:var(--mut);margin:2px 0 10px;font-weight:600}"
    ".acc{display:grid;grid-template-columns:auto 1fr;gap:6px 14px;margin:10px 0 4px;font-size:14px}"
    ".acc b{white-space:nowrap}"

    "button{font:inherit;padding:9px 16px;border-radius:8px;border:1px solid var(--line);background:var(--card);"
    "color:var(--fg);cursor:pointer}button.pri{background:var(--acc);border-color:var(--acc);color:#fff}"
    "button.dng{color:var(--bad);border-color:var(--bad)}button:disabled{opacity:.45;cursor:not-allowed}"
    ".note{border-radius:10px;padding:10px 13px;margin-bottom:14px;font-size:14px}"
    ".note.warn{background:var(--warnbg);color:var(--warn)}.note.bad{background:var(--badbg);color:var(--bad)}"
    ".note.ok{background:var(--okbg);color:var(--ok)}ul{margin:.3em 0;padding-left:1.3em}li{margin:.2em 0}"
    "a{color:var(--acc)}code{font-size:13px}.hide{display:none}"
    ".nets{display:flex;flex-direction:column;gap:6px;margin-top:10px;max-height:320px;overflow-y:auto}"
    ".net{display:flex;align-items:center;gap:12px;text-align:left;padding:9px 12px}.net .ssid{flex:1;font-weight:600;"
    "overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.bars{display:inline-flex;align-items:flex-end;gap:2px;height:16px}"
    ".bars i{width:4px;background:var(--line);border-radius:1px}.bars i.on{background:var(--acc)}";

// shared script: header pills on every page; page code gets the same state via window.onstate
static const char kJs[] =
    "function $(i){return document.getElementById(i)}"
    "function pill(i,t,c){const e=$(i);if(e){e.textContent=t;e.className='pill '+c}}"
    "async function poll(){try{const s=await(await fetch('/api/state')).json();"
    "pill('p_bus',s.bus_ok?'Bus '+s.fps.toFixed(0)+'/s':s.bus_state=='bad_frames'?'Bus '+s.fps.toFixed(0)+'/s, bad frames':'No bus',s.bus_ok?'ok':'bad');"
    "pill('p_net',s.link.toUpperCase()+(s.ip?' '+s.ip:''),s.link=='ap'?'warn':'ok');"
    "pill('p_mqtt',s.mqtt?'MQTT':'MQTT off',s.mqtt?'ok':'');"
    "pill('p_inj',{read_write:'Read/write',read_only:'Read-only',fault:'Fault lock'}[s.inject]||'JP1 …',"
    "{read_write:'ok',read_only:'warn',fault:'bad'}[s.inject]||'');"
    "if(window.onstate)onstate(s)}catch(e){pill('p_bus','Offline','bad')}}"
    "poll();setInterval(poll,2000);"
    // length check for fields with limits: counts bytes like the firmware (umlauts count 2), blocks saving
    "const B=v=>new TextEncoder().encode(v).length;"
    "document.querySelectorAll('input[data-max]').forEach(i=>{const h=document.createElement('small');h.className='hint';i.after(h);"
    "i._chk=()=>{const n=B(i.value),mx=+i.dataset.max,mn=+(i.dataset.min||0);let m='';"
    "if(n>mx)m='Too long: '+n+' characters, at most '+mx+' allowed (nothing is cut off; please shorten).';"
    "else if(n&&n<mn)m='Too short: at least '+mn+' characters.';"
    "i.classList.toggle('bad',!!m);h.classList.toggle('bad',!!m);h.textContent=m||(n>=mx*0.75?n+' / '+mx+' characters':'');return !m};"
    "i.addEventListener('input',i._chk);i._chk()});"
    "document.querySelectorAll('form').forEach(f=>f.addEventListener('submit',ev=>{"
    "const bad=[...f.querySelectorAll('input[data-max]')].filter(i=>!i._chk());"
    "if(bad.length){ev.preventDefault();ev.stopImmediatePropagation();bad[0].focus()}},true));";

static const char* const kPages[][2] = {
    {"/", "Monitor & Control"}, {"/network", "Network"}, {"/mqtt", "MQTT"},
    {"/ha", "Home Assistant"}, {"/debug", "Debug"}, {"/system", "System"}};

static String head(const char* path, const char* title, const char* refresh_to = nullptr) {
  String h;
  h.reserve(10000);
  h += "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
       "<meta name='viewport' content='width=device-width,initial-scale=1'>";
  if (refresh_to) { h += "<meta http-equiv='refresh' content='10;url="; h += refresh_to; h += "'>"; }
  h += "<title>";
  h += title;
  h += " · Sundance bridge</title><link rel='stylesheet' href='/a/app.css?v=" FW_VERSION "'></head><body><header><div class='top'><div class='brand'>";
  h += esc(settings::cfg.device_name);
  h += " <small>bridge</small></div>"
       "<span class='pill' id='p_bus'>…</span><span class='pill' id='p_net'>…</span>"
       "<span class='pill' id='p_mqtt'>…</span><span class='pill' id='p_inj'>…</span></div><nav>";
  for (auto& p : kPages) {
    h += "<a href='";
    h += p[0];
    h += strcmp(p[0], path) == 0 ? "' class='on'>" : "'>";
    h += p[1];
    h += "</a>";
  }
  h += "</nav></header><main>";
  if (!strcmp(net::link_name(), "ap"))
    h += "<div class='note warn'>Setup access point is active: WiFi is not configured or did not connect. "
         "Enter your WiFi on the <a href='/network'>Network</a> page.</div>";
  return h;
}

static void send_page(String& h, const char* extra_js = "", int code = 200) {
  h += "</main><footer>Sundance bridge " FW_VERSION " · <a href='https://github.com/lmaertin/sundance-legacy-panel-decoder' "
       "target='_blank' rel='noopener'>github.com/lmaertin/sundance-legacy-panel-decoder</a></footer><script>";
  h += kJs;  // small (1.5 KB), stays inline: every extra request is one more chance for a reset connection
  h += extra_js;
  h += "</script></body></html>";
  server.send(code, "text/html", h);
}

static void page_message(int code, const char* title, const char* text, const char* back = "/", bool rebooting = false) {
  String h = head("", title, rebooting ? back : nullptr);
  h += "<div class='card'><h2>";
  h += esc(title);
  h += "</h2><p>";
  h += esc(text);
  h += "</p>";
  if (rebooting) h += "<p class='mut'>This page reloads in about 10 s. If the address changed, open the new one.</p>";
  h += "<div class='btns'><a href='";
  h += back;
  h += "'><button>Back</button></a></div></div>";
  send_page(h, "", code);
}

static String sw(const char* name, bool on, const char* text, const char* id = nullptr) {
  String h = "<label class='sw'><input type='checkbox' name='";
  h += name;
  h += "' value='1'";
  if (id) { h += " id='"; h += id; h += "'"; }
  if (on) h += " checked";
  h += "> ";
  h += text;
  h += "</label>";
  return h;
}

static String field(const char* label, const char* name, const String& value, const char* attrs = "",
                    const char* type = "text") {
  String h = "<div><label>";
  h += label;
  h += "</label><input type='";
  h += type;
  h += "' name='";
  h += name;
  h += "' value='";
  h += value;
  h += "' ";
  h += attrs;
  h += "></div>";
  return h;
}

// ---------------------------------------------------------------- pages
static const char* reset_reason() {
  static const char* const n[] = {"unknown", "power_on", "run_pin", "soft", "watchdog", "debug", "glitch", "brownout"};
  unsigned r = (unsigned)rp2040.getResetReason();
  return r < 8 ? n[r] : "unknown";
}

static void handle_status() {
  if (captive_redirect() || !auth()) return;
  String h = head("/", "Monitor & Control");
  h += "<div class='card'><h2>Display</h2><div class='grid'>"
       "<div class='tile'><div class='k'>Water</div><div class='v' id='s_wt'>–</div></div>"
       "<div class='tile'><div class='k'>Set temperature</div><div class='v' id='s_st'>–</div></div>"
       "<div class='tile'><div class='k'>Panel display</div><div class='v'><span class='lcd' id='s_disp'>----</span></div></div>"
       "<div class='tile'><div class='k'>Clock · mode</div><div class='v' id='s_clk' style='font-size:18px'>–</div></div>"
       "</div><div class='syms' id='s_sym'></div>"
       "<div class='btns hide' id='syb' style='align-items:center;margin-top:12px'><button id='sync'>Read set temp and clock</button>"
       "<span class='mut' id='syres'>After a restart the panel shows both only on request (Warmer once, then Display).</span></div></div>";
  if (bus::stats.fault) {
    h += "<div class='note bad'>Fault lock: the readback check (KEYS ctrl) did not match (";
    h += bus::result_name((bus::Result)bus::stats.fault_reason);
    h += "). Key presses are blocked until the next reboot. Check the adapter before rebooting.</div>";
  }
  // only shown in read/write mode (jumper JP1 on G-C), see onstate below
  h += "<div class='card hide' id='ctl'><h2>Control</h2><div class='set'>"
       "<div class='sbox'><div class='k'>Target temperature</div><div class='step' id='tst' data-min='";
  h += String((int)TEMP_MIN) + "' data-max='" + String((int)TEMP_MAX) + "'>";
  h += "<button class='rnd' id='tm' title='1 °C cooler'>−</button><b id='tv'>–</b>"
       "<button class='rnd' id='tp' title='1 °C warmer'>+</button></div>"
       "<div class='mut' id='tinfo'>The bridge presses Warmer/Cooler until the spa shows the target.</div></div>"
       "<div class='sbox'><div class='k'>Heat mode</div><div class='seg' id='seg'>"
       "<button data-m='standard'>Standard</button><button data-m='economy'>Economy</button></div>"
       "<div class='mut' id='minfo'>Economy heats only during the filter cycles.</div></div>"
       "</div>"
       "<h3 class='sub'>Panel keys</h3><div class='keys'>";
  static const char* const kGroups[][4] = {
      {"Temperature", "warmer:Warmer", "cooler:Cooler", nullptr},
      {"Jets · blower", "jets1:Jets 1", "jets2:Jets 2", "blower:Blower"},
      {"Display", "display:Display", "invert:Invert", nullptr},
      {"Filter cycle · mode", "cycle:Cycle", "mode:Mode", "select:Select"}};
  for (auto& g : kGroups) {
    h += "<div class='kgrp'><div class='k'>";
    h += g[0];
    h += "</div><div class='row'>";
    for (int i = 1; i < 4 && g[i]; i++) {
      String id(g[i]);
      int c = id.indexOf(':');
      String key = id.substring(0, c), label = id.substring(c + 1);
      h += "<button class='key' data-k='" + key + "' id='b_" + key + "' title='" + label + "'><svg aria-hidden='true'><use href='/i/icons.svg?v=" FW_VERSION "#k_" + key +
           "'/></svg><span>" + label + "</span></button>";
    }
    h += "</div></div>";
  }
  h += "</div><p id='kres' class='mut' style='margin-top:14px'>One press per click, like a finger on the panel. "
       "The first Warmer/Cooler press only shows the set temperature.</p></div>";
  h += "<div class='card'><h2>Recent keys</h2><p class='mut' id='s_key'></p></div>";
  h += "<div class='cols'><div class='card'><h2>Bus</h2><table id='s_bus'></table></div>"
       "<div class='card'><h2>Network</h2><table id='s_net'></table></div></div>";
  static const char js[] =
      "function e(s){return String(s).replace(/[&<>\"']/g,c=>'&#'+c.charCodeAt(0)+';')}"
      "function rows(o){return Object.entries(o).map(([k,v])=>'<tr><td>'+e(k)+'</td><td>'+e(v)+'</td></tr>').join('')}"
      "function t(v){return v==null?'–':v.toFixed(1)+' °C'}"
      "function up(u){const d=Math.floor(u/86400),h=Math.floor(u%86400/3600),m=Math.floor(u%3600/60);"
      "return (d?d+'d ':'')+h+'h '+m+'m'}"
      "let base=-1,pend=null,pto=0;"
      "const SY={heater:'Heater',set_temp:'Set temperature',pump1:'Jets 1',pump2:'Jets 2',blower:'Blower',sanitizer:'Sanitizer',"
      "filter:'Filter',lock:'Lock',set_time:'Set time',cycle_set:'Filter cycle',clock:'Start time',duration:'Duration',"
      "am:'AM',pm:'PM',mode_standard:'Standard',celsius:'°C'},NOI=['am','pm','mode_standard','celsius'];"
      "$('s_sym').innerHTML=Object.keys(SY).map(k=>'<span class=\"sy\" id=\"y_'+k+'\">'+(NOI.includes(k)?'':"
      "'<svg aria-hidden=\"true\"><use href=\"/i/icons.svg?v=" FW_VERSION "#s_'+k+'\"/></svg>')+SY[k]+'</span>').join('');"
      "function fb(b,ok){if(!b)return;b.classList.remove('wait');b.disabled=false;b.classList.add(ok?'okb':'bad');"
      "setTimeout(()=>b.classList.remove('okb','bad'),1500)}"
      "document.querySelectorAll('[data-k]').forEach(b=>b.onclick=async()=>{if(pend)return;const k=b.dataset.k;"
      "pend=b;b.disabled=true;b.classList.add('wait');$('kres').textContent=k+': sent…';"
      "clearTimeout(pto);pto=setTimeout(()=>{if(pend==b){pend=null;fb(b,false);$('kres').textContent=k+': no answer'}},15000);"
      "try{const r=await fetch('/api/key?name='+k,{method:'POST'});if(!r.ok){pend=null;fb(b,false);$('kres').textContent=k+': rejected ('+r.status+')'}"
      "else poll()}catch(x){pend=null;fb(b,false);$('kres').textContent='failed: '+x}});"
      "let tgt=null,tto=null,mpend=null;const TS=$('tst'),TMIN=+TS.dataset.min,TMAX=+TS.dataset.max;"
      "async function cmd(sub,v){try{const r=await fetch('/api/cmd?sub='+sub+'&v='+encodeURIComponent(v),{method:'POST'});"
      "if(!r.ok)throw r.status;poll()}catch(x){$('kres').textContent=sub+': rejected ('+x+')';if(sub=='mode'){mpend=null;seg(S.mode)}"
      "else{tgt=null;TS.classList.remove('wait');tshow()}}}"
      "function tshow(){const v=tgt!=null?tgt:S.target_temp;$('tv').textContent=v==null?'–':v.toFixed(0)+' °C';"
      "$('tm').disabled=v!=null&&v<=TMIN;$('tp').disabled=v!=null&&v>=TMAX;"
      "$('tinfo').textContent=tgt!=null?'Setting '+tgt+' °C …':S.target_pending?'Setting '+S.target_temp+' °C …':S.set_temp==null?'Set temperature not read yet: + or − shows it.':"
      "'The bridge presses Warmer/Cooler until the spa shows the target.'}"
      "function tstep(d){let v=tgt!=null?tgt:S.target_temp;if(v==null){fetch('/api/key?name=warmer',{method:'POST'}).then(poll);$('tinfo').textContent='Reading the set temperature …';return}"
      "v=Math.min(TMAX,Math.max(TMIN,Math.round(v)+d));tgt=v;TS.classList.add('wait');tshow();"
      "clearTimeout(tto);tto=setTimeout(()=>cmd('set_temp',v),700)}"
      "$('tm').onclick=()=>tstep(-1);$('tp').onclick=()=>tstep(1);"
      "function seg(m){document.querySelectorAll('#seg button').forEach(b=>{b.classList.toggle('sel',b.dataset.m==m);"
      "b.classList.toggle('wait',b.dataset.m==mpend)})}"
      "document.querySelectorAll('#seg button').forEach(b=>b.onclick=()=>{if(mpend||b.dataset.m==S.mode)return;"
      "mpend=b.dataset.m;seg(S.mode);$('minfo').textContent='Switching to '+mpend+' …';cmd('mode',mpend)});"
"let spend=false;$('sync').onclick=()=>{if(spend)return;spend=true;$('sync').disabled=true;$('syres').textContent='Reading … (about 10 s)';cmd('sync','1')};"
      "let S={};"
      "window.onstate=s=>{S=s;$('s_wt').textContent=t(s.water_temp);$('s_st').textContent=t(s.set_temp);"
      "$('s_disp').textContent=s.display==null?'----':s.display;"
      "$('s_clk').textContent=(s.clock||'–')+' · '+(s.mode||'–');"
      "Object.keys(SY).forEach(k=>{const v=s.sym[k],y=$('y_'+k);if(y){y.className='sy'+(v=='on'?' on':v=='blink'?' blink':'');"
      "y.title=SY[k]+(v=='on'?': on':v=='blink'?': blinking':': off')}});"
      "$('ctl').classList.toggle('hide',s.inject!='read_write');$('syb').classList.toggle('hide',s.inject!='read_write');"
      "[['jets1','pump1','Jets 1'],['jets2','pump2','Jets 2'],['blower','blower','Blower']].forEach(([b,y,l])=>{const on=s.sym[y]=='on';"
      "$('b_'+b).querySelector('span').textContent=l+(on?' · on':'');$('b_'+b).classList.toggle('on',on)});"
      "const L=s.last_result,q=L?L.seq:0;if(base<0)base=q;else if(q!=base){base=q;"
      "if(pend&&pend.dataset.k==L.cmd){fb(pend,L.ok);pend=null;clearTimeout(pto)}"
      "if(L.cmd=='set_temp'&&tgt!=null){tgt=null;TS.classList.remove('wait')}"
"if(L.cmd=='sync'&&spend){spend=false;$('sync').disabled=false;$('syres').textContent=(L.ok?'Read: ':'Not read: ')+(L.detail||'')}"
      "if(L.cmd=='mode'&&mpend){mpend=null;$('minfo').textContent=L.ok?'Economy heats only during the filter cycles.':'Not switched: '+(L.detail||'failed')}"
      "$('kres').innerHTML='<b>'+e(L.cmd)+'</b>: '+(L.ok?'<span style=\"color:#2e7d32\">ok</span>':"
      "'<span style=\"color:#c62828\">'+e(L.detail||'failed')+'</span>')}"
      "if(pend||tgt!=null||mpend||spend||s.target_pending)setTimeout(poll,500);tshow();seg(s.mode);"
      "$('s_key').innerHTML=(s.key_log&&s.key_log.length)?s.key_log.map(k=>e(k.key)+' · '+"
      "(k.ago_s<60?k.ago_s.toFixed(0)+' s':Math.floor(k.ago_s/60)+' min')+' ago · '+(k.held?'held '+k.ms+' ms':k.ms+' ms')+"
      "(k.ctrl?'':' · <b>not on KEYS ctrl</b>')).join('<br>'):'No key presses seen since start';"
      "$('s_bus').innerHTML=rows({'Frames/s':s.fps.toFixed(1),'Frames':s.frames,'Errors':s.errors,"
      "'KEYS readback mismatches':s.ctrl_mismatch});"
      "$('s_net').innerHTML=rows({'Interface':s.link,'IP':s.ip||'–',...(s.wifi_rssi!=null?{'WiFi signal':s.wifi_rssi+' dBm · '+s.wifi_quality+' % '+"
      "'▂▄▆█'.slice(0,s.wifi_quality>=75?4:s.wifi_quality>=50?3:s.wifi_quality>=25?2:1)+(s.wifi_quality<25?' (weak)':'')}:{}),'MQTT':s.mqtt?'connected':'not connected ('+({'-10':'broker name not found','-4':'timeout','-2':'connection failed','4':'wrong user/password','5':'not authorized'}[s.mqtt_rc]||'rc '+s.mqtt_rc)+')','Uptime':up(s.uptime)})}";
  send_page(h, js);
}

static void handle_network() {
  if (captive_redirect() || !auth()) return;
  const settings::Settings& c = settings::cfg;
  String h = head("/network", "Network");
  h += "<form method='post' action='/save/network'><div class='card'><h2>Interface</h2>"
       "<div class='seg'><input type='radio' name='net' id='n_w' value='wifi'";
  h += c.net_mode == NET_WIFI ? " checked" : "";
  h += "><label for='n_w'>WiFi</label><input type='radio' name='net' id='n_l' value='lan'";
  h += c.net_mode == NET_LAN ? " checked" : "";
  h += "><label for='n_l'>LAN (W5500)</label></div>"
       "<p class='mut' style='margin-top:8px'>Only one interface is used, never both. With LAN, WiFi stays off and there is "
       "no setup access point.</p><div id='wifi' class='row2'>";
  h += field("WiFi name (SSID)", "ssid", esc(c.wifi_ssid), "data-max='32' autocomplete='off' id='ssid'");
  h += field(c.wifi_pass[0] ? "WiFi password (stored; empty = keep)" : "WiFi password", "wpass", "",
             "data-max='63' data-min='8' autocomplete='new-password' id='wpass'", "password");
  h += "</div><label class='sw' style='margin-top:8px'><input type='checkbox' id='wshow'> Show password</label><div id='scan'><div class='btns' style='margin-top:12px;align-items:center'>"
       "<button type='button' id='sbtn'>Scan for networks</button><span class='mut' id='smsg'></span></div>"
       "<div id='slist' class='nets'></div></div></div><div class='card'><h2>Address</h2>";
  h += field("Hostname", "host", esc(c.hostname), "data-max='32' id='host'");
  h += "<p class='mut' style='margin-top:6px'>On your network the bridge is reachable as <code>http://<span id='hname'></span>.local</code>.</p>";
  h += sw("dhcp", c.dhcp, "DHCP (automatic address)", "dhcp");
  h += "<div id='static' class='row2'>";
  h += field("IP address", "ip", ipstr(c.ip), "placeholder='192.168.1.50'");
  h += field("Netmask", "mask", ipstr(c.mask), "placeholder='255.255.255.0'");
  h += field("Gateway", "gw", ipstr(c.gw), "placeholder='192.168.1.1'");
  h += field("DNS (empty = gateway)", "dns", ipstr(c.dns));
  h += "</div><div class='btns'><button class='pri'>Save and reboot</button></div></div></form>";
  // scan list: tap a network to take its name; signal as bars and dBm, lock = password needed
  static const char js[] =
      "function vis(){$('wifi').classList.toggle('hide',!$('n_w').checked);$('scan').classList.toggle('hide',!$('n_w').checked);"
      "$('static').classList.toggle('hide',$('dhcp').checked)}"
      "for(const i of ['n_w','n_l','dhcp'])$(i).onchange=vis;vis();"
      "function e(s){return String(s).replace(/[&<>\"']/g,c=>'&#'+c.charCodeAt(0)+';')}"
      "function bars(r){const n=r>=-55?4:r>=-65?3:r>=-75?2:1;let h='<span class=\"bars\">';"
      "for(let i=1;i<=4;i++)h+='<i style=\"height:'+(i*4)+'px\"'+(i<=n?' class=\"on\"':'')+'></i>';return h+'</span>'}"
      "let st=null;function show(d){const L=$('slist');"
      "if(d.state=='off'){$('smsg').textContent='Scanning only works while the bridge runs on WiFi (now LAN).';$('sbtn').disabled=true;return}"
      "$('sbtn').disabled=d.state=='running';"
      "$('smsg').textContent=d.state=='running'?'Scanning…':d.nets.length?d.nets.length+' networks, tap one to use it':'No networks found';"
      "L.innerHTML=d.nets.map(n=>'<button type=\"button\" class=\"net\" data-s=\"'+e(n.ssid)+'\">'+bars(n.rssi)+"
      "'<span class=\"ssid\">'+e(n.ssid)+'</span><span class=\"mut\">'+(n.enc?'🔒 ':'')+n.rssi+' dBm</span></button>').join('');"
      "for(const b of L.querySelectorAll('.net'))b.onclick=()=>{$('ssid').value=b.dataset.s;$('wpass').focus()};"
      "if(d.state=='running'){clearTimeout(st);st=setTimeout(()=>load(false),1500)}}"
      "async function load(start){try{show(await(await fetch('/api/scan'+(start?'?start=1':''))).json())}catch(x){}}"
      "$('sbtn').onclick=()=>load(true);"
      "load(!$('ssid').value);"
      "$('wshow').onchange=()=>{$('wpass').type=$('wshow').checked?'text':'password'};"
      "function hn(){$('hname').textContent=$('host').value||'…'}$('host').oninput=hn;hn();";
  send_page(h, js);
}

static void handle_mqtt() {
  if (!auth()) return;
  const settings::Settings& c = settings::cfg;
  String h = head("/mqtt", "MQTT");
  h += "<form method='post' action='/save/mqtt'><div class='card'><h2>Broker</h2><div class='row2'>";
  h += field("Host (empty = MQTT off)", "mhost", esc(c.mqtt_host), "data-max='63' placeholder='homeassistant.local'");
  h += field("Port", "mport", String(c.mqtt_port), "min='1' max='65535'", "number");
  h += field("User (optional)", "muser", esc(c.mqtt_user), "data-max='32' autocomplete='off'");
  h += field(c.mqtt_pass[0] ? "Password (stored; empty = keep)" : "Password (optional)", "mpass", "",
             "data-max='128' autocomplete='new-password'", "password");
  h += "</div>";
  if (c.mqtt_pass[0]) h += sw("mpclr", false, "Remove stored password");
  h += "</div><div class='card'><h2>Topics</h2>";
  h += field("Base topic", "mbase", esc(c.mqtt_base), "data-max='47'");
  h += "<p class='mut' style='margin-top:8px'>State <code>&lt;base&gt;/state</code>, availability <code>&lt;base&gt;/status</code>, "
       "commands <code>&lt;base&gt;/cmd/…</code>, results <code>&lt;base&gt;/result</code>.</p>"
       "<div class='btns'><button class='pri'>Save and reboot</button></div></div></form>";
  send_page(h);
}

static void handle_ha() {
  if (!auth()) return;
  const settings::Settings& c = settings::cfg;
  String h = head("/ha", "Home Assistant");
  h += "<form method='post' action='/save/ha'><div class='card'><h2>MQTT discovery</h2>";
  h += sw("disc", c.ha_discovery, "Announce entities to Home Assistant");
  h += "<div class='row2'>";
  h += field("Discovery prefix", "hpre", esc(c.ha_prefix), "data-max='32'");
  h += field("Device id (a-z, 0-9, _)", "devid", esc(c.device_id), "data-max='32'");
  h += field("Device name", "devname", esc(c.device_name), "data-max='32'");
  h += "</div><p class='mut' style='margin-top:10px'>Entity ids become <code>&lt;device id&gt;_water_temp</code> and so on. "
       "Changing prefix or id removes the old entries first. Buttons, switches and the set temperature are always "
       "published; they only reach the spa in read/write mode (jumper JP1, System page).</p>"
       "<div class='btns'><button class='pri'>Save and reboot</button></div></div></form>";
  send_page(h);
}

static void handle_control() {  // merged into the front page (0.4.8)
  server.sendHeader("Location", "/");
  server.send(302, "text/plain", "");
}

static void handle_system() {
  if (!auth()) return;
  String h = head("/system", "System");
  h += "<div class='card'><h2>Bus access (jumper JP1)</h2><p>Now: <b id='acc'>…</b></p><div class='acc'>"
       "<b>G-C · read/write</b><span>Key presses from this page and from Home Assistant reach the spa. "
       "The panel works as before.</span>"
       "<b>C-P · read-only</b><span>The bridge only listens; the panel is wired straight to the controller. "
       "The Control card is hidden.</span></div>"
       "<p class='mut'>The bridge checks the jumper by itself every few seconds (a 15 µs test pulse in the bus pause). "
       "After moving the jumper, the state follows within about 10 s.</p></div>";
  h += "<form method='post' action='/save/admin'><div class='card'><h2>Admin password</h2>"
       "<p class='mut'>For this panel (user <code>" ADMIN_USER "</code>) and the setup access point <code>"
       SETUP_AP_SSID "</code>. At least 8 characters.</p>";
  if (default_admin_pass()) h += "<p class='mut'>Currently the default password from defaults.h.</p>";
  h += "<div class='row2'>";
  h += field("New password", "apass", "", "data-max='63' data-min='8' autocomplete='new-password'", "password");
  h += field("Repeat", "apass2", "", "data-max='63' data-min='8' autocomplete='new-password'", "password");
  h += "</div><div class='btns'><button class='pri'>Change password</button></div></div></form>";

  h += "<div class='card'><h2>Firmware update</h2><p class='mut'>Running version <b>" FW_VERSION "</b>, built "
       __DATE__ " " __TIME__ ". Choose a <code>.bin</code> (not .uf2) built with the 1 MB filesystem option. "
       "The bridge installs it during the next boot; settings are kept. If the new firmware does not start, "
       "flash it over USB (BOOTSEL).</p>"
       "<div class='btns' style='align-items:center'><input type='file' id='fw' accept='.bin'>"
       "<button class='pri' id='fwgo' disabled>Upload and install</button></div>"
       "<div class='bar' style='height:8px;background:var(--line);border-radius:4px;margin-top:12px;overflow:hidden'>"
       "<div id='fwbar' style='height:100%;width:0;background:var(--acc)'></div></div><p class='mut' id='fwmsg'></p></div>";
  // spa clock: set by hand (date/time, this device, NTP) and the automatic NTP sync
  h += "<div class='card'><h2>Spa clock</h2><table><tr><td>Spa (last seen on the panel)</td><td id='cspa'>…</td></tr>"
       "<tr><td>Bridge time (NTP)</td><td id='btime'>…</td></tr><tr><td>Last automatic sync</td><td id='clast'>–</td></tr></table>"
       "<h3 class='sub'>Set now</h3><div id='cman'><div class='crow'><input type='date' id='cd' title='Leave empty to set only the time'>"
       "<input type='time' id='ct'><button id='cset'>Set</button></div>"
       "<div class='btns' style='margin-top:10px'><button type='button' id='cnow'>Set to this device's time</button>"
       "<button type='button' id='cntp'>Set to NTP time</button></div>"
       "<p class='mut' id='cres'>The bridge opens the clock menu and presses Warmer/Cooler until the panel shows the target "
       "(up to a minute; from 2000 after a power cut about a minute more).</p></div>"
       "<p class='mut hide' id='cro'>Setting needs jumper JP1 on read/write (G-C).</p>";
  h += "<form method='post' action='/save/clock'><h3 class='sub'>Automatic sync</h3><p class='mut'>After a start and daily at the "
       "time below the bridge reads the panel clock and sets date and time from NTP (time zone Germany with daylight saving "
       "time) when it is off by 2 minutes or more; after a start and once a week it sets them anyway (the date can only be "
       "checked in the menu). Avoid the start of a filter cycle (default 12:00).</p>";
  h += sw("auto", settings::cfg.clock_auto, "Set the spa clock automatically");
  {
    char at[8];
    snprintf(at, sizeof at, "%02u:%02u", settings::cfg.clock_auto_min / 60, settings::cfg.clock_auto_min % 60);
    h += "<div class='row2'>";
    h += field("Daily at", "atime", at, "required", "time");
    h += field("NTP server", "ntp", settings::cfg.ntp_server, "data-max='63' required");
  }
  h += "</div><div class='btns'><button class='pri'>Save</button></div></form></div>";
  h += "<div class='card'><h2>Backup and restore</h2><p class='mut'>All settings as a file: network, MQTT, "
       "Home Assistant and the admin password. The file contains the passwords in plain text; keep it safe.</p>"
       "<div class='btns' style='align-items:center'><a href='/api/settings' download><button type='button'>Download settings</button></a></div>"
       "<div class='btns' style='align-items:center'><input type='file' id='bk' accept='.json,application/json'>"
       "<button class='pri' id='bkgo' disabled>Restore and reboot</button></div><p class='mut' id='bkmsg'></p></div>";
  h += "<div class='card'><h2>Maintenance</h2><table>";
  h += "<tr><td>Settings</td><td>";
  h += settings::from_flash ? "saved in flash" : "defaults (nothing saved yet)";
  h += "</td></tr><tr><td>Firmware built</td><td>" __DATE__ " " __TIME__ "</td></tr>";
  h += "</table><div class='btns'>"
       "<form method='post' action='/reboot'><button>Reboot</button></form>"
       "<form method='post' action='/reset' onsubmit=\"return confirm('Reset all settings (network, MQTT, Home Assistant, "
       "injection, admin password) to the defaults and reboot?')\"><button class='dng'>Reset settings</button></form>"
       "</div><p class='mut' style='margin-top:12px'>Password forgotten or LAN unreachable: within 3 s after power-up hold "
       "BOOTSEL for 2 s to reset all settings.</p></div>";
  static const char js[] =
      "$('fw').onchange=()=>{$('fwgo').disabled=!$('fw').files.length};"
      "$('fwgo').onclick=()=>{const f=$('fw').files[0];if(!f)return;$('fwgo').disabled=true;"
      "const d=new FormData();d.append('firmware',f,f.name);const x=new XMLHttpRequest();x.open('POST','/api/update');"
      "x.upload.onprogress=e=>{if(e.lengthComputable){$('fwbar').style.width=(100*e.loaded/e.total)+'%';"
      "$('fwmsg').textContent='Uploading '+Math.round(100*e.loaded/e.total)+' %'}};"
      "x.onload=()=>{let r={};try{r=JSON.parse(x.responseText)}catch(e){}"
      "if(r.ok){$('fwmsg').textContent='Installed, rebooting. This page reloads in about 20 s.';setTimeout(()=>location.reload(),20000)}"
      "else{$('fwmsg').textContent='Not installed: '+(r.error||x.status);$('fwgo').disabled=false}};"
      "x.onerror=()=>{$('fwmsg').textContent='Upload failed (connection)';$('fwgo').disabled=false};x.send(d)};"
      "$('bk').onchange=()=>{$('bkgo').disabled=!$('bk').files.length;$('bkmsg').textContent=''};"
      "$('bkgo').onclick=async()=>{const f=$('bk').files[0];if(!f)return;"
      "if(!confirm('Replace all settings with '+f.name+' and reboot?'))return;$('bkgo').disabled=true;"
      "try{const t=await f.text();const x=await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'text/plain'},body:t});"
      "let r={};try{r=await x.json()}catch(e){}"
      "if(r.ok){$('bkmsg').textContent='Restored, rebooting. This page reloads in about 15 s (if the address changed, open the new one).';"
      "setTimeout(()=>location.reload(),15000)}else{$('bkmsg').textContent='Not restored: '+(r.error||x.status);$('bkgo').disabled=false}}"
      "catch(e){$('bkmsg').textContent='Not restored: '+e;$('bkgo').disabled=false}};"
      "let cpend=false,cbase=-1;const P=n=>String(n).padStart(2,'0');"
      "async function cmdclk(v){if(cpend)return;cpend=true;$('cman').classList.add('wait');$('cres').textContent='Setting '+v+' … (up to a minute)';"
      "try{const r=await fetch('/api/cmd?sub=clock&v='+encodeURIComponent(v),{method:'POST'});if(!r.ok)throw r.status}"
      "catch(x){cpend=false;$('cman').classList.remove('wait');$('cres').textContent='Rejected ('+x+')'}}"
      "{const d=new Date();$('cd').value=d.getFullYear()+'-'+P(d.getMonth()+1)+'-'+P(d.getDate());$('ct').value=P(d.getHours())+':'+P(d.getMinutes())}"
      "$('cset').onclick=()=>{const t=$('ct').value,d=$('cd').value;if(!t){$('cres').textContent='Enter a time';return}cmdclk(d?d+' '+t:t)};"
      "$('cnow').onclick=()=>{const d=new Date();cmdclk(d.getFullYear()+'-'+P(d.getMonth()+1)+'-'+P(d.getDate())+' '+P(d.getHours())+':'+P(d.getMinutes()))};"
      "$('cntp').onclick=()=>cmdclk('ntp');"
      "window.onstate=s=>{$('btime').textContent=(s.bridge_time||'no NTP time')+' · NTP '+s.ntp;"
      "$('cspa').textContent=s.clock||'unknown (shown after Display or a sync)';$('clast').textContent=s.clock_auto_status||'–';"
      "const rw=s.inject=='read_write';$('cman').classList.toggle('hide',!rw);$('cro').classList.toggle('hide',rw);$('cntp').disabled=s.ntp!='ok';"
      "const L=s.last_result,q=L?L.seq:0;if(cbase<0)cbase=q;else if(q!=cbase){cbase=q;"
      "if(L.cmd=='clock'&&cpend){cpend=false;$('cman').classList.remove('wait');$('cres').textContent=(L.ok?'Done: ':'Not set: ')+(L.detail||'')}}"
      "if(cpend)setTimeout(poll,500);"
      "$('acc').textContent={read_write:'read/write (G-C)',read_only:'read-only (C-P)',"
      "fault:'fault lock: presses blocked until reboot',unknown:'not checked yet (needs a running bus)'}[s.inject]||s.inject};";
  send_page(h, js);
}

// tiny image without login: the page shown after saving the network settings loads it from
// http://<hostname>.local to notice when the bridge is reachable on the new network
static void handle_ping() {
  static const uint8_t gif[] = {0x47, 0x49, 0x46, 0x38, 0x39, 0x61, 1, 0, 1, 0, 0x80, 0, 0, 0, 0, 0, 0xff, 0xff, 0xff,
                                0x21, 0xf9, 4, 1, 0, 0, 0, 0, 0x2c, 0, 0, 0, 0, 1, 0, 1, 0, 0, 2, 2, 0x44, 1, 0};
  server.sendHeader("Cache-Control", "no-store");
  server.send_P(200, "image/gif", (const char*)gif, sizeof gif);
}

static void handle_scan() {
  if (!auth()) return;
  if (server.hasArg("start")) net::scan_start();
  net::scan_json(json, sizeof json);
  server.sendHeader("Cache-Control", "no-store");
  server.send(200, "application/json", json);
}

// ---------------------------------------------------------------- firmware update
// The .bin is written to a LittleFS file (filesystem of 1 MB, board option flash=4194304_1048576),
// then PicoOTA copies it into place during the next boot. Settings (EEPROM sector) are kept.
static String upd_err;           // empty = no error so far
static bool upd_auth = false;
static size_t upd_size = 0;

static void handle_resolve() {  // debug: /api/resolve?name=host
  if (!auth()) return;
  IPAddress r;
  uint32_t t = millis();
  int ok = WiFi.hostByName(server.arg("name").c_str(), r, 4000);
  char b[200];
  snprintf(b, sizeof b, "{\"ok\":%d,\"ip\":\"%s\",\"ms\":%lu,\"dns\":\"%s\",\"gw\":\"%s\"}", ok, r.toString().c_str(),
           (unsigned long)(millis() - t), WiFi.dnsIP().toString().c_str(), WiFi.gatewayIP().toString().c_str());
  server.send(200, "application/json", b);
}

static void handle_info() {
  if (!auth()) return;
  FSInfo i{};
  bool fs = LittleFS.begin() && LittleFS.info(i);
  char b[360];
  snprintf(b, sizeof b,
           "{\"fw\":\"%s\",\"built\":\"%s %s\",\"link\":\"%s\",\"ip\":\"%s\",\"hostname\":\"%s\","
           "\"update_space\":%lu,\"uptime\":%lu,\"reset_reason\":\"%s\"}",
           FW_VERSION, __DATE__, __TIME__, net::link_name(), net::ip_address(), settings::cfg.hostname,
           fs ? (unsigned long)(i.totalBytes - i.usedBytes) : 0ul, (unsigned long)(millis() / 1000), reset_reason());
  server.sendHeader("Cache-Control", "no-store");
  server.send(200, "application/json", b);
}

static void update_upload() {  // called for every chunk of the uploaded file
  HTTPUpload& up = server.upload();
  rp2040.wdt_reset();  // writing ~450 KB takes several seconds
  if (up.status == UPLOAD_FILE_START) {
    upd_err = "";
    upd_size = 0;
    upd_auth = net::setup_ap() || server.authenticate(ADMIN_USER, settings::cfg.admin_pass);
    if (!upd_auth) return;
    if (g_save_allowed && !g_save_allowed()) { upd_err = "busy: a key press is being injected"; return; }
    FSInfo i{};
    if (!LittleFS.begin() || !LittleFS.info(i)) { upd_err = "no filesystem: build with flash=4194304_1048576"; return; }
    LittleFS.remove("firmware.bin");  // leftover of an aborted upload
    LittleFS.info(i);
    if (!Update.begin(i.totalBytes - i.usedBytes, U_FLASH)) { upd_err = "cannot start update"; return; }
  } else if (up.status == UPLOAD_FILE_WRITE) {
    if (!upd_auth || upd_err.length()) return;
    if (upd_size == 0 && up.currentSize >= 4 && memcmp(up.buf, "UF2\n", 4) == 0) {
      upd_err = "this is a .uf2 file; upload the .bin";
      Update.end();
      return;
    }
    if (Update.write(up.buf, up.currentSize) != up.currentSize) {
      StreamString e;
      Update.printError(e);
      upd_err = String("write failed: ") + e;
      Update.end();
      return;
    }
    upd_size += up.currentSize;
  } else if (up.status == UPLOAD_FILE_END) {
    if (!upd_auth || upd_err.length()) return;
    if (upd_size < 64 * 1024) { upd_err = "file too small for a firmware image"; Update.end(); return; }
    if (!Update.end(true)) {
      StreamString e;
      Update.printError(e);
      upd_err = String("check failed: ") + e;
    }
  } else if (up.status == UPLOAD_FILE_ABORTED) {
    Update.end();
    upd_err = "upload aborted";
  }
}

static void update_done() {  // after the whole request; answers JSON, reboots on success
  if (!upd_auth) { server.requestAuthentication(BASIC_AUTH, "Sundance bridge"); return; }
  char b[200];
  if (upd_err.length() || upd_size == 0) {
    String e = upd_err.length() ? upd_err : String("no file in field 'firmware'");
    e.replace("\"", "'");
    snprintf(b, sizeof b, "{\"ok\":false,\"error\":\"%s\"}", e.c_str());
    server.send(400, "application/json", b);
    return;
  }
  snprintf(b, sizeof b, "{\"ok\":true,\"size\":%lu,\"running\":\"%s\",\"reboot\":true}", (unsigned long)upd_size, FW_VERSION);
  server.send(200, "application/json", b);
  reboot_at = millis() + 1000;  // PicoOTA installs the new image during the boot
}

// ---------------------------------------------------------------- debug
static void handle_debug_api() {
  if (!auth()) return;
  uint32_t wave = server.hasArg("wave") ? (uint32_t)server.arg("wave").toInt() : 250;
  uint32_t wdel = server.hasArg("delay") ? (uint32_t)server.arg("delay").toInt() : 0;
  bool gp7 = server.arg("gp7") == "1";
  if (server.hasArg("inj")) bus::diag_inject_next((uint8_t)server.arg("inj").toInt());
  bool ok = bus::diag_run(300, wave, wdel, gp7);
  const bus::Diag& d = bus::diag();
  const bus::Stats& st = bus::stats;
  String j;
  j.reserve(9000);
  char b[200];
  snprintf(b, sizeof b,
           "{\"ok\":%s,\"seq\":%lu,\"uptime\":%lu,\"frames\":%lu,\"words\":%lu,\"resyncs\":%lu,\"rx_stalls\":%lu,"
           "\"last_partial\":%u,\"streak\":%lu,\"pio_pc\":%u,",
           ok ? "true" : "false", (unsigned long)d.seq, (unsigned long)(millis() / 1000), (unsigned long)st.frames,
           (unsigned long)st.words, (unsigned long)st.resyncs, (unsigned long)st.rx_stalls, (unsigned)st.last_partial,
           (unsigned long)st.streak, (unsigned)d.pio_pc);
  j += b;
  snprintf(b, sizeof b, "\"window_us\":%lu,\"samples\":%lu,\"pins\":[", (unsigned long)d.window_us,
           (unsigned long)d.samples);
  j += b;
  for (int k = 0; k < bus::kDiagPins; k++) {
    const bus::PinDiag& p = d.pin[k];
    snprintf(b, sizeof b, "%s{\"gpio\":%u,\"level\":%u,\"edges\":%lu,\"pull_up\":%d,\"pull_down\":%d}", k ? "," : "",
             (unsigned)p.gpio, (unsigned)p.level, (unsigned long)p.edges, (int)p.pull_up, (int)p.pull_down);
    j += b;
  }
  j += "],\"partial\":[";
  for (int k = 0; k < d.partial_n && k < 12; k++) {
    snprintf(b, sizeof b, "%s\"%08lx\"", k ? "," : "", (unsigned long)d.partial[k]);
    j += b;
  }
  snprintf(b, sizeof b, "],\"triggered\":%s,\"wave_delay_us\":%lu,\"wave_us\":%lu,\"wave\":[",
           d.triggered ? "true" : "false", (unsigned long)d.wave_delay_us, (unsigned long)d.wave_us);
  j += b;
  // waveform run-length coded: [value, count, value, count, ...]
  int i = 0, first = 1;
  while (i < d.wave_n) {
    int k = i;
    while (k < d.wave_n && d.wave[k] == d.wave[i]) k++;
    snprintf(b, sizeof b, "%s%u,%d", first ? "" : ",", (unsigned)d.wave[i], k - i);
    j += b;
    first = 0;
    i = k;
  }
  snprintf(b, sizeof b, "],\"wave_n\":%u", (unsigned)d.wave_n);
  j += b;
  if (d.gp7_tested) {
    snprintf(b, sizeof b, ",\"gp7_test\":{\"gp4_before\":%u,\"gp4_during\":%u,\"gp4_after\":%u,\"gp3_during\":%u,\"in_pause\":%s}",
             d.gp4_before, d.gp4_during, d.gp4_after, d.gp3_during, d.gp7_in_pause ? "true" : "false");
    j += b;
  }
  j += "}";
  server.sendHeader("Cache-Control", "no-store");
  server.send(200, "application/json", j);
}

static void handle_debug() {
  if (captive_redirect() || !auth()) return;
  String h = head("/debug", "Debug");
  h += "<div class='card'><h2>Bus inputs</h2>"
       "<p class='mut'>Each measurement pauses the capture for about 50 ms. Expected with a running spa: CLK about 240 and "
       "STB 2-4 level changes per 10 ms, DATA changes, all inputs <b>driven</b>. "
       "<b>floating</b> = the pin follows the internal pull resistor, so nothing drives it (wire, 4050 supply or socket).</p>"
       "<table id='pins'></table>"
       "<div class='btns' style='align-items:center'><button class='pri' id='go'>Measure</button>"
       "<label class='sw'><input type='checkbox' id='auto'> repeat every 3 s</label>"
       "<label>Waveform <select id='wl'><option value='120'>120 µs</option><option value='250' selected>250 µs</option>"
       "<option value='1000'>1 ms</option><option value='10000'>10 ms</option></select></label>"
       "<label>Start <input id='wd' type='number' value='0' min='0' max='20000' step='100' style='width:90px'> µs after STB</label>"
       "<span class='mut' id='msg'></span></div></div>"
       "<div class='card'><h2>Waveform</h2><p class='mut' id='winfo'></p>"
       "<canvas id='cv' style='width:100%;height:230px;display:block'></canvas></div>"
       "<div class='card'><h2>Capture</h2><table id='cap'></table></div>";
  static const char js[] =
      "const NAMES=['DATA (GP2)','KEYS panel (GP3)','KEYS ctrl (GP4)','CLK (GP5)','STB (GP6)','INJECT (GP7, output)'];"
      "function e(s){return String(s).replace(/[&<>\"']/g,c=>'&#'+c.charCodeAt(0)+';')}"
      "function verdict(p,w){if(p.pull_up<0)return p.level?'high (injecting?)':'low (idle, ok)';"
      "const fl=p.pull_up==1&&p.pull_down==0&&p.edges==0;"
      "if(fl)return '<b style=\"color:#c62828\">floating</b> – not driven';"
      "if(p.edges==0)return 'driven, static '+(p.level?'high':'low');"
      "const f=p.edges/2/(w/1e6);return 'driven, toggling ≈ '+(f>=1000?(f/1000).toFixed(1)+' kHz':f.toFixed(0)+' Hz')}"
      "function draw(d){const c=$('cv'),r=devicePixelRatio||1,W=c.clientWidth,H=c.clientHeight;c.width=W*r;c.height=H*r;"
      "const g=c.getContext('2d');g.scale(r,r);g.clearRect(0,0,W,H);const L=6,lh=H/L,x0=130;"
      "const dark=matchMedia('(prefers-color-scheme:dark)').matches;g.font='12px system-ui';"
      "const col=['#2e7d32','#ad1457','#6a1b9a','#1565c0','#00897b','#ef6c00'];"
      "let s=[];for(let i=0;i<d.wave.length;i+=2)for(let k=0;k<d.wave[i+1];k++)s.push(d.wave[i]);"
      "const n=s.length,sx=(W-x0-8)/n;"
      "for(let l=0;l<L;l++){const y=l*lh,hi=y+lh*0.2,lo=y+lh*0.8;g.fillStyle=dark?'#9aa3b2':'#6b7280';"
      "g.fillText(NAMES[l].replace(/ \(.*/,''),4,y+lh*0.55);g.strokeStyle=col[l];g.lineWidth=1.5;g.beginPath();"
      "for(let i=0;i<n;i++){const v=(s[i]>>l)&1,yy=v?hi:lo,x=x0+i*sx;if(i==0)g.moveTo(x,yy);else{"
      "const pv=(s[i-1]>>l)&1;if(pv!=v)g.lineTo(x,pv?hi:lo);g.lineTo(x,yy)}}g.stroke()}"
      "$('winfo').textContent=(d.triggered?'Starts '+d.wave_delay_us+' µs after a rising STB edge. ':'No STB edge within 30 ms: not triggered. ')+"
      "n+' samples in '+d.wave_us+' µs ('+(n/d.wave_us).toFixed(1)+' per µs).'}"
      "async function go(){$('go').disabled=true;$('msg').textContent='measuring…';"
      "try{const d=await(await fetch('/api/debug?wave='+$('wl').value+'&delay='+($('wd').value||0),{cache:'no-store'})).json();"
      "$('pins').innerHTML='<tr><td><b>Input</b></td><td><b>Level</b></td><td><b>Changes / 10 ms</b></td><td><b>Pull up / down</b></td><td><b>Verdict</b></td></tr>'+"
      "d.pins.map((p,i)=>'<tr><td>'+NAMES[i]+'</td><td>'+p.level+'</td><td>'+p.edges+'</td><td>'+(p.pull_up<0?'–':p.pull_up+' / '+p.pull_down)+"
      "'</td><td>'+verdict(p,d.window_us)+'</td></tr>').join('');"
      "const pc=d.pio_pc,where=pc<=2?'waiting for STB':pc<=5?'waiting for CLK edges':'sampling';"
      "$('cap').innerHTML=[['Frames',d.frames],['PIO words (8 clocks each)',d.words],['Resyncs (incomplete frames)',d.resyncs],"
      "['Words in the last incomplete frame',d.last_partial+' of 12'],['Last incomplete frame (raw)',d.partial.join(' ')||'–'],"
      "['RX stalls',d.rx_stalls],['Good frames in a row',d.streak],['Capture SM',where+' (pc '+pc+')'],"
      "['Sample rate (counting)',(d.samples/d.window_us).toFixed(1)+' per µs'],['Uptime',d.uptime+' s']]"
      ".map(r=>'<tr><td>'+r[0]+'</td><td>'+e(r[1])+'</td></tr>').join('');"
      "draw(d);$('msg').textContent=d.ok?'measured':'timeout (core 1 busy?)'}catch(x){$('msg').textContent='failed: '+x}"
      "$('go').disabled=false}"
      "$('go').onclick=go;setInterval(()=>{if($('auto').checked)go()},3000);go();";
  send_page(h, js);
}

static void handle_state() {
  if (!auth()) return;
  if (!g_spa) { server.send(503, "application/json", "{}"); return; }
  net::state_json(*g_spa, g_fps ? *g_fps : 0, json, sizeof json);
  server.send(200, "application/json", json);
}

// ---------------------------------------------------------------- saving
static bool flash_allowed(const char* back) {
  if (g_save_allowed && !g_save_allowed()) {
    page_message(503, "Busy", "A key press is being injected. Try again in a few seconds.", back);
    return false;
  }
  return true;
}

// length limit check with the field name; the firmware never cuts values off silently
static bool too_long(const String& v, size_t max, const char* label, const char* back) {
  if (v.length() <= max) return false;
  char m[160];
  snprintf(m, sizeof m, "%s is too long: %u characters, at most %u allowed. Nothing was saved.", label,
           (unsigned)v.length(), (unsigned)max);
  page_message(400, "Not saved", m, back);
  return true;
}
#define LIMIT(v, max, label) do { if (too_long(v, max, label, back)) return; } while (0)

static void take(char* dst, size_t n, const String& v) {
  strncpy(dst, v.c_str(), n - 1);
  dst[n - 1] = 0;
}

// identity of the retained MQTT entries; if it changes, remove them under the old one first
static bool identity_changed(const settings::Settings& o, const settings::Settings& s) {
  return strcmp(o.mqtt_base, s.mqtt_base) || strcmp(o.device_id, s.device_id) || strcmp(o.ha_prefix, s.ha_prefix) ||
         strcmp(o.mqtt_host, s.mqtt_host) || o.mqtt_port != s.mqtt_port;
}

static void store_and_reboot(const settings::Settings& s, const char* back, const char* text) {
  if (!flash_allowed(back)) return;
  if (identity_changed(settings::cfg, s)) net::retire_mqtt();  // otherwise HA shows duplicates
  if (!settings::save(s)) { page_message(500, "Error", "Writing flash failed.", back); return; }
  page_message(200, "Saved", text, back, true);
  reboot_at = millis() + 1500;  // let the response go out first
}

#define FAIL(msg) do { page_message(400, "Not saved", msg, back); return; } while (0)

static void save_network() {
  if (!auth()) return;
  const char* back = "/network";
  String net = server.arg("net"), ssid = server.arg("ssid"), wpass = server.arg("wpass"), host = server.arg("host");
  bool dhcp = server.hasArg("dhcp");
  uint8_t ip[4], mask[4], gw[4], dns[4];
  if (net != "wifi" && net != "lan") FAIL("Choose WiFi or LAN.");
  if (net == "wifi" && ssid.length() < 1) FAIL("WiFi needs a network name (SSID).");
  LIMIT(ssid, 32, "WiFi name (SSID)");
  LIMIT(wpass, 63, "WiFi password");
  if (wpass.length() > 0 && wpass.length() < 8) FAIL("WiFi password needs at least 8 characters.");
  if (!settings::valid_hostname(host.c_str())) FAIL("Hostname: 1-32 letters, digits or '-', not starting or ending with '-'.");
  if (!parse_ip(server.arg("ip"), ip, dhcp) || !parse_ip(server.arg("mask"), mask, dhcp) ||
      !parse_ip(server.arg("gw"), gw, dhcp) || !parse_ip(server.arg("dns"), dns, true))
    FAIL("Fixed address: IP, netmask and gateway must be valid addresses (e.g. 192.168.1.50).");
  settings::Settings s = settings::cfg;
  s.net_mode = net == "lan" ? NET_LAN : NET_WIFI;
  take(s.wifi_ssid, sizeof s.wifi_ssid, ssid);
  if (wpass.length()) take(s.wifi_pass, sizeof s.wifi_pass, wpass);
  take(s.hostname, sizeof s.hostname, host);
  s.dhcp = dhcp ? 1 : 0;
  memcpy(s.ip, ip, 4); memcpy(s.mask, mask, 4); memcpy(s.gw, gw, 4); memcpy(s.dns, dns, 4);
  if (!flash_allowed(back)) return;
  if (!settings::save(s)) { page_message(500, "Error", "Writing flash failed.", back); return; }
  // no meta refresh here: after the reboot the bridge may be on another network; the script below
  // waits until http://<hostname>.local answers and then opens it
  String url = String("http://") + s.hostname + ".local/";
  String h = head("", "Saved");
  h += "<div class='card'><h2>Saved, the bridge reboots</h2><p>It now connects to ";
  h += s.net_mode == NET_LAN ? String("the LAN") : "<b>" + esc(s.wifi_ssid) + "</b>";
  h += ".</p><p>Connect this device to the same network again. The bridge is then reachable at</p>"
       "<p style='font-size:20px;margin:12px 0'><a href='";
  h += url;
  h += "'>";
  h += esc(url.c_str());
  h += "</a></p><p class='mut' id='wait'>Waiting for the bridge…</p>"
       "<p class='mut'>If the name does not resolve on your network, look up the address in your router "
       "(hostname <code>";
  h += esc(s.hostname);
  h += "</code>).</p></div>";
  String js = "const U='" + url + "';let n=0;function tryit(){const i=new Image();"
              "i.onload=()=>{$('wait').textContent='Reachable, opening…';location.href=U};"
              "i.onerror=()=>{n++;$('wait').textContent='Waiting for the bridge… ('+n+')';setTimeout(tryit,3000)};"
              "i.src=U+'ping.gif?t='+Date.now()}setTimeout(tryit,8000);";
  send_page(h, js.c_str());
  reboot_at = millis() + 1500;
}

static void save_mqtt() {
  if (!auth()) return;
  const char* back = "/mqtt";
  String mhost = server.arg("mhost"), muser = server.arg("muser"), mpass = server.arg("mpass"), mbase = server.arg("mbase");
  long port = server.arg("mport").toInt();
  LIMIT(mhost, 63, "MQTT host");
  LIMIT(muser, 32, "MQTT user");
  LIMIT(mpass, 128, "MQTT password");
  LIMIT(mbase, 47, "Base topic");
  if (!plain_text(mhost) || !plain_text(muser)) FAIL("No quotes or backslashes in host or user.");
  if (port < 1 || port > 65535) FAIL("Port must be 1-65535.");
  if (!settings::valid_topic(mbase.c_str())) FAIL("Base topic: 1-47 characters, no spaces, '+', '#', no '/' at start or end.");
  settings::Settings s = settings::cfg;
  take(s.mqtt_host, sizeof s.mqtt_host, mhost);
  s.mqtt_port = (uint16_t)port;
  take(s.mqtt_user, sizeof s.mqtt_user, muser);
  if (mpass.length()) take(s.mqtt_pass, sizeof s.mqtt_pass, mpass);
  else if (server.hasArg("mpclr")) s.mqtt_pass[0] = 0;
  take(s.mqtt_base, sizeof s.mqtt_base, mbase);
  store_and_reboot(s, back, "MQTT settings saved. The bridge reboots.");
}

static void save_ha() {
  if (!auth()) return;
  const char* back = "/ha";
  String hpre = server.arg("hpre"), devid = server.arg("devid"), devname = server.arg("devname");
  LIMIT(hpre, 32, "Discovery prefix");
  LIMIT(devid, 32, "Device id");
  LIMIT(devname, 32, "Device name");
  if (!settings::valid_topic(hpre.c_str())) FAIL("Discovery prefix: 1-32 characters, no spaces, '+', '#', no '/' at start or end.");
  if (!settings::valid_id(devid.c_str())) FAIL("Device id: 1-32 characters a-z, 0-9, '_'.");
  if (devname.length() < 1 || devname.length() > 32 || !plain_text(devname))
    FAIL("Device name: 1-32 characters, no quotes or backslashes.");
  settings::Settings s = settings::cfg;
  s.ha_discovery = server.hasArg("disc") ? 1 : 0;
  take(s.ha_prefix, sizeof s.ha_prefix, hpre);
  take(s.device_id, sizeof s.device_id, devid);
  take(s.device_name, sizeof s.device_name, devname);
  store_and_reboot(s, back, "Home Assistant settings saved. The bridge reboots.");
}

static void handle_key_api() {
  if (!auth()) return;
  String n = server.arg("name");
  if (!g_command || sd::key_by_name(n.c_str()) < 0) {
    server.send(400, "application/json", "{\"ok\":false,\"detail\":\"unknown_key\"}");
    return;
  }
  g_command("key", n.c_str());  // result follows in /api/state (last_result) and on MQTT .../result
  server.send(200, "application/json", "{\"ok\":true}");
}

// target temperature and heat mode from the Control card: POST /api/cmd?sub=set_temp|mode&v=<value>
static void handle_cmd_api() {
  if (!auth()) return;
  String sub = server.arg("sub"), v = server.arg("v");
  if (!g_command || (sub != "set_temp" && sub != "mode" && sub != "clock" && sub != "sync") || !v.length() || v.length() > 20) {
    server.send(400, "application/json", "{\"ok\":false,\"detail\":\"bad_command\"}");
    return;
  }
  g_command(sub.c_str(), v.c_str());  // result follows in /api/state (last_result)
  server.send(200, "application/json", "{\"ok\":true}");
}

static void save_admin() {
  if (!auth()) return;
  const char* back = "/system";
  String p = server.arg("apass"), p2 = server.arg("apass2");
  LIMIT(p, 63, "Admin password");
  if (p.length() < 8) FAIL("The admin password needs at least 8 characters.");
  if (p != p2) FAIL("The two passwords differ.");
  if (!flash_allowed(back)) return;
  settings::Settings s = settings::cfg;
  take(s.admin_pass, sizeof s.admin_pass, p);
  if (!settings::save(s)) { page_message(500, "Error", "Writing flash failed.", back); return; }
  settings::cfg = s;  // no reboot needed; the setup access point uses it from the next start
  page_message(200, "Password changed", "Your browser asks for the new password on the next page.", back);
}

// backup: all settings as a JSON file (passwords included, see settings::to_json)
static void save_clock() {
  if (!auth()) return;
  const char* back = "/system";
  String ntp = server.arg("ntp");
  ntp.trim();
  if (!settings::valid_ntp(ntp.c_str())) FAIL("NTP server: a host name or address (letters, digits, '.', '-'), at most 63 characters.");
  if (!flash_allowed(back)) return;
  settings::Settings s = settings::cfg;
  bool srv_changed = strcmp(s.ntp_server, ntp.c_str()) != 0;
  take(s.ntp_server, sizeof s.ntp_server, ntp);
  bool on = server.hasArg("auto");
  s.clock_auto = on ? 1 : 0;
  int ah = -1, am = -1;
  if (sscanf(server.arg("atime").c_str(), "%d:%d", &ah, &am) != 2 || ah < 0 || ah > 23 || am < 0 || am > 59)
    FAIL("Daily sync time: HH:MM.");
  s.clock_auto_min = (uint16_t)(ah * 60 + am);
  if (!settings::save(s)) { page_message(500, "Error", "Writing flash failed.", back); return; }
  settings::cfg = s;   // no reboot needed
  if (srv_changed) clocksync::restart();
  if (g_command) g_command("clock_auto", on ? "ON" : "OFF");   // also starts a check when switched on
  page_message(200, "Saved", "Spa clock settings saved.", back);
}

static void handle_settings_get() {
  if (!auth()) return;
  static char buf[1400];
  size_t n = settings::to_json(settings::cfg, buf, sizeof buf);
  if (n >= sizeof buf) { server.send(500, "text/plain", "too long"); return; }
  server.sendHeader("Content-Disposition", String("attachment; filename=\"") + settings::cfg.hostname + "-settings.json\"");
  server.sendHeader("Cache-Control", "no-store");
  server.send(200, "application/json", buf);
}

// restore: body = the JSON file; checked field by field, then stored and rebooted
static void handle_settings_put() {
  if (!auth()) return;
  auto fail = [](int code, const char* msg) {
    String b = "{\"ok\":false,\"error\":\"";
    for (const char* p = msg; *p; p++) if (*p != '"' && *p != '\\') b += *p;
    server.send(code, "application/json", b + "\"}");
  };
  const String& body = server.arg("plain");
  if (body.length() < 2 || body.length() > 4096) { fail(400, "empty or too large (max 4 KB)"); return; }
  settings::Settings s;
  char err[96];
  if (!settings::from_json(body.c_str(), settings::cfg, s, err, sizeof err)) { fail(400, err); return; }
  if (g_save_allowed && !g_save_allowed()) { fail(503, "a key press is being injected, try again"); return; }
  if (identity_changed(settings::cfg, s)) net::retire_mqtt();
  if (!settings::save(s)) { fail(500, "writing flash failed"); return; }
  server.send(200, "application/json", "{\"ok\":true,\"reboot\":true}");
  reboot_at = millis() + 1500;
}

static void handle_reset() {
  if (!auth()) return;
  if (!flash_allowed("/system")) return;
  net::retire_mqtt();
  if (!settings::clear()) { page_message(500, "Error", "Writing flash failed.", "/system"); return; }
  page_message(200, "Reset", "Settings reset to the defaults. Rebooting; then the setup access point opens.", "/", true);
  reboot_at = millis() + 1500;
}

static void handle_reboot() {
  if (!auth()) return;
  page_message(200, "Reboot", "Rebooting.", "/", true);
  reboot_at = millis() + 1500;
}

void begin(const sd::SpaState* spa, const float* fps, SaveAllowed save_allowed) {
  // an installed update leaves firmware.bin behind (PicoOTA has copied it during this boot): free the space
  if (LittleFS.begin() && LittleFS.exists("firmware.bin")) LittleFS.remove("firmware.bin");
  g_spa = spa;
  g_fps = fps;
  g_save_allowed = save_allowed;
  server.on("/", HTTP_GET, handle_status);
  server.on("/network", HTTP_GET, handle_network);
  server.on("/mqtt", HTTP_GET, handle_mqtt);
  server.on("/ha", HTTP_GET, handle_ha);
  server.on("/control", HTTP_GET, handle_control);
  server.on("/system", HTTP_GET, handle_system);
  server.on("/debug", HTTP_GET, handle_debug);
  server.on("/api/debug", HTTP_GET, handle_debug_api);
  server.on("/api/state", HTTP_GET, handle_state);
  server.on("/api/scan", HTTP_GET, handle_scan);
  server.on("/ping.gif", HTTP_GET, handle_ping);
  server.on("/api/info", HTTP_GET, handle_info);
  server.on("/api/resolve", HTTP_GET, handle_resolve);
  server.on("/api/update", HTTP_POST, update_done, update_upload);
  server.on("/save/network", HTTP_POST, save_network);
  server.on("/save/mqtt", HTTP_POST, save_mqtt);
  server.on("/save/ha", HTTP_POST, save_ha);
  server.on("/api/key", HTTP_POST, handle_key_api);
  server.on("/api/cmd", HTTP_POST, handle_cmd_api);
  server.on("/save/admin", HTTP_POST, save_admin);
  server.on("/save/clock", HTTP_POST, save_clock);
  server.on("/api/settings", HTTP_GET, handle_settings_get);
  server.on("/api/settings", HTTP_POST, handle_settings_put);
  server.on("/reset", HTTP_POST, handle_reset);
  server.on("/reboot", HTTP_POST, handle_reboot);
  server.on("/a/app.css", HTTP_GET, []() {  // no login; ?v=<version> in the page busts the cache
    server.sendHeader("Cache-Control", "public, max-age=2592000, immutable");
    server.send_P(200, "text/css", kCss, sizeof kCss - 1);
  });
  server.on("/i/icons.svg", HTTP_GET, []() {  // no login: just pictures; ?v=<version> in the page busts the cache
    server.sendHeader("Cache-Control", "public, max-age=2592000, immutable");
    server.sendHeader("Content-Encoding", "gzip");
    server.send_P(200, "image/svg+xml", (const char*)icons::kSpriteGz, sizeof icons::kSpriteGz);
  });
  server.onNotFound([]() {
    if (net::setup_ap()) {  // captive portal checks (generate_204, hotspot-detect.html, connecttest.txt, ...)
      server.sendHeader("Location", String("http://") + net::ip_address() + "/network", true);
      server.sendHeader("Cache-Control", "no-store");
      server.send(302, "text/plain", "");
      return;
    }
    server.send(404, "text/plain", "not found");
  });
}

void loop() {
  if (!started) {
    if (!net::has_ip()) return;
    server.begin();  // listens on all interfaces (WiFi, AP, LAN)
    started = true;
  }
  server.handleClient();
  if (reboot_at && (int32_t)(millis() - reboot_at) >= 0) rp2040.reboot();
}

}  // namespace web
