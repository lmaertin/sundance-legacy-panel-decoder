#!/usr/bin/env python3
"""Interactive client for the Sundance 880 control panel protocol (old, pre-RS485).

Passive: only listens (logic analyzer), never sends anything.
Sources:  --file capture.sr   (replay)   or   --live  (sigrok-cli, tested with fx2lafw)
Needs:    Python 3.9+, numpy; for --live also sigrok-cli.

Examples
  python3 sundance_client.py --file recordings/12-00_8-00.zip
  python3 sundance_client.py --live --driver fx2lafw --rate 8m \
        --channels clk=D7,strobe=D6,data=D5,keys=D4
Channels (default, like a 1:1 plug): J7 pin 5 KEYS -> CH5 = D4, 6 DATA -> CH6 = D5,
                    7 STB -> CH7 = D6, 8 CLK -> CH8 = D7, 10 GND -> GND. Leave pins 1-4 free (12 V on 2/4).
Commands: guide, help
"""
import argparse, atexit, cmd, collections, configparser, json, os, re, subprocess
import sys, tempfile, threading, time, zipfile
import numpy as np

# ---------------------------------------------------------------- decoding
_CHARS = {'0': 'abcdef', '1': 'bc', '2': 'abdeg', '3': 'abcdg', '4': 'bcfg',
          '5': 'acdfg', '6': 'acdefg', '7': 'abc', '8': 'abcdefg', '9': 'abcdfg',
          'A': 'abcefg', 'b': 'cdefg', 'C': 'adef', 'c': 'deg', 'd': 'bcdeg',
          'E': 'adefg', 'F': 'aefg', 'H': 'bcefg', 'h': 'cefg', 'i': 'c',
          'J': 'bcde', 'L': 'def', 'n': 'ceg', 'o': 'cdeg', 'P': 'abefg',
          'r': 'eg', 't': 'defg', 'U': 'bcdef', 'u': 'cde', 'Y': 'bcdfg',
          '-': 'g', '_': 'd', ' ': ''}
# Glyph variants of this panel (measured): 7 with segment f (light_test.sr, live 27.0C)
_ALT = [('7', 'abcf')]
def _table():
    t = {}
    for ch, segs in list(_CHARS.items()) + _ALT:
        v = 0x7F
        for s in segs: v &= ~(1 << 'abcdefg'.index(s))
        t[v & 0x7F] = ch
    return t
_TABLE = _table()
_ROT = (3, 4, 5, 0, 1, 2, 6)

def rot7(x):
    out = x & 0x80
    for i, j in enumerate(_ROT):
        if (x >> j) & 1: out |= 1 << i
    return out

def _render(seq):
    s, ok = '', True
    for x in seq:
        c = _TABLE.get(x & 0x7F)
        if c is None: c, ok = '?', False
        s += c + ('' if x & 0x80 else '.')
    return s, ok

# Clock mode (measured with 12:00, 8:00, 12:45, 4:03): the dot after digit 4 (byte 6 bit 7)
# is always on then, never with temperatures -> render as a colon. The dot after
# digit 2 (byte 8 bit 7) means something unknown in this mode (AM lives in bytes 0-5).
def clock_text(b6, b7, b8, b9):
    if b6 & 0x80: return None                                # dot 4 off -> not a time
    d = [_TABLE.get(x & 0x7F) for x in (b9, b8, b7, b6)]
    if d[0] not in (' ', '1', '0') or not all(x and x.isdigit() for x in d[1:]): return None
    return '%s%s:%s%s' % tuple(d)

def decode_digits(b6, b7, b8, b9):
    n, nok = _render([b9, b8, b7, b6])
    r, rok = _render([rot7(b6), rot7(b7), rot7(b8), rot7(b9)])
    if nok or not rok: return clock_text(b6, b7, b8, b9) or n, False
    return r, True

def normalize(raw):
    inverted = sum(bin(b).count('1') for b in raw[:5]) < 20
    if not inverted: return list(raw), False
    n = [b ^ 0xFF for b in raw]
    n[5] = (n[5] & 0x9F) | (raw[5] & 0x60)
    return n, True

class Frame:
    __slots__ = ('t', 'keys', 'data', 'text', 'rotated', 'inverted')

def make_frame(t, kbits, dbits):
    f = Frame(); f.t = t
    f.keys = tuple(i for i in range(16) if kbits[i])
    raw = [int(''.join(map(str, dbits[16 + i:24 + i])), 2) for i in range(0, 80, 8)]
    f.data, f.inverted = normalize(raw)
    f.text, f.rotated = decode_digits(*f.data[6:10])
    return f

def bitval(data, byte, bit): return (data[byte] >> bit) & 1

# ---------------------------------------------------------------- sources
def load_sr(path):
    z = zipfile.ZipFile(path)
    cfg = configparser.ConfigParser(); cfg.read_string(z.read('metadata').decode())
    sec = cfg['device 1']
    v, u = sec.get('samplerate', '8 MHz').split()
    fs = float(v) * {'MHz': 1e6, 'kHz': 1e3, 'Hz': 1}[u]
    names = {}
    for k, val in sec.items():
        m = re.fullmatch(r'probe(\d+)', k)
        if m: names[val.strip().upper()] = int(m.group(1)) - 1
    chunks = sorted((n for n in z.namelist() if re.search(r'logic-1-\d+$', n)),
                    key=lambda n: int(n.rsplit('-', 1)[1]))
    return np.frombuffer(b''.join(z.read(n) for n in chunks), np.uint8), fs, names

class Extractor:
    """Chunk by chunk: raw samples -> frames (96 clocks between two strobe edges)."""
    def __init__(self, fs, bits):            # bits: dict clk/strobe/data/keys -> bit number
        self.fs, self.b = fs, bits
        self.buf, self.t0 = np.empty(0, np.uint8), 0
    def feed(self, chunk):
        buf = np.concatenate([self.buf, chunk]) if len(self.buf) else chunk
        b = self.b
        stb = (buf >> b['strobe']) & 1; clk = (buf >> b['clk']) & 1
        sr = np.flatnonzero((stb[1:] == 1) & (stb[:-1] == 0)) + 1
        out = []
        if len(sr) < 2:
            self.buf = buf[-4_000_000:]; return out
        cr = np.flatnonzero((clk[1:] == 1) & (clk[:-1] == 0)) + 1
        for a, e in zip(sr[:-1], sr[1:]):
            i0, i1 = np.searchsorted(cr, [a, e])
            idx = cr[i0:i1]
            if len(idx) != 96: continue
            k = ((buf[idx] >> b['keys']) & 1).tolist()
            d = ((buf[idx] >> b['data']) & 1).tolist()
            out.append(make_frame((self.t0 + a) / self.fs, k, d))
        cut = int(sr[-1]) - 1
        self.buf, self.t0 = buf[cut:], self.t0 + cut
        return out

class Hub:
    """Collects frames in a background thread; commands fetch them."""
    def __init__(self, live, cap=4000):
        self.live, self.cap = live, cap
        self.dq, self.cv, self.done, self.err = collections.deque(), threading.Condition(), False, None
        self.last = None
    def put(self, frames):
        with self.cv:
            for f in frames:
                while not self.live and len(self.dq) >= self.cap: self.cv.wait(0.05)
                self.dq.append(f)
                if self.live and len(self.dq) > self.cap: self.dq.popleft()
            self.cv.notify_all()
    def finish(self, err=None):
        with self.cv: self.done, self.err = True, err; self.cv.notify_all()
    def flush(self):
        if self.live:
            with self.cv: self.dq.clear()
    def get(self, timeout=5.0):
        end = time.time() + timeout
        with self.cv:
            while not self.dq:
                if self.done: return None
                if time.time() > end: return None
                self.cv.wait(0.1)
            f = self.dq.popleft(); self.cv.notify_all()
        self.last = f
        return f

def start_file(path, hub, chmap, realtime):
    s, fs, names = load_sr(path)
    bits = {}
    for role, ch in chmap.items():
        if ch.upper() not in names: raise SystemExit('Channel %s not in %s (available: %s)' % (ch, path, sorted(names)))
        bits[role] = names[ch.upper()]
    def run():
        ex = Extractor(fs, bits); step = int(fs // 4)
        for i in range(0, len(s), step):
            frames = ex.feed(s[i:i + step])
            if realtime and frames: time.sleep(0.25 / realtime)
            hub.put(frames)
        hub.finish()
    threading.Thread(target=run, daemon=True).start()

def start_live(driver, rate, chmap, hub):
    # The bit position in '-O binary' depends on the driver (measured 2026-12-06, sigrok-cli 0.7.2):
    # demo packs only the enabled channels (D7 alone -> bit 0), file input keeps the original
    # position (D7 -> bit 7). With D0..D7 enabled, bit = channel number in both cases.
    nums = {role: int(re.sub(r'\D', '', ch)) for role, ch in chmap.items()}
    if max(nums.values()) > 7:
        raise SystemExit('--live supports only D0..D7 (1 byte per sample)')
    chans = ['D%d' % i for i in range(8)]
    bits = nums
    mult = {'k': 1e3, 'm': 1e6}.get(rate[-1].lower(), 1)
    fs = float(rate.rstrip('kKmM')) * mult
    cmd_ = ['sigrok-cli', '-d', driver, '--config', 'samplerate=%s' % rate,
            '--channels', ','.join(chans), '--continuous', '-O', 'binary']
    def run():
        try:
            err = tempfile.TemporaryFile()
            # stdin: own open pipe. sigrok-cli --continuous stops at any key press on stdin
            # ("Press any key to stop acquisition") - otherwise the first command typed in the
            # client would end the capture. When the client exits, the pipe closes -> sigrok-cli stops.
            # start_new_session: own process group, so Ctrl-C in the terminal (which in the client
            # only aborts the current command) does not also kill sigrok-cli via SIGINT.
            p = subprocess.Popen(cmd_, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                                 start_new_session=True)
            atexit.register(lambda: p.poll() is None and p.terminate())
            ex, total = Extractor(fs, bits), 0
            while True:
                data = p.stdout.read(1 << 18)
                if not data: break
                total += len(data)
                hub.put(ex.feed(np.frombuffer(data, np.uint8)))
            rc = p.wait(); err.seek(0)
            text = err.read().decode(errors='replace').strip()
            # sigrok-cli 0.7.2 exits silently when no device is found
            msg = 'sigrok-cli exited (return code %s, %d bytes read)' % (rc, total)
            if text: msg += ': ' + text.splitlines()[-1]
            elif total == 0: msg += ' - no device? Check with: sigrok-cli -d %s --scan' % driver
            if total: msg += ' - quit the client and start it again'
            print('\n[live] ' + msg, file=sys.stderr)
            hub.finish(msg)
        except Exception as e: hub.finish(str(e))
    threading.Thread(target=run, daemon=True).start()
    return ' '.join(cmd_)

# ---------------------------------------------------------------- profile
class Profile:
    """keys: position -> name ; symbols: name -> {bits: [[byte, bit, on], ...]}"""
    def __init__(self): self.keys, self.symbols = {}, {}
    def to_json(self):
        return json.dumps({'keys': {str(k): v for k, v in self.keys.items()}, 'symbols': self.symbols},
                          indent=2, ensure_ascii=False)
    def from_json(self, s):
        d = json.loads(s)
        self.keys = {int(k): v for k, v in d.get('keys', {}).items()}
        self.symbols = d.get('symbols', d.get('bits', {}))      # 'bits' = old profiles

# ---------------------------------------------------------------- known names
# Names and hints from sundance-capture-cockpit (capture_webui/static/app.js) and the owner's manual.
# Deliberately NO positions/bits copied: those only come from measurement (learnkey/learnsymbol).
# Format: name -> (label, hint)
KNOWN_KEYS = {
    'select':    ('Select', 'steps through the filter-cycle programming'),
    'cycle':     ('Cycle', 'opens the filter-cycle programming'),
    'mode':      ('Mode', 'toggles Standard/Economy'),
    'display':   ('Display', 'shows the time'),
    'warmer':    ('Warmer', 'shows/raises the set temperature'),
    'cooler':    ('Cooler', 'shows/lowers the set temperature'),
    'light':     ('Light', 'light high/medium/low/off. NOTE: goes over the 2nd cable '
                           '(LED controller), not over this bus - never detected here'),
    'lightmode': ('Light mode', 'selects one of 4 colour modes. NOTE: 2nd cable like Light'),
    'blower':    ('Blower', 'air blower on/off'),
    'jets1':     ('Jets 1', 'pump 1'),
    'jets2':     ('Jets 2', 'pump 2'),
    'invert':    ('Invert display', 'rotates the 4-digit display by 180 degrees'),
}
# Not included: cycle_num (7-segment digit) and the decimal points and colon (float_23/34,
# clock_delimiter): they live in the digit bytes 6-9 and are handled by the display decoding.
KNOWN_SYMBOLS = {   # hints from the 880 series owner's manual (docs/learning_programs.md)
    'lock':            ('Lock', 'OFF = normal; ON = display, mode, warmer within 5 s (padlock). '
                                'Unlock: display, mode, cooler'),
    'heater':          ('Heater', 'set temperature above water temperature with warmer = ON, '
                                  'below = OFF; the controller may react with a delay'),
    'sanitizer':       ('Sanitizer', 'has its own schedule, cannot be switched directly -> watchbits'),
    'cycle_set':       ('Adjust filter cycle', 'OFF = normal; ON = cycle once (Standard mode, ADJUST Circ). '
                                               'Leave with display'),
    'cycle_running':   ('Filter cycle running', 'only during a filter cycle, cannot be switched directly -> watchbits'),
    'clock':           ('Filter cycle start time', 'OFF = cycle once; ON = then select once (start time). '
                                                   'Do not press warmer/cooler, leave with display'),
    'duration':        ('Filter cycle duration', 'OFF = cycle once; ON = then select twice (duration). '
                                                 'Do not press warmer/cooler, leave with display'),
    'set_temp':        ('Set temperature', 'pressing warmer or cooler once shows the set temperature'),
    'set_time':        ('Set time', 'OFF = display once (time); ON = display, mode, display '
                                    'within 5 s, then press Enter at once (falls back after 5 s)'),
    'filter':          ('Filter reminder', 'force ON: cycle 2x (FIL), select, note old value, cooler to 0, '
                                           'display. Restore the value afterwards (or: wizard filter)'),
    'am':              ('AM', 'better with watchbits: display, mode, display (hour), warmer to 12 PM and back; '
                              'bits going off at 11->12 = AM'),
    'pm':              ('PM', 'like am: bits going on at 11->12 in the hour setting = PM'),
    'mode_standard':   ('Standard mode', 'OFF = mode until STANDARD disappears (Economy); ON = mode once (STANDARD)'),
    'celsius':         ('Degrees C', 'OFF = display once (time view); ON = temperature view'),
    'blower':          ('Blower', 'blower key'),
    'pump1':           ('Jets 1', 'jets1 key'),
    'pump2':           ('Jets 2', 'jets2 key'),
}

WIZARD_INTRO = """
Guided learning program (key sequences from the owner's manual, docs/learning_programs.md)

How it works:
  - The program announces every key (>>> Press now: ...) and detects your press on the KEYS signal.
  - Press only the announced keys. A wrong key aborts the part and tells you what to do.
  - Measuring is automatic; you only press keys and confirm results with Enter at the end.
  - Nothing is changed permanently: mode and menus are restored at once, the panel is unlocked
    again. The hour is only changed if you agree to the AM/PM part, and restored immediately.
  - At the end the program checks mode, lock and set temperature.
  - Do not start at 12:00 (the daily purge cycle switches pumps).
Parts: mode (Standard mode), filtermenu (cycle_set, START, duration), clock (set_time, AM/PM), lock;
filter only when named (changes the filter reminder briefly).
Takes about 3-5 minutes. Ctrl-C aborts.
"""

GUIDE = """
How to teach the client your panel (everything read-only, nothing is sent):

  Terms
    key     = one of the 16 key slots at the start of a frame. While pressed, exactly
              one of them is set; the client remembers: slot (position) -> name.
    symbol  = a display element on the LCD (heater, lock, jets ...). Each is one
              or more bits in the display bytes; the client remembers: name -> byte/bit.

  1. Keys:     learnkey   (without a name -> pick list, or e.g. "learnkey jets1")
               Press the key twice briefly. Both presses must give the same
               position, then it is saved.
  2. Symbols:  learnsymbol (without a name -> pick list, or e.g. "learnsymbol heater")
               First make the symbol OFF + Enter (2 s measurement), then ON + Enter.
               The client looks for the ONE bit that changes. If something else
               changed between the measurements, please repeat.
     Or:       wizard     guided program for most LCD symbols (announces every key).
  3. Check:    keys / symbols show what was learned, watch shows live what happens.
               watchbits shows every single bit that flips - helpful when
               learnsymbol reports several bits (e.g. a symbol made of 2 segments).

  Tips
    - Tab completes commands and names. Your own names are allowed.
    - Ctrl-C aborts any learning step without saving.
    - Results are saved immediately to the profile file (%s).
    - With --file (replay) there is no real OFF/ON: the next key presses or two
      consecutive 2 s sections are used.
"""

def _first_arg(text, line, begidx, names):
    if len(line[:begidx].split()) != 1: return []          # first argument only
    return sorted(n for n in names if n.startswith(text))

def _bytebit(i): return i // 8, 7 - i % 8                   # column in the 80-bit window -> (byte, bit)
def _col(byte, bit): return byte * 8 + 7 - bit

def sym_bits(d):
    """Bits of a symbol as [(byte, bit, on)]. New: {'bits': [...]}, old: {'byte','bit','on'}."""
    return [tuple(x) for x in d['bits']] if 'bits' in d else [(d['byte'], d['bit'], d['on'])]
def sym_desc(d):
    return ' + '.join('byte %d bit %d (ON=%d)' % x for x in sym_bits(d))
def sym_on(data, d):                                         # all bits in the ON state?
    return all(bitval(data, b, i) == on for b, i, on in sym_bits(d))

# German part names of the guided program (older docs/notes) -> English
_PART_ALIASES = {'modus': 'mode', 'filtermenue': 'filtermenu', 'uhrzeit': 'clock', 'sperre': 'lock'}

# ---------------------------------------------------------------- shell
class Shell(cmd.Cmd):
    intro = ('Sundance client. Read-only, nothing is sent.\n'
             '"guide" explains learning, "wizard" runs the guided program, "help" lists all commands, Tab completes.')
    prompt = 'sundance> '
    def __init__(self, hub, profile, pfile):
        super().__init__(); self.hub, self.p, self.pfile = hub, profile, pfile
    def preloop(self):
        try:
            import readline
            if 'libedit' in (readline.__doc__ or ''):      # macOS Python: Tab needs its own binding
                readline.parse_and_bind('bind ^I rl_complete')
            readline.set_completer_delims(' \t\n')
        except ImportError: pass
    def emptyline(self): pass                               # Enter does not repeat the last command
    def default(self, line):
        print('Unknown command: %s  ("help" lists all commands; learnkey/learnsymbol offer pick lists)' % line)

    # -- completion
    def complete_learnkey(self, text, line, b, e):
        return _first_arg(text, line, b, set(KNOWN_KEYS) | set(self.p.keys.values()))
    def complete_learnsymbol(self, text, line, b, e):
        return _first_arg(text, line, b, set(KNOWN_SYMBOLS) | set(self.p.symbols))
    def complete_wizard(self, text, line, b, e):
        return sorted(n for n in ('mode', 'filtermenu', 'clock', 'lock', 'filter') if n.startswith(text))
    def _complete_json(self, text, line, b, e):
        d, base = os.path.split(text)
        try: entries = os.listdir(d or '.')
        except OSError: return []
        out = []
        for n in entries:
            p = os.path.join(d, n)
            if n.startswith(base) and (n.endswith('.json') or os.path.isdir(p)):
                out.append(p + ('/' if os.path.isdir(p) else ''))
        return sorted(out)
    complete_save = complete_load = _complete_json

    # -- helpers
    def _save(self):
        with open(self.pfile, 'w', encoding='utf-8') as f: f.write(self.p.to_json())
    def _next(self, timeout=5.0):
        f = self.hub.get(timeout)
        if f is None:
            print('No more frames (%s).' % (self.hub.err or 'end of recording, or check channels/wiring'))
        return f
    def _kname(self, pos): return self.p.keys.get(pos, 'pos%d' % pos)
    def _window(self, n=250):                               # 250 frames = approx. 2 s
        rows = []
        while len(rows) < n:
            f = self._next()
            if f is None: break
            rows.append([bitval(f.data, *_bytebit(i)) for i in range(80)])
        return np.array(rows, float) if rows else None
    @staticmethod
    def _ask(prompt):
        try: return input(prompt).strip()
        except (KeyboardInterrupt, EOFError): print(); return None
    @staticmethod
    def _yes(r): return (r or '').lower() in ('y', 'yes', 'j', 'ja')
    def _symbol_at(self, byte, bit):
        for n, d in self.p.symbols.items():
            if any(b == byte and i == bit for b, i, _ in sym_bits(d)): return n
        return None
    def _choose(self, known, learned, what):
        """Pick list; returns a name or None."""
        names = list(known) + [n for n in learned if n not in known]
        print('%s? (number, name or a new name of your own; Enter = cancel)' % what)
        for i, n in enumerate(names, 1):
            label = known[n][0] if n in known else '(own name)'
            state = learned.get(n)
            print('  %2d  %-16s %-24s %s' % (i, n, label, ('learned: ' + state) if state else '-'))
        a = self._ask('Choice: ')
        if not a: return None
        if a.isdigit():
            i = int(a)
            if 1 <= i <= len(names): return names[i - 1]
            print('Not a valid number.'); return None
        if ' ' in a: print('Please use names without spaces.'); return None
        return a
    def _file_note(self):
        if not self.hub.live:
            print('(Playing back a recording: the next matching section is used.)')

    # -- commands
    def do_guide(self, a):
        """guide – step-by-step explanation of how to learn keys and symbols"""
        print(GUIDE % self.pfile)

    def do_status(self, a):
        """status – current display, pressed keys and state of the learned symbols"""
        self.hub.flush(); f = self._next()
        if not f: return
        text = f.text                                  # dot missing in about 20 % of frames -> pick from 10 frames
        for _ in range(10):
            g = self._next()
            if g is None: break
            if g.text.replace('.', '') == text.replace('.', '') and g.text.count('.') > text.count('.'): text = g.text
        print('Display: %s%s | bytes: %s' % (text, ' (rotated)' if f.rotated else '', ' '.join('%02X' % b for b in f.data)))
        print('Keys pressed:', ', '.join(self._kname(k) for k in f.keys) or '-')
        if self.p.symbols:
            w = self._window(25)
            for n, d in self.p.symbols.items():
                if w is None: on = 0
                else: on = np.all([w[:, _col(b, i)] == v for b, i, v in sym_bits(d)], axis=0).mean()
                print('  %-16s %s' % (n, 'ON' if on > .8 else 'OFF' if on < .2 else 'blinking'))

    def do_watch(self, a):
        """watch [seconds] – follow keys, display and learned symbols live (default 30 s, Ctrl-C stops)"""
        dur = float(a) if a.strip() else 30.0
        self.hub.flush(); t_end = None; last_text = None; last_keys = (); st = {}
        try:
            while True:
                f = self._next()
                if f is None: break
                t_end = t_end or f.t + dur
                if f.t > t_end: break
                if f.keys != last_keys:
                    for k in set(f.keys) - set(last_keys): print('%8.3fs  key     %s pressed' % (f.t, self._kname(k)))
                    for k in set(last_keys) - set(f.keys): print('%8.3fs  key     %s released' % (f.t, self._kname(k)))
                    last_keys = f.keys
                # The decimal point is missing in about 20 % of frames (measured 2026-12-12, independent of
                # polarity): compare without dots, print the variant with the most dots out of 4 frames.
                sig = f.text.replace('.', '')
                if sig != last_text:
                    if getattr(self, '_cand', None) == sig:
                        self._cand_t.append(f.text)
                        if len(self._cand_t) >= 4:
                            best = max(self._cand_t, key=lambda x: x.count('.'))
                            print('%8.3fs  display %s%s' % (f.t, best, ' (rotated)' if f.rotated else ''))
                            last_text = sig
                    else:
                        self._cand, self._cand_t = sig, [f.text]
                for n, d in self.p.symbols.items():
                    v = sym_on(f.data, d)
                    h = st.setdefault(n, collections.deque(maxlen=12)); h.append(v)
                    if len(h) == 12:
                        s = 'ON' if sum(h) >= 11 else 'OFF' if sum(h) <= 1 else None
                        if s and st.get(n + '#') != s:
                            if st.get(n + '#') is not None: print('%8.3fs  symbol  %-10s %s' % (f.t, n, s))
                            st[n + '#'] = s
        except KeyboardInterrupt: print()

    def do_learnkey(self, a):
        """learnkey [NAME] [presses=2] – learn a key, guided.

    Without NAME a pick list of the known keys appears.
    Then press the key twice briefly (release each time). If both presses
    give the same position, "position -> NAME" is saved to the profile.
    Ctrl-C aborts. Example: learnkey jets1"""
        parts = a.split()
        learned = {v: 'position %d' % k for k, v in self.p.keys.items()}
        name = parts[0] if parts else self._choose(KNOWN_KEYS, learned, 'Which key')
        if not name: return
        try: n = int(parts[1]) if len(parts) > 1 else 2
        except ValueError: print('The count must be a number.'); return
        label, tip = KNOWN_KEYS.get(name, (name, ''))
        print('\nLearning key: %s (%s)%s' % (name, label, (' - ' + tip) if tip else ''))
        if name in learned: print('Currently: %s. Will be replaced on success.' % learned[name])
        print('  1. Do not touch any other key.')
        print('  2. Press "%s" %d x briefly, releasing each time (time limit 60 s, Ctrl-C = cancel).' % (label, n))
        self._file_note()
        self.hub.flush(); found = []; t_limit = None; prev = ()
        try:
            while len(found) < n:
                f = self._next(8.0)
                if f is None: print('Cancelled, nothing saved.'); return
                t_limit = t_limit or f.t + 60
                if f.t > t_limit: print('Time limit exceeded, nothing saved.'); return
                if f.keys and not prev:
                    if len(f.keys) != 1:
                        print('     several keys at once (positions %s) - ignored, please press only one' % (f.keys,))
                    else:
                        found.append(f.keys[0])
                        other = self.p.keys.get(f.keys[0])
                        print('     press %d/%d detected: position %d%s' % (len(found), n, f.keys[0],
                              ' (currently "%s")' % other if other and other != name else ''))
                prev = f.keys
        except KeyboardInterrupt: print('\nCancelled, nothing saved.'); return
        if len(set(found)) != 1:
            print('The presses gave different positions %s - nothing saved. Please repeat.' % found)
            return
        pos = found[0]
        old = self.p.keys.get(pos)
        if old and old != name:
            r = self._ask('Position %d is currently called "%s". Replace with "%s"? [y/N] ' % (pos, old, name))
            if not self._yes(r): print('Nothing saved.'); return
        for k in [k for k, v in self.p.keys.items() if v == name]: del self.p.keys[k]
        self.p.keys[pos] = name; self._save()
        print('Saved: position %d = %s. (%d of %d known keys learned)'
              % (pos, name, len(set(self.p.keys.values()) & set(KNOWN_KEYS)), len(KNOWN_KEYS)))

    def do_learnsymbol(self, a):
        """learnsymbol [NAME] – learn an LCD symbol/LED, guided.

    Without NAME a pick list of the known symbols appears.
    Step 1: make the symbol OFF, Enter -> 2 s measurement.
    Step 2: make the symbol ON, Enter  -> 2 s measurement.
    The client looks for the one bit that changes between both measurements
    (digit bytes 6-9 incl. dots/colon are ignored, symbols already learned
    are excluded).
    Ctrl-C aborts. Example: learnsymbol heater"""
        learned = {n: sym_desc(d) for n, d in self.p.symbols.items()}
        name = a.split()[0] if a.split() else self._choose(KNOWN_SYMBOLS, learned, 'Which symbol')
        if not name: return
        label, tip = KNOWN_SYMBOLS.get(name, (name, ''))
        print('\nLearning symbol: %s (%s)' % (name, label))
        if tip: print('Hint (from the manual, not measured): ' + tip)
        if name in learned: print('Currently: %s. Will be replaced on success.' % learned[name])
        self._file_note()
        while True:
            if self._ask('\n  Step 1/2: make sure "%s" is OFF (change as little else as possible).\n'
                         '  Enter = measure 2 s, Ctrl-C = cancel ' % label) is None: return
            self.hub.flush(); A = self._window(); print('     measured (OFF).')
            if self._ask('  Step 2/2: now switch "%s" ON and wait until it is visible.\n'
                         '  Enter = measure 2 s, Ctrl-C = cancel ' % label) is None: return
            self.hub.flush(); B = self._window(); print('     measured (ON).')
            if A is None or B is None or min(len(A), len(B)) < 200:
                print('Too few frames (end of recording or no connection), nothing saved.'); return
            res = self._evaluate(name, A, B)
            if res == 'again': continue                     # user chose [r]epeat
            if res == 'retry':
                if self._yes(self._ask('Repeat? [Y/n] ') or 'y'): continue
                print('Nothing saved.'); return
            if res is None: return
            self.p.symbols[name] = {'bits': [list(x) for x in res]}; self._save()
            print('Saved: %s = %s. (%d of %d known symbols learned)'
                  % (name, sym_desc(self.p.symbols[name]), len(set(self.p.symbols) & set(KNOWN_SYMBOLS)), len(KNOWN_SYMBOLS)))
            return

    def _evaluate(self, name, A, B):
        """Compares the OFF/ON measurements. Returns [(byte, bit, on), ...], 'retry' (ask), 'again' or None."""
        ma, mb = A.mean(0), B.mean(0); cands, known, blink = [], [], []
        for i in range(80):
            byte, bit = _bytebit(i)
            if byte >= 6: continue                          # hide digit bytes incl. dots/colon
            stable_a = ma[i] < .1 or ma[i] > .9
            if stable_a and ((ma[i] < .1 and mb[i] > .9) or (ma[i] > .9 and mb[i] < .1)):
                other = self._symbol_at(byte, bit)
                (known if other and other != name else cands).append((byte, bit, int(mb[i] > .5), other))
            elif stable_a and .2 < mb[i] < .8:
                blink.append((byte, bit))
        for byte, bit, on, other in known:
            print('     byte %d bit %d changed too - that is "%s" (already learned, ignored)' % (byte, bit, other))
        if len(cands) == 1:
            byte, bit, on, _ = cands[0]
            print('     Unambiguous: exactly one bit changed -> byte %d, bit %d.' % (byte, bit))
            r = self._ask('Save as "%s"? [Y/n] ' % name)
            if r is None or r.lower() in ('n', 'no', 'nein'): print('Nothing saved.'); return None
            return [(byte, bit, on)]
        if not cands:
            print('     No bit changed clearly.')
            if blink: print('     These bits flicker in the ON state (blinking symbol?): %s'
                            % ', '.join('byte %d bit %d' % x for x in blink))
            print('     Possible reasons: symbol was already ON, blinks, or did not change.')
            return 'retry'
        print('     %d bits changed:' % len(cands))
        for byte, bit, on, _ in cands: print('       byte %d bit %d  (ON at %d)' % (byte, bit, on))
        print('     Possible: (a) something else changed too, or (b) "%s" consists' % name)
        print('     of several bits (e.g. two LCD segments, a level, a key LED).')
        print('     If ONLY "%s" visibly changed on the panel and a repeat gives the same' % name)
        print('     bits again, (b) is likely. "watchbits" shows the sequence in more detail.')
        r = self._ask('[r]epeat, save [a]ll %d bits together as "%s", [n] cancel? [R/a/n] '
                      % (len(cands), name))
        if r is None or r.lower() in ('n', 'no', 'nein'): print('Nothing saved.'); return None
        if r.lower() == 'a': return [(b, i, on) for b, i, on, _ in cands]
        return 'again'

    def do_watchbits(self, a):
        """watchbits [seconds] – every change of single display bits live (default 60 s, Ctrl-C stops).

    Shows with a time stamp every key press and every symbol bit (bytes 0-5,
    without the digit bytes 6-9) that changes stably from 0 to 1 or 1 to 0.
    Flickering bits are not reported. Shows e.g. whether Jets 1 flips two bits
    at once, or one only on the second press (level)."""
        dur = float(a) if a.strip() else 60.0
        cols = [i for i in range(80) if _bytebit(i)[0] < 6]   # hide digit bytes 6-9 incl. dots
        hist = {i: collections.deque(maxlen=12) for i in cols}; stable = {}
        self.hub.flush(); t_end = None; last_keys = ()
        print('Watching %d symbol bits (bytes 0-5, digits and dots hidden). Press keys now ...' % len(cols))
        try:
            while True:
                f = self._next()
                if f is None: break
                t_end = t_end or f.t + dur
                if f.t > t_end: break
                if f.keys != last_keys:
                    for k in set(f.keys) - set(last_keys): print('%8.3fs  key %s pressed' % (f.t, self._kname(k)))
                    last_keys = f.keys
                for i in cols:
                    byte, bit = _bytebit(i); h = hist[i]; h.append(bitval(f.data, byte, bit))
                    if len(h) < 12: continue
                    v = 1 if sum(h) >= 11 else 0 if sum(h) <= 1 else None
                    if v is None or stable.get(i) == v: continue
                    if i in stable:
                        n = self._symbol_at(byte, bit)
                        print('%8.3fs     byte %d bit %d  %d -> %d%s' % (f.t, byte, bit, 1 - v, v,
                              ('   (%s)' % n) if n else ''))
                    stable[i] = v
        except KeyboardInterrupt: print()

    # ------------------------------------------------------------ guided learning program
    # Key sequences from the 880 series owner's manual (docs/learning_programs.md). Changes nothing
    # permanently: every step is undone; at the end mode, lock and set temperature are checked.
    _FIX = {   # what a wrong key press may have changed and how to undo it
        'mode':    'MODE may have toggled Standard/Economy -> checked at the end',
        'warmer':  'WARMER may have raised the set temperature (or start time/duration in a menu) -> checked at the end',
        'cooler':  'COOLER may have lowered the set temperature (or start time/duration in a menu) -> checked at the end',
        'select':  'SELECT outside a menu starts the circulation pump manually (harmless, keeps running normally)',
        'jets1':   'Jets 1 switched on -> press JETS 1 again',
        'jets2':   'Jets 2 switched on -> press JETS 2 again',
        'blower':  'Blower switched on -> press BLOWER again',
        'invert':  'Display rotated -> press INVERT again',
    }

    @staticmethod
    def _is_temp(text): return bool(re.search(r'\d[CF]$', (text or '').replace('.', '').strip()))

    def _lp_frame(self, f):
        """Observes every frame: remembers displayed set temperatures."""
        st = self.p.symbols.get('set_temp')
        if f is not None and st and sym_on(f.data, st) and self._is_temp(f.text):
            self._lp_setpoints.add(f.text.replace('.', '').strip())

    def _lp_next(self, timeout=5.0):
        f = self._next(timeout); self._lp_frame(f); return f

    def _lp_press(self, seq, hint='', timeout=60):
        """Announces the keys and waits until exactly these were pressed in order."""
        print('\n  >>> Press now: %s%s' % ('  then  '.join(s.upper() for s in seq), ('\n      (' + hint + ')') if hint else ''))
        want = list(seq); self.hub.flush(); last = None; t0 = None
        while want:
            f = self._lp_next(timeout)
            if f is None: return False
            t0 = f.t if t0 is None else t0
            if f.t - t0 > timeout: print('  Time is up (%d s), program aborted.' % timeout); return False
            if last is None: last = f.keys; continue          # do not count a key held at the start
            for k in [k for k in f.keys if k not in last]:
                n = self._kname(k); self._lp_log.append(n)
                if n == want[0]:
                    want.pop(0); print('      %s detected' % n.upper())
                else:
                    print('  !!! %s pressed, expected %s.' % (n.upper(), want[0].upper()))
                    if n in self._FIX: print('      ' + self._FIX[n])
                    return False
            last = f.keys
        return True

    def _lp_measure(self, settle=0.8, n=110, fresh=False):
        """Waits settle seconds, then measures n frames (approx. n*8 ms). Returns (window, display text).
        fresh=True discards old frames first (needed after asking the user something)."""
        if fresh: self.hub.flush()
        f = self._lp_next()
        if f is None: return None, ''
        t = f.t
        while f is not None and f.t < t + settle: f = self._lp_next()
        rows, text = [], ''
        while len(rows) < n:
            f = self._lp_next()
            if f is None: return None, ''
            rows.append([bitval(f.data, *_bytebit(i)) for i in range(80)]); text = f.text
        return np.array(rows, float), text

    def _lp_state(self, W, name):
        d = self.p.symbols.get(name)
        if d is None or W is None: return None
        on = np.all([W[:, _col(b, i)] == v for b, i, v in sym_bits(d)], axis=0).mean()
        return True if on > .8 else False if on < .2 else None

    def _lp_wait_temp(self, timeout=20):
        """Waits until the water temperature is shown again (discards old frames first)."""
        self.hub.flush(); end = None
        while True:
            f = self._lp_next()
            if f is None: return False
            end = end or f.t + timeout
            if self._is_temp(f.text): return True
            if f.t > end: return False

    @staticmethod
    def _flips(A, B):
        """Bits (bytes 0-5) that change from stable in A to stable in B: [(byte, bit, value_in_B)]."""
        ma, mb = A.mean(0), B.mean(0); out = []
        for i in range(80):
            byte, bit = _bytebit(i)
            if byte >= 6: continue
            if (ma[i] < .1 and mb[i] > .9) or (ma[i] > .9 and mb[i] < .1): out.append((byte, bit, int(mb[i] > .5)))
        return out

    def _lp_save(self, name, bits):
        if not bits: print('  %s: nothing found unambiguously, not saved.' % name); return
        desc = ' + '.join('byte %d bit %d (ON=%d)' % x for x in bits)
        r = self._ask('  Save %s = %s? [Y/n] ' % (name, desc))
        if r is None or r.lower() in ('n', 'no', 'nein'): print('  not saved.'); return
        self.p.symbols[name] = {'bits': [list(x) for x in bits]}; self._save(); print('  saved.')

    def _lp_eval(self, name, A, B):
        if A is None or B is None: print('  %s: measurement missing, skipped.' % name); return
        print('\n  Evaluation %s:' % name)
        res = self._evaluate(name, A, B)
        if res in ('again', 'retry', None):
            if res != None: print('  %s not unambiguous, not saved (later on its own with learnsymbol).' % name)
            return
        self.p.symbols[name] = {'bits': [list(x) for x in res]}; self._save(); print('  saved.')

    def do_wizard(self, a):
        """wizard [parts] – guided learning of the LCD symbols following the owner's manual.

    Announces every key press, checks it on the KEYS signal and measures by itself.
    Changes nothing permanently: mode, menus, lock and (optionally) the hour are
    restored at once; at the end mode, lock and set temperature are checked.
    Parts: mode, filtermenu, clock, lock (default: all), filter (only when named; changes the
    filter reminder briefly and sets it back). Example: wizard lock"""
        if not self.hub.live: print('Only useful live (--live).'); return
        need = ('select', 'cycle', 'mode', 'display', 'warmer', 'cooler')
        missing = [k for k in need if k not in self.p.keys.values()]
        if missing: print('Learn these keys first: ' + ', '.join(missing)); return
        parts = [_PART_ALIASES.get(x, x) for x in a.split()] or ['mode', 'filtermenu', 'clock', 'lock']
        self._lp_log, self._lp_setpoints = [], set()
        print(WIZARD_INTRO)
        if self._ask('Enter = start, Ctrl-C = cancel ') is None: return
        self.hub.flush()
        if not self._lp_wait_temp(5):
            print('The display is not showing the water temperature right now (or no frames). Please wait\n'
                  'for the normal display and start again.'); return
        N0, _ = self._lp_measure(0.3)
        std0 = self._lp_state(N0, 'mode_standard')
        if std0 is not None:
            print('\nMode according to the bus: %s' % ('Standard' if std0 else 'Economy'))
        else:
            r = self._ask('\nIs "STANDARD" shown on the display right now? [y/n] ')
            if r is None: return
            std0 = self._yes(r)
        try:
            if 'mode' in parts: self._lp_mode(N0, std0)
            if 'filtermenu' in parts: self._lp_filtermenu(std0)
            if 'clock' in parts: self._lp_clock()
            if 'lock' in parts: self._lp_lock()
            if 'filter' in parts: self._lp_filter(std0)
        except KeyboardInterrupt:
            print('\nCancelled.')
        self._lp_check(N0, std0)

    def _lp_mode(self, N0, std0):
        print('\n=== Part 1: Standard mode (STANDARD shown) ===')
        if not self._lp_press(['mode'], 'toggles Standard/Economy, back again in a moment'): return
        M1, _ = self._lp_measure()
        if not self._lp_press(['mode'], 'back to the original mode'): return
        self._lp_measure(0.5, 30)
        off, on = (M1, N0) if std0 else (N0, M1)
        self._lp_eval('mode_standard', off, on)

    def _lp_mode_to_standard(self, std0):
        if std0: return True
        print('\n  The filter menu is simpler in Standard mode. Switching to Standard briefly (back at the end).')
        return self._lp_press(['mode'], 'to STANDARD')

    def _lp_filtermenu(self, std0):
        print('\n=== Part 2: filter-cycle menu (look only, change nothing) ===')
        print('  Do NOT press WARMER/COOLER in this part, it would change start time or duration.')
        print('  Press briskly: the menu closes after 30 s without a key press.')
        if not self._lp_mode_to_standard(std0): return
        self._lp_measure(0.5, 20)
        if not self._lp_wait_temp(5): print('  No temperature display, part skipped.'); return
        N, _ = self._lp_measure(0.3, fresh=True)
        ok = self._lp_press(['cycle'], 'opens "ADJUST Circ"')
        C1, t1 = self._lp_measure() if ok else (None, '')
        if ok and self._is_temp(t1): print('  Menu did not open.'); ok = False
        ok = ok and self._lp_press(['select'], 'shows the start time (START)')
        C2, t2 = self._lp_measure() if ok else (None, '')
        if ok and self._is_temp(t2): print('  Menu has closed.'); ok = False
        ok = ok and self._lp_press(['select'], 'shows the duration')
        C3, t3 = self._lp_measure() if ok else (None, '')
        print('\n  Leave the menu (saves nothing new, since nothing was changed):')
        self._lp_press(['display'], 'back to the temperature display')
        self._lp_wait_temp(35)
        if not std0:
            print('\n  Back to Economy mode:')
            self._lp_press(['mode'], 'STANDARD must disappear again')
        self._lp_eval_menu(N, C1, C2, C3)

    def _lp_eval_menu(self, N, C1, C2, C3):
        """Assigns bits over all four states (normal, ADJUST Circ, START, duration):
        cycle_set = on only at ADJUST Circ, clock = on only at START, duration = on at the duration, off at START
        (on = bit 0). Valid for the Standard-mode menu; in the Economy menu the order differs."""
        if any(x is None for x in (N, C1, C2, C3)): print('  Measurements incomplete, nothing saved.'); return
        own = ('cycle_set', 'clock', 'duration')
        other = {(b, i): n for n, d in self.p.symbols.items() if n not in own for b, i, _ in sym_bits(d)}
        ms = [W.mean(0) for W in (N, C1, C2, C3)]
        res = {n: [] for n in own}; unclear = []
        for col in range(80):
            byte, bit = _bytebit(col)
            if byte >= 6 or (byte, bit) in other: continue
            m = [x[col] for x in ms]
            if not all(v < .1 or v > .9 for v in m): continue
            n0, c1, c2, c3 = [int(v > .5) for v in m]
            if n0 == c1 == c2 == c3: continue
            # symbols are active low (on = 0, measured for all symbols learned so far except 5.2/Economy)
            on = [v == 0 for v in (n0, c1, c2, c3)]
            pat = '%d%d%d%d' % (n0, c1, c2, c3)
            if on[0] and not any(on[1:]): unclear.append('byte %d bit %d on only in the normal display (%s, e.g. degrees C)' % (byte, bit, pat))
            elif not on[0] and on[1] and not on[2] and not on[3]: res['cycle_set'].append((byte, bit, 0))
            elif not on[0] and on[2] and not on[1] and not on[3]: res['clock'].append((byte, bit, 0))
            elif not on[0] and on[3] and not on[2]: res['duration'].append((byte, bit, 0))
            else: unclear.append('byte %d bit %d (N/ADJ/START/duration = %s)' % (byte, bit, pat))
        print('\n  Evaluation filter-cycle menu (states normal / ADJUST Circ / START / duration):')
        for n in own:
            print('    %-10s %s' % (n, ' + '.join('byte %d bit %d (ON=%d)' % x for x in res[n]) or '-'))
        if unclear: print('    not assignable: ' + ', '.join(unclear))
        for n in own: self._lp_save(n, res[n])

    def _lp_clock(self):
        print('\n=== Part 3: time, time setting, AM/PM ===')
        if not self._lp_wait_temp(5): print('  No temperature display, part skipped.'); return
        N, _ = self._lp_measure(0.3, fresh=True)
        if not self._lp_press(['display'], 'shows the time'): return
        T0, tt = self._lp_measure(0.5, 80)
        print('  Display: %s' % tt)
        if not self._lp_press(['display'], 'back to the temperature'): return
        self._lp_wait_temp(10)
        print('\n  Now open the time setting: the three keys within 5 s.')
        print('  Then press NOTHING, the display returns by itself after 5 s.')
        if not self._lp_press(['display', 'mode', 'display'], 'DISPLAY, MODE, DISPLAY briskly'): return
        T1, th = self._lp_measure(0.3, 60)
        print('  Display (hour): %s' % th)
        P = None
        if not self._lp_wait_temp(15): print('  Display does not return - press nothing, wait.')
        r = self._ask('\n  Optional, separate AM/PM: the hour is set briefly to 12 (PM) or 11 (AM) and restored\n'
                      '  immediately, the minutes stay. Do it? [y/N] ')
        if self._yes(r):
            P, T1b = self._lp_ampm()
            if P is not None: T1 = T1b
        # evaluation
        am_bits, pm_bits = [], []
        if P is not None and T1 is not None:
            for byte, bit, vb in self._flips(T1, P):
                (pm_bits if vb == 0 else am_bits).append((byte, bit, 1 - vb if vb == 1 else 0))
            am_bits = [(b, i, 0) for b, i, _ in am_bits]; pm_bits = [(b, i, 0) for b, i, _ in pm_bits]
            print('\n  AM -> PM: off = %s, on = %s' % (am_bits, pm_bits))
            self._lp_save('am', am_bits); self._lp_save('pm', pm_bits)
        st = []
        if T0 is not None and T1 is not None:
            st = [x for x in self._flips(T0, T1) if x[2] == 0]
        if not st and T0 is not None and N is not None:
            known = {(b, i) for n, d in self.p.symbols.items() if n not in ('set_time',) for b, i, _ in sym_bits(d)}
            st = [x for x in self._flips(N, T0) if x[2] == 0 and (x[0], x[1]) not in known]
        print('\n  Candidates set_time (time setting symbol): %s' % (st or '-'))
        self._lp_save('set_time', st)

    def _lp_ampm(self):
        """Hour across the 11/12 boundary and back. Returns (window PM side, window AM side)."""
        r = self._ask('  Which hour does the clock show right now (0-23, e.g. 9 or 16)? ')
        try: h = int(r)
        except (TypeError, ValueError): print('  Not a number, AM/PM skipped.'); return None, None
        up = h < 12
        steps = (12 - h) if up else (h - 11)
        k1, k2 = ('warmer', 'cooler') if up else ('cooler', 'warmer')
        print('  Plan: open the time setting, %d x %s (to %s), measure, %d x %s (back to %d), then wait.'
              % (steps, k1.upper(), '12 PM' if up else '11 AM', steps, k2.upper(), h))
        print('  Every press within 5 s of the previous one!')
        if not self._lp_press(['display', 'mode', 'display'], 'open the time setting'): return None, None
        A, _ = self._lp_measure(0.3, 40)
        done = 0
        for _ in range(steps):
            if not self._lp_press([k1], 'hour %s' % ('+1' if up else '-1'), timeout=5):
                break
            done += 1
        B, tb = self._lp_measure(0.3, 40) if done == steps else (None, '')
        back = 0
        for _ in range(done):
            if not self._lp_press([k2], 'hour back', timeout=5): break
            back += 1
        if back < done:
            print('  !!! Hour restored only %d of %d steps. Please by hand: DISPLAY, MODE, DISPLAY,\n'
                  '      then %s until %d o\'clock is shown again.' % (back, done, k2.upper(), h))
        else:
            print('  Hour back to %d.' % h)
        self._lp_wait_temp(15)
        if A is None or B is None: return None, None
        return (B, A) if up else (A, B)        # (PM side, AM side)

    def _lp_lock(self):
        print('\n=== Part 4: panel lock (padlock) ===')
        if not self._lp_wait_temp(5): print('  No temperature display, part skipped.'); return
        L0, _ = self._lp_measure(0.3, fresh=True)
        print('  Lock: the three keys within 5 s.')
        if not self._lp_press(['display', 'mode', 'warmer'], 'DISPLAY, MODE, WARMER briskly'): return
        L1, _ = self._lp_measure(1.0)
        print('\n  Unlock: the three keys within 5 s.')
        ok = self._lp_press(['display', 'mode', 'cooler'], 'DISPLAY, MODE, COOLER briskly')
        self._lp_measure(1.0, 40)
        self._lp_eval('lock', L0, L1)
        if not ok: print('  !!! Unlock not confirmed - check the padlock on the display.')

    def _lp_menu_text(self, settle=0.6):
        W, t = self._lp_measure(settle, 40)
        return t.strip()

    def _lp_filter(self, std0):
        print('\n=== Part 5: filter reminder symbol (manual section 12.7) ===')
        print('  Procedure: set the reminder to 0 briefly (forces the filter symbol), measure, then set it\n'
              '  to the target value with WARMER. The value is read from the bus and checked at the end.\n'
              '  NOTE: according to the manual, setting the reminder restarts its day count, i.e. the\n'
              '  next filter reminder is counted from today. Nothing else is changed.')
        r = self._ask('  Do it? [y/N] ')
        if not self._yes(r): print('  skipped.'); return
        if not self._lp_wait_temp(5): print('  No temperature display, part skipped.'); return
        N, _ = self._lp_measure(0.3, 250, fresh=True)
        n_cyc = 2 if std0 else 6
        def open_menu(what):
            print('\n  %s: CYCLE %d x (%s mode), then SELECT. Briskly, the menu closes after 30 s.'
                  % (what, n_cyc, 'Standard' if std0 else 'Economy'))
            if not self._lp_press(['cycle'] * n_cyc + ['select'], 'display shows FIL first, the value after SELECT'): return None
            return self._lp_menu_text()
        v0 = open_menu('Open the menu')
        if v0 is None: return
        print('  Current value (from the bus): "%s"' % v0)
        if self._is_temp(v0): print('  That is the temperature display - menu not open, aborted.'); return
        target = v0.strip('. ')
        if not (target.isdigit() and int(target) % 10 == 0 and int(target) <= 120):
            # According to the manual SELECT shows the set interval OR the days since the last reset.
            # A value outside 0/10/.../120 is then the day counter, not the setting.
            print('  "%s" is not a settable value (0, 10 ... 120, OFF) - probably the days elapsed since the\n'
                  '  last reset. The old setting then cannot be restored exactly.' % v0)
            target = self._ask('  Which value should be set at the end (e.g. 30, 60; Enter = cancel)? ')
            if not target or not target.isdigit():
                print('  Cancelled. Leave the menu with DISPLAY (nothing changed).')
                self._lp_press(['display'], 'leave the menu'); return
        k = 0
        while v0.strip('. ') != '0' and k < 15:
            t = self._lp_menu_text(0.1) if k else v0
            if t.strip('. ') == '0': break
            if not self._lp_press(['cooler'], 'lower the value by one step (target 0)', timeout=25):
                print('  !!! Aborted after %d x COOLER. Restore by hand: CYCLE %d x, SELECT, WARMER to "%s", DISPLAY.'
                      % (k, n_cyc, target)); return
            k += 1
            t = self._lp_menu_text(0.3); print('      value now: "%s"' % t)
            if t.strip('. ') == '0': break
        print('  %d x COOLER, value 0 reached.' % k)
        if not self._lp_press(['display'], 'save, back to the temperature'): return
        self._lp_wait_temp(35)
        print('  Measuring 3 s (the filter symbol should now be lit or blinking) ...')
        F, _ = self._lp_measure(1.5, 375, fresh=True)
        # restore
        v1 = open_menu('Restore')
        ok = v1 is not None
        v2 = v1 or ''
        for i in range(15 if ok else 0):
            if v2.strip('. ') == target: break
            if not self._lp_press(['warmer'], 'target %s' % target, timeout=25): ok = False; break
            v2 = self._lp_menu_text(0.3); print('      value now: "%s"' % v2)
        if ok: print('  Value now "%s" (target "%s", shown before "%s")' % (v2, target, v0))
        if ok and self._lp_press(['display'], 'save'):
            self._lp_wait_temp(35)
        if not ok or v2.strip('. ') != target:
            print('  !!! Target not reached for sure. By hand: CYCLE %d x, SELECT, WARMER/COOLER to "%s", DISPLAY.'
                  % (n_cyc, target))
        # evaluation: bits that are stable 1 in N and on (0) or blinking in F
        mn, mf = N.mean(0), F.mean(0); known = {(b, i): n for n, d in self.p.symbols.items() for b, i, _ in sym_bits(d)}
        cand, blink = [], []
        for col in range(80):
            byte, bit = _bytebit(col)
            if byte >= 6 or (byte, bit) in known or mn[col] < .9: continue
            if mf[col] < .1: cand.append((byte, bit, 0))
            elif mf[col] < .8: blink.append((byte, bit, 0))
        print('\n  Filter symbol: steady on %s, blinking %s' % (cand or '-', blink or '-'))
        self._lp_save('filter', cand or blink)

    def _lp_check(self, N0, std0):
        print('\n=== Check ===')
        self._lp_wait_temp(10)
        E, _ = self._lp_measure(0.3, fresh=True)
        if E is None: print('  No frames, check not possible.'); return
        std = self._lp_state(E, 'mode_standard')
        if std is not None and std != std0:
            print('  !!! Mode differs from the start (%s instead of %s): press MODE once.'
                  % ('Standard' if std else 'Economy', 'Standard' if std0 else 'Economy'))
        elif std is not None: print('  Mode as at the start (%s).' % ('Standard' if std else 'Economy'))
        else: print('  Mode: please check yourself (STANDARD %s as at the start?).' % ('visible' if std0 else 'not visible'))
        lk = self._lp_state(E, 'lock')
        if lk: print('  !!! Padlock is on: press DISPLAY, MODE, COOLER within 5 s.')
        elif lk is False: print('  Panel not locked.')
        if len(self._lp_setpoints) > 1:
            print('  !!! Different set temperatures were shown: %s. Please check and reset with WARMER/COOLER'
                  ' if needed.' % ', '.join(sorted(self._lp_setpoints)))
        elif self._lp_setpoints: print('  Set temperature unchanged (%s).' % next(iter(self._lp_setpoints)))
        n_ok = sum(1 for n in KNOWN_SYMBOLS if n in self.p.symbols)
        print('  Keys pressed: %s' % (', '.join(self._lp_log) or '-'))
        print('  Learned symbols: %d of %d (list: symbols).' % (n_ok, len(KNOWN_SYMBOLS)))

    def do_keys(self, a):
        """keys – learned keys and known keys still missing"""
        for k, v in sorted(self.p.keys.items()):
            print('  position %2d  %-10s %s' % (k, v, KNOWN_KEYS.get(v, ('',))[0]))
        if not self.p.keys: print('  (no key learned yet)')
        rest = [n for n in KNOWN_KEYS if n not in self.p.keys.values()]
        if rest: print('  still missing: ' + ', '.join(rest) + '   -> learnkey')
    def do_symbols(self, a):
        """symbols – learned LCD symbols and known symbols still missing"""
        for n, d in self.p.symbols.items():
            print('  %-16s %-40s %s' % (n, sym_desc(d), KNOWN_SYMBOLS.get(n, ('',))[0]))
        if not self.p.symbols: print('  (no symbol learned yet)')
        rest = [n for n in KNOWN_SYMBOLS if n not in self.p.symbols]
        if rest: print('  still missing: ' + ', '.join(rest) + '   -> learnsymbol / wizard')
    def do_save(self, a):
        """save [file] – save the profile (learned keys and symbols)"""
        if a.strip(): self.pfile = a.strip()
        self._save(); print('Saved:', self.pfile)
    def do_load(self, a):
        """load [file] – load a profile"""
        f = a.strip() or self.pfile
        with open(f, encoding='utf-8') as fh: self.p.from_json(fh.read())
        print('Loaded:', f)
    def do_quit(self, a):
        """quit – exit"""
        return True
    # Aliases: exit/EOF (Ctrl-D) quit; learnbit/bits = old names; German command names
    do_exit = do_EOF = do_quit
    do_learnbit, do_bits = do_learnsymbol, do_symbols
    do_anleitung, do_lernprogramm = do_guide, do_wizard
    complete_learnbit = complete_learnsymbol
    complete_lernprogramm = complete_wizard
    _ALIASES = ('do_EOF', 'do_exit', 'do_learnbit', 'do_bits', 'do_anleitung', 'do_lernprogramm')
    def get_names(self):                # do not list aliases in 'help'
        return [n for n in super().get_names() if n not in self._ALIASES]

# Channel mapping like a 1:1 plug: J7 pin 5 KEYS -> CH5 = D4, 6 DATA -> CH6 = D5, 7 STB -> CH7 = D6,
# 8 CLK -> CH8 = D7 (measured 2026-12-12). Valid live (Dupont wires, leave pins 1-4 free!) and for the
# captures in recordings/. Exception: the 2026-12-12 captures in recordings/messung_keys/
# (richtung_panel_ab_*, taste_display_*): replay with --channels clk=D6,strobe=D5,data=D4,keys=D7.
CH_LIVE = CH_FILE = 'clk=D7,strobe=D6,data=D5,keys=D4'

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--file'); g.add_argument('--live', action='store_true')
    ap.add_argument('--driver', default='fx2lafw'); ap.add_argument('--rate', default='8m')
    ap.add_argument('--channels', help='default: %s' % CH_LIVE)
    ap.add_argument('--profile', default='sundance_profile.json')
    ap.add_argument('--realtime', type=float, default=0, help='replay speed (1 = real time, 0 = as fast as requested)')
    a = ap.parse_args()
    chmap = dict(x.split('=') for x in (a.channels or (CH_LIVE if a.live else CH_FILE)).split(','))
    hub, prof = Hub(live=a.live), Profile()
    if os.path.exists(a.profile):
        prof.from_json(open(a.profile, encoding='utf-8').read()); print('Profile loaded:', a.profile)
    if a.live: print('Starting:', start_live(a.driver, a.rate, chmap, hub))
    else: start_file(a.file, hub, chmap, a.realtime)
    Shell(hub, prof, a.profile).cmdloop()

if __name__ == '__main__':
    main()
