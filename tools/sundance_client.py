#!/usr/bin/env python3
"""Interactive client for the Sundance 880 control panel protocol (old, pre-RS485).

Passive: only listens (logic analyzer), never sends anything.
Sources:  --file recording.sr   (playback)   or   --live  (sigrok-cli, tested with fx2lafw)
Needs:    Python 3.9+, numpy; for --live also sigrok-cli.

Examples
  python3 sundance_client.py --file 12-00_8-00.sr
  python3 sundance_client.py --live --driver fx2lafw --rate 8m \
        --channels clk=D7,strobe=D6,data=D5,keys=D4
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
# Glyph variants seen on this panel (measured): 7 with segment f (light_test.sr, live 27.0C)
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

# Clock mode (measured with 12:00, 8:00, 12:45, 4:03): the dp after digit 4 (byte 6 bit 7)
# is always on then, never with temperatures -> render as a colon. The dp after digit 2
# (byte 8 bit 7) means something unknown in this mode (AM lives in bytes 0-5).
def clock_text(b6, b7, b8, b9):
    if b6 & 0x80: return None                                # dp 4 off -> not a time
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
    # The bit layout of '-O binary' depends on the driver (measured with sigrok-cli 0.7.2):
    # demo packs only the enabled channels (D7 alone -> bit 0), file input and fx2lafw keep the
    # original position (D7 -> bit 7). With D0..D7 enabled, bit = channel number in all cases.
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
            # stdin: a separate open pipe. sigrok-cli --continuous stops on any key press on
            # stdin ("Press any key to stop acquisition"); otherwise the first command typed in
            # the client would end the capture. When the client exits the pipe closes and
            # sigrok-cli stops.
            # start_new_session: own process group, so that Ctrl-C in the terminal (which only
            # cancels a learning step in the client) does not also kill sigrok-cli via SIGINT.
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
    """keys: position -> name ; symbols: name -> {'bits': [[byte, bit, on], ...]}"""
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
# Deliberately NO positions/bits taken over: those only come from measuring (learnkey/learnsymbol).
# Format: name -> (label, hint)
KNOWN_KEYS = {
    'select':    ('Select', 'steps through the filter cycle programming'),
    'cycle':     ('Cycle', 'opens the filter cycle programming'),
    'mode':      ('Mode', 'toggles Standard/Economy'),
    'display':   ('Display', 'shows the time of day'),
    'warmer':    ('Warmer', 'shows/raises the set temperature'),
    'cooler':    ('Cooler', 'shows/lowers the set temperature'),
    'light':     ('Light', 'light high/medium/low/off. NOTE: probably goes over the 2nd cable '
                           '(LED controller), not this bus - never detected here'),
    'lightmode': ('Light Mode', 'selects one of 4 color modes. NOTE: probably 2nd cable like Light'),
    'blower':    ('Blower', 'air blower on/off'),
    'jets1':     ('Jets 1', 'pump 1'),
    'jets2':     ('Jets 2', 'pump 2'),
    'invert':    ('Invert', 'rotates the 4-digit display by 180 degrees'),
}
# Not included: cycle_num (a 7-segment digit) and the decimal points and colon (float_23/34,
# clock_delimiter): they live in the digit bytes 6-9 and are handled by the display decoding.
KNOWN_SYMBOLS = {
    'lock':            ('Lock', 'toggle the lock (per the manual via the Display key)'),
    'heater':          ('Heat', 'set temperature above the water temperature with warmer = ON, '
                                'below = OFF; the controller may react with a delay'),
    'sanitizer':       ('Sanitizer', 'runs with the filter cycle per the manual, hard to switch on purpose'),
    'cycle_set':       ('Adjust filter cycle', 'press cycle = ON, leave programming = OFF'),
    'cycle_running':   ('Filter cycle running', 'lit during a filter cycle, hard to switch on purpose'),
    'clock':           ('Filter cycle start time', 'text START below the time; in filter cycle programming with select'),
    'duration':        ('Filter cycle duration', 'in filter cycle programming, select to the duration'),
    'set_temp':        ('Set temperature', 'pressing warmer or cooler once shows the set temperature'),
    'set_time':        ('Set time', 'shown while setting the time (display)'),
    'filter':          ('Filter', 'shown only when the filter needs cleaning'),
    'am':              ('AM', 'OFF = temperature shown, ON = time shown via display (mornings only). '
                              'Digits, dots and colon are ignored'),
    'pm':              ('PM', 'like am, but in the afternoon (same place as AM)'),
    'mode_standard':   ('Standard mode', 'press mode: Standard = ON, Economy = OFF'),
    'blower':          ('Blower', 'blower key'),
    'pump1':           ('Jets 1', 'jets1 key'),
    'pump2':           ('Jets 2', 'jets2 key'),
}

GUIDE = """
How to teach the client your panel (read only, nothing is ever sent):

  Terms
    Key     = one of the 16 key slots at the start of a frame. While a key is pressed
              exactly one of them is set; the client stores: slot (position) -> name.
    Symbol  = a display element on the LCD (heat, lock, jets ...). Each is one or
              more bits in the display bytes; the client stores: name -> byte/bit.

  1. Keys:     learnkey   (no name -> pick from a list, or e.g. "learnkey jets1")
               Press the key briefly twice. Both presses must give the same
               position, then it is saved.
  2. Symbols:  learnsymbol (no name -> pick from a list, or e.g. "learnsymbol heater")
               First make the symbol OFF + Enter (2 s measurement), then ON + Enter.
               The client looks for the ONE bit that changed. If anything else
               changed between the measurements, please repeat.
  3. Check:    keys / symbols show what was learned, watch shows live what happens.
               watchbits shows every single bit that flips - useful when
               learnsymbol reports several bits (e.g. a symbol made of 2 segments).

  Tips
    - Tab completes commands and names. Your own names are allowed too.
    - Ctrl-C cancels any learning step without saving anything.
    - Results are saved right away to the profile file (%s).
    - With --file (a recording) there is no real OFF/ON: the client simply takes
      the next key presses or two consecutive 2 s sections.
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

def _yes(r, default):
    r = (r or '').strip().lower()
    return default if not r else r in ('y', 'yes')

# ---------------------------------------------------------------- shell
class Shell(cmd.Cmd):
    intro = ('Sundance client. Read only, nothing is sent.\n'
             '"guide" explains how to learn keys and symbols, "help" lists all commands, Tab completes.')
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
        print('Display: %s%s | bytes: %s' % (f.text, ' (rotated)' if f.rotated else '', ' '.join('%02X' % b for b in f.data)))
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
                    for k in set(f.keys) - set(last_keys): print('%8.3fs  key    %s pressed' % (f.t, self._kname(k)))
                    for k in set(last_keys) - set(f.keys): print('%8.3fs  key    %s released' % (f.t, self._kname(k)))
                    last_keys = f.keys
                sig = f.text.replace('.', '')            # the dp flickers/changes out of step -> ignore
                if sig != last_text:
                    if getattr(self, '_cand', None) == sig:      # 2 frames in a row
                        print('%8.3fs  display %s%s' % (f.t, f.text, ' (rotated)' if f.rotated else ''))
                        last_text = sig
                    self._cand = sig
                for n, d in self.p.symbols.items():
                    v = sym_on(f.data, d)
                    h = st.setdefault(n, collections.deque(maxlen=12)); h.append(v)
                    if len(h) == 12:
                        s = 'ON' if sum(h) >= 11 else 'OFF' if sum(h) <= 1 else None
                        if s and st.get(n + '#') != s:
                            if st.get(n + '#') is not None: print('%8.3fs  symbol %-10s %s' % (f.t, n, s))
                            st[n + '#'] = s
        except KeyboardInterrupt: print()

    def do_learnkey(self, a):
        """learnkey [NAME] [presses=2] – learn a key, guided.

    Without NAME a pick list of the known keys is shown.
    Then press the key briefly twice (release each time). If both presses
    give the same position, "position -> NAME" is saved in the profile.
    Ctrl-C cancels. Example: learnkey jets1"""
        parts = a.split()
        learned = {v: 'position %d' % k for k, v in self.p.keys.items()}
        name = parts[0] if parts else self._choose(KNOWN_KEYS, learned, 'Which key')
        if not name: return
        try: n = int(parts[1]) if len(parts) > 1 else 2
        except ValueError: print('The number of presses must be a number.'); return
        label, tip = KNOWN_KEYS.get(name, (name, ''))
        print('\nLearning key: %s (%s)%s' % (name, label, (' - ' + tip) if tip else ''))
        if name in learned: print('Currently: %s. Will be replaced on success.' % learned[name])
        print('  1. Do not touch any other key.')
        print('  2. Press "%s" %d times briefly, release each time (time limit 60 s, Ctrl-C = cancel).' % (label, n))
        self._file_note()
        self.hub.flush(); found = []; t_limit = None; prev = ()
        try:
            while len(found) < n:
                f = self._next(8.0)
                if f is None: print('Cancelled, nothing saved.'); return
                t_limit = t_limit or f.t + 60
                if f.t > t_limit: print('Timed out, nothing saved.'); return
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
            if not _yes(self._ask('Position %d is currently "%s". Replace with "%s"? [y/N] ' % (pos, old, name)), False):
                print('Nothing saved.'); return
        for k in [k for k, v in self.p.keys.items() if v == name]: del self.p.keys[k]
        self.p.keys[pos] = name; self._save()
        print('Saved: position %d = %s. (%d of %d known keys learned)'
              % (pos, name, len(set(self.p.keys.values()) & set(KNOWN_KEYS)), len(KNOWN_KEYS)))

    def do_learnsymbol(self, a):
        """learnsymbol [NAME] – learn an LCD symbol/LED, guided.

    Without NAME a pick list of the known symbols is shown.
    Step 1: make the symbol OFF, Enter -> 2 s measurement.
    Step 2: make the symbol ON, Enter  -> 2 s measurement.
    The client looks for the one bit that changed between both measurements
    (digit bytes 6-9 including dots/colon are ignored, already learned symbols
    are excluded).
    Ctrl-C cancels. Example: learnsymbol heater"""
        learned = {n: sym_desc(d) for n, d in self.p.symbols.items()}
        name = a.split()[0] if a.split() else self._choose(KNOWN_SYMBOLS, learned, 'Which symbol')
        if not name: return
        label, tip = KNOWN_SYMBOLS.get(name, (name, ''))
        print('\nLearning symbol: %s (%s)' % (name, label))
        if tip: print('Hint (from the manual, not measured): ' + tip)
        if name in learned: print('Currently: %s. Will be replaced on success.' % learned[name])
        self._file_note()
        while True:
            if self._ask('\n  Step 1/2: Make sure "%s" is OFF (change as little else as possible).\n'
                         '  Enter = measure 2 s, Ctrl-C = cancel ' % label) is None: return
            self.hub.flush(); A = self._window(); print('     measured (OFF).')
            if self._ask('  Step 2/2: Now switch "%s" ON and wait until it is visible.\n'
                         '  Enter = measure 2 s, Ctrl-C = cancel ' % label) is None: return
            self.hub.flush(); B = self._window(); print('     measured (ON).')
            if A is None or B is None or min(len(A), len(B)) < 200:
                print('Too few frames (end of recording or no connection), nothing saved.'); return
            res = self._evaluate(name, A, B)
            if res == 'again': continue                     # user chose [r]epeat
            if res == 'retry':
                if _yes(self._ask('Repeat? [Y/n] '), True): continue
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
            print('     byte %d bit %d changed as well - that is "%s" (already learned, ignored)' % (byte, bit, other))
        if len(cands) == 1:
            byte, bit, on, _ = cands[0]
            print('     Unambiguous: exactly one bit changed -> byte %d, bit %d.' % (byte, bit))
            if not _yes(self._ask('Save as "%s"? [Y/n] ' % name), True): print('Nothing saved.'); return None
            return [(byte, bit, on)]
        if not cands:
            print('     No bit changed unambiguously.')
            if blink: print('     These bits flicker in the ON state (blinking symbol?): %s'
                            % ', '.join('byte %d bit %d' % x for x in blink))
            print('     Possible reasons: symbol was already ON, blinks, or did not change.')
            return 'retry'
        print('     %d bits changed:' % len(cands))
        for byte, bit, on, _ in cands: print('       byte %d bit %d  (ON at %d)' % (byte, bit, on))
        print('     Possible: (a) something else changed as well, or (b) "%s" consists' % name)
        print('     of several bits (e.g. two LCD segments, a level, a key LED).')
        print('     If visibly ONLY "%s" changed on the panel and a repeat gives the' % name)
        print('     same bits again, (b) is likely. "watchbits" shows the sequence in detail.')
        r = self._ask('[r]epeat, save [a]ll %d bits together as "%s", [n] cancel? [R/a/n] '
                      % (len(cands), name))
        if r is None or r.lower() in ('n', 'no'): print('Nothing saved.'); return None
        if r.lower() == 'a': return [(b, i, on) for b, i, on, _ in cands]
        return 'again'

    def do_watchbits(self, a):
        """watchbits [seconds] – every change of single display bits live (default 60 s, Ctrl-C stops).

    Shows with a time stamp every key press and every symbol bit (bytes 0-5,
    without the digit bytes 6-9) that changes stably from 0 to 1 or 1 to 0.
    Flickering bits are not reported. This shows e.g. whether Jets 1 flips two
    bits at once or one only on the second press (a level)."""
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
        if rest: print('  still missing: ' + ', '.join(rest) + '   -> learnsymbol')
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
    # Aliases: exit/EOF (Ctrl-D) quit; learnbit/bits = old names
    do_exit = do_EOF = do_quit
    do_learnbit, do_bits = do_learnsymbol, do_symbols
    complete_learnbit = complete_learnsymbol
    _ALIASES = ('do_EOF', 'do_exit', 'do_learnbit', 'do_bits')
    def get_names(self):                # do not list aliases in 'help'
        return [n for n in super().get_names() if n not in self._ALIASES]

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--file'); g.add_argument('--live', action='store_true')
    ap.add_argument('--driver', default='fx2lafw'); ap.add_argument('--rate', default='8m')
    ap.add_argument('--channels', default='clk=D7,strobe=D6,data=D5,keys=D4')
    ap.add_argument('--profile', default='sundance_profile.json')
    ap.add_argument('--realtime', type=float, default=0, help='playback speed (1 = real time, 0 = as fast as requested)')
    a = ap.parse_args()
    chmap = dict(x.split('=') for x in a.channels.split(','))
    hub, prof = Hub(live=a.live), Profile()
    if os.path.exists(a.profile):
        prof.from_json(open(a.profile, encoding='utf-8').read()); print('Profile loaded:', a.profile)
    if a.live: print('Starting:', start_live(a.driver, a.rate, chmap, hub))
    else: start_file(a.file, hub, chmap, a.realtime)
    Shell(hub, prof, a.profile).cmdloop()

if __name__ == '__main__':
    main()
