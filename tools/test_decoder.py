#!/usr/bin/env python3
"""Offline test harness: runs sundance_panel/pd.py against a .sr/.zip capture
with a minimal stand-in for libsigrokdecode (no sigrok installation needed).
Usage: test_decoder.py capture.sr [--clk D7 --strobe D6 --data D5 --keys D4]
                                  [--options bits=yes,show=every_frame]
This only checks the decoder logic; it is NOT a replacement for testing in
PulseView / sigrok-cli."""
import argparse, configparser, os, re, sys, types, zipfile
import numpy as np

# ---- minimal fake sigrokdecode -------------------------------------------
srd = types.ModuleType('sigrokdecode')
srd.OUTPUT_ANN, srd.OUTPUT_PYTHON, srd.SRD_CONF_SAMPLERATE = 'ann', 'py', 'rate'
class _Base:
    def register(self, kind): return kind
    def put(self, ss, es, out, data): self._sink.append((ss, es, out, data))
srd.Decoder = _Base
sys.modules['sigrokdecode'] = srd

def load(path):
    z = zipfile.ZipFile(path)
    cfg = configparser.ConfigParser(); cfg.read_string(z.read('metadata').decode())
    sr = cfg.get('device 1', 'samplerate').split()
    rate = float(sr[0]) * {'MHz': 1e6, 'kHz': 1e3, 'Hz': 1}[sr[1]]
    names = sorted((n for n in z.namelist() if re.search(r'logic-1-\d+$', n)),
                   key=lambda n: int(n.rsplit('-', 1)[1]))
    return np.frombuffer(b''.join(z.read(n) for n in names), np.uint8), rate

def run(path, pinmap, options=None, max_samples=None):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'decoder'))
    from sundance_panel.pd import Decoder
    s, rate = load(path)
    if max_samples: s = s[:max_samples]
    def rising(b):
        v = (s >> b) & 1
        return np.flatnonzero((v[1:] == 1) & (v[:-1] == 0)) + 1
    rise = [rising(pinmap[0]), rising(pinmap[1])]
    d = Decoder(); d._sink = []
    d.options = {'show': 'text_change', 'rotation': 'auto', 'bits': 'no'}
    d.options.update(options or {})
    d.start(); d.metadata(srd.SRD_CONF_SAMPLERATE, rate)
    pos = [0, 0]; cur = [0]
    def wait(conds):
        best = None
        for k in range(2):
            i = np.searchsorted(rise[k], cur[0], side='right')
            if i < len(rise[k]):
                v = int(rise[k][i])
                if best is None or v < best: best = v
        if best is None: raise EOFError
        cur[0] = best; d.samplenum = best
        d.matched = tuple(bool(rise[k].size and best in rise[k][max(0, np.searchsorted(rise[k], best)):np.searchsorted(rise[k], best)+1]) for k in range(2))
        return tuple(int((s[best] >> b) & 1) for b in pinmap)
    d.wait = wait; d.samplenum = 0
    try: d.decode()
    except EOFError: pass
    return d._sink, rate

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('capture'); ap.add_argument('--clk', default='D7')
    ap.add_argument('--strobe', default='D6'); ap.add_argument('--data', default='D5')
    ap.add_argument('--keys', default='D4'); ap.add_argument('--options', default='')
    ap.add_argument('--max-samples', type=int)
    a = ap.parse_args()
    pm = [int(x[1:]) for x in (a.clk, a.strobe, a.data, a.keys)]
    opts = dict(o.split('=') for o in a.options.split(',') if o)
    sink, rate = run(a.capture, pm, opts, a.max_samples)
    for ss, es, out, data in sink:
        if out == 'ann':
            print('%9.4fs  %-6s %s' % (ss / rate, ['key','text','bytes','state','bit','warn'][data[0]], data[1][0]))
