##
## Sundance spa control panel bus decoder for libsigrokdecode.
##
## Reverse-engineered from logic captures (8/24 MHz) of one panel; not an
## official protocol description. Observed bus:
##   CLK    idle high, ~1 MHz, 96 pulses per frame, data valid at rising edge
##   STROBE idle low, ~84 us pulse every ~8.04 ms; a new frame starts at its
##          rising edge
##   KEYS   (D4) first 16 bits after the strobe: one-hot key lines
##          (bit position = key number). Later D4 carries the display data
##          of the *previous* frame (one frame delayed copy of DATA).
##   DATA   (D5) first 16 bits all 1; the following 80 bits (10 bytes, MSB
##          first) are the display frame.
## Display frame: frames come in two polarities (mostly alternating, bitwise
## inverted; bits 5/6 of byte 5 are 1 in both). Bytes 6..9 are 7-segment
## digits (bit0..6 = a..g, bit7 = dp, active low in normal polarity), byte 9
## is the left digit. When the panel is "swapped" the digit order is reversed
## and every glyph is rotated by 180 degrees (a<->d, b<->e, c<->f); dp stays
## in the same byte. Bytes 0..5 hold symbols/LEDs (partly mapped, see
## docs/protocol.md).
##
import sigrokdecode as srd

_CHARS = {
    '0': 'abcdef', '1': 'bc', '2': 'abdeg', '3': 'abcdg', '4': 'bcfg',
    '5': 'acdfg', '6': 'acdefg', '7': 'abc', '8': 'abcdefg', '9': 'abcdfg',
    'A': 'abcefg', 'b': 'cdefg', 'C': 'adef', 'c': 'deg', 'd': 'bcdeg',
    'E': 'adefg', 'F': 'aefg', 'H': 'bcefg', 'h': 'cefg', 'i': 'c',
    'J': 'bcde', 'L': 'def', 'n': 'ceg', 'o': 'cdeg', 'P': 'abefg',
    'r': 'eg', 't': 'defg', 'U': 'bcdef', 'u': 'cde', 'Y': 'bcdfg',
    '-': 'g', '_': 'd', ' ': '',
}
# Glyph variants seen on this panel (measured): 7 with segment f (light_test.sr, live 27.0C)
_ALT = [('7', 'abcf')]


def _build_table():
    table = {}
    for ch, segs in list(_CHARS.items()) + _ALT:
        v = 0x7F                      # all segments off (active low)
        for s in segs:
            v &= ~(1 << 'abcdefg'.index(s))
        table[v & 0x7F] = ch
    return table


_TABLE = _build_table()
_ROT = (3, 4, 5, 0, 1, 2, 6)          # a<->d, b<->e, c<->f, g fixed


def rot7(x):
    """Rotate a digit byte by 180 degrees; the dp bit (bit 7) stays."""
    out = x & 0x80
    for i, j in enumerate(_ROT):
        if (x >> j) & 1:
            out |= 1 << i
    return out


def bits_to_bytes(bits):
    return [int(''.join(str(b) for b in bits[i:i + 8]), 2)
            for i in range(0, len(bits) - 7, 8)]


def normalize(raw):
    """Undo the frame polarity. Returns (bytes, inverted)."""
    inverted = sum(bin(b).count('1') for b in raw[:5]) < 20
    if not inverted:
        return list(raw), False
    n = [b ^ 0xFF for b in raw]
    n[5] = (n[5] & 0x9F) | (raw[5] & 0x60)   # bits 5/6 never invert
    return n, True


def _render(seq):
    s, ok = '', True
    for x in seq:
        c = _TABLE.get(x & 0x7F)
        if c is None:
            c, ok = '?', False
        s += c
        if not x & 0x80:
            s += '.'
    return s, ok


# Clock mode (measured with 12:00, 8:00, 12:45, 4:03): the dp after digit 4 (byte 6 bit 7)
# is always on then, never with temperatures -> render as a colon. The dp after digit 2
# (byte 8 bit 7) means something unknown in this mode (AM lives in bytes 0-5).
def clock_text(b6, b7, b8, b9):
    if b6 & 0x80:
        return None                               # dp 4 off -> not a time
    d = [_TABLE.get(x & 0x7F) for x in (b9, b8, b7, b6)]
    if d[0] not in (' ', '1', '0') or not all(x and x.isdigit() for x in d[1:]):
        return None
    return '%s%s:%s%s' % tuple(d)


def decode_digits(b6, b7, b8, b9, mode='auto'):
    """Returns (text, rotated, ok)."""
    normal, nok = _render([b9, b8, b7, b6])
    rotated, rok = _render([rot7(b6), rot7(b7), rot7(b8), rot7(b9)])
    if mode == 'normal' or (mode == 'auto' and (nok or not rok)):
        return clock_text(b6, b7, b8, b9) or normal, False, nok
    return rotated, True, rok


class Decoder(srd.Decoder):
    api_version = 3
    id = 'sundance_panel'
    name = 'Sundance panel'
    longname = 'Sundance spa control panel bus'
    desc = '96-bit shift frames between spa controller and panel '
    desc += '(reverse engineered).'
    license = 'gplv2+'
    inputs = ['logic']
    outputs = []
    tags = ['Display', 'Embedded/industrial']
    channels = (
        {'id': 'clk', 'name': 'CLK', 'desc': 'Clock (idle high)'},
        {'id': 'strobe', 'name': 'STB', 'desc': 'Strobe (idle low)'},
        {'id': 'data', 'name': 'DATA', 'desc': 'Display data (D5)'},
        {'id': 'keys', 'name': 'KEYS', 'desc': 'Key lines (D4)'},
    )
    options = (
        {'id': 'show', 'desc': 'When to annotate the display',
         'default': 'text_change',
         'values': ('text_change', 'any_change', 'every_frame')},
        {'id': 'rotation', 'desc': 'Digit rotation',
         'default': 'auto', 'values': ('auto', 'normal', 'rotated')},
        {'id': 'bits', 'desc': 'Annotate every bit',
         'default': 'no', 'values': ('yes', 'no')},
    )
    annotations = (
        ('key', 'Key'),
        ('text', 'Display text'),
        ('bytes', 'Display bytes'),
        ('state', 'Frame state'),
        ('bit', 'Bit'),
        ('warn', 'Warning'),
    )
    annotation_rows = (
        ('keys', 'Keys', (0,)),
        ('texts', 'Text', (1,)),
        ('byte', 'Bytes', (2,)),
        ('states', 'State', (3,)),
        ('bitrow', 'Bits', (4,)),
        ('warns', 'Warnings', (5,)),
    )

    def __init__(self):
        self.reset()

    def reset(self):
        self.samplerate = None
        self.synced = False
        self.rate_warned = False
        self.last_sig = None
        self.pend_sig = None
        self.pend_frame = None
        self.last_keys = ()
        self.new_frame(None)

    def new_frame(self, ss):
        self.frame_ss = ss
        self.cs = []            # sample number of each rising clock edge
        self.kb = []            # KEYS pin per clock
        self.db = []            # DATA pin per clock

    def start(self):
        self.out_ann = self.register(srd.OUTPUT_ANN)
        self.out_py = self.register(srd.OUTPUT_PYTHON)

    def metadata(self, key, value):
        if key == srd.SRD_CONF_SAMPLERATE:
            self.samplerate = value

    def put_ann(self, ss, es, cls, texts):
        self.put(ss, es, self.out_ann, [cls, texts])

    def end_frame(self, es_strobe):
        n = len(self.cs)
        if n != 96:
            self.put_ann(self.frame_ss, es_strobe, 5,
                         ['Frame with %d clocks (expected 96)' % n,
                          '%d clks' % n])
        return n == 96

    def emit_display(self, frame):
        ss, es, data, text, state = frame
        self.put_ann(ss, es, 1, ['Display: %s' % text, text])
        self.put_ann(ss, es, 2, [' '.join('%02X' % b for b in data)])
        self.put_ann(ss, es, 3, [state])

    def handle_frame(self):
        cs, kb, db = self.cs, self.kb, self.db
        keys = tuple(i for i in range(16) if kb[i])
        if keys != self.last_keys:
            if keys:
                k = ','.join(map(str, keys))
                self.put_ann(self.frame_ss, cs[15],
                             0, ['Key pressed: position %s' % k,
                                 'Key %s' % k, 'K%s' % k])
            else:
                self.put_ann(self.frame_ss, cs[15], 0, ['Key released', 'rel'])
        self.last_keys = keys

        raw = bits_to_bytes(db[16:96])
        data, inverted = normalize(raw)
        text, rotated, ok = decode_digits(data[6], data[7], data[8], data[9],
                                          self.options['rotation'])
        # dp bits and some indicator bits flicker; by default only a change
        # of the digit glyphs counts as a display change
        if self.options['show'] == 'any_change':
            sig = tuple(data)
        else:
            sig = tuple(x & 0x7F for x in data[6:10])

        state = ('inverted' if inverted else 'normal') + ' polarity'
        if rotated:
            state += ', rotated'
        if not ok:
            state += ', unknown glyph'
        if any(v != 1 for v in db[:16]):
            state += ', pre16!=FFFF'
        frame = (cs[15], cs[95], data, text, state)

        if self.options['show'] == 'every_frame':
            self.emit_display(frame)
        else:
            # debounce: a new display state must appear in two consecutive
            # frames (transitions show half-updated frames for ~8 ms)
            if sig == self.pend_sig and sig != self.last_sig:
                self.emit_display(self.pend_frame)
                self.last_sig = sig
            if sig != self.pend_sig:
                self.pend_sig, self.pend_frame = sig, frame

        if self.options['bits'] == 'yes':
            prev = self.frame_ss
            for i in range(96):
                bit = db[i] if i >= 16 else kb[i]
                self.put_ann(prev, cs[i], 4, [str(bit)])
                prev = cs[i]

        self.put(self.frame_ss, cs[95], self.out_py,
                 ['frame', {'keys': keys, 'bytes': data, 'text': text,
                            'inverted': inverted, 'rotated': rotated}])

    def decode(self):
        while True:
            pins = self.wait([{0: 'r'}, {1: 'r'}])
            if self.matched[1]:                       # strobe rising edge
                if self.synced and self.cs:
                    self.end_frame(self.samplenum)
                if (not self.rate_warned and self.samplerate
                        and self.samplerate < 4000000):
                    self.rate_warned = True
                    self.put_ann(self.samplenum, self.samplenum + 1, 5,
                                 ['Sample rate < 4 MHz: unreliable, '
                                  'use >= 8 MHz'])
                self.synced = True
                self.new_frame(self.samplenum)
                continue
            if self.matched[0] and self.synced:       # clock rising edge
                if len(self.cs) >= 96:
                    continue
                self.cs.append(self.samplenum)
                self.db.append(pins[2])
                self.kb.append(pins[3])
                if len(self.cs) == 96:
                    self.handle_frame()
