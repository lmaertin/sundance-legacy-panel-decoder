#!/usr/bin/env python3
"""Guided measurement of the KEYS line (D4) in preparation for injecting key presses.

Read-only: nothing is sent. Two questions:
  timing     On which clock edge do KEYS (D4) and DATA (D5) change? How much time is left
             before/after the rising CLK edge (sampling point)? -> When must an injected
             key bit be present?
  direction  Does the panel drive D4 (direction panel -> controller)? Needs a cut D4 wire.

Usage
  python3 tools/keys_messung.py analyze recordings/swap2.zip     (existing capture)
  python3 tools/keys_messung.py timing    [--rate 24m] [--seconds 4]   (live, guided)
  python3 tools/keys_messung.py direction [--rate 8m]  [--seconds 6]   (live, guided)
Channels as usual: --channels clk=D7,strobe=D6,data=D5,keys=D4
German mode names (analyse, richtung) still work.
"""
import argparse, os, subprocess, sys, time
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sundance_client import load_sr, make_frame   # same decoding as the client

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTDIR = os.path.join(HERE, 'recordings', 'messung_keys')


# ---------------------------------------------------------------- helpers
def edges(v):
    d = np.diff(v.astype(np.int8))
    return np.flatnonzero(d == 1) + 1, np.flatnonzero(d == -1) + 1      # rising, falling

def ns(samples, fs): return samples * 1e9 / fs

def stats(a, fs):
    a = ns(np.asarray(a, float), fs)
    if not len(a): return 'no values'
    return 'min %6.0f  median %6.0f  max %6.0f ns  (n=%d)' % (a.min(), np.median(a), a.max(), len(a))

def load(path, chmap):
    s, fs, names = load_sr(path)
    bits = {}
    for role, ch in chmap.items():
        if ch.upper() not in names: raise SystemExit('Channel %s not in %s' % (ch, path))
        bits[role] = names[ch.upper()]
    sig = {r: ((s >> b) & 1).astype(np.uint8) for r, b in bits.items()}
    return sig, fs

def frames_from(sig):
    """List of (stb_rise, clk_rises[96]) for complete frames."""
    srise, _ = edges(sig['strobe']); crise, _ = edges(sig['clk'])
    out = []
    for a, e in zip(srise[:-1], srise[1:]):
        i0, i1 = np.searchsorted(crise, [a, e])
        if i1 - i0 == 96: out.append((a, crise[i0:i1]))
    return out


# ---------------------------------------------------------------- timing
def analyse_timing(sig, fs):
    print('\n=== Timing (sample rate %.0f MHz, resolution %.0f ns) ===' % (fs / 1e6, 1e9 / fs))
    if fs < 16e6:
        print('NOTE: below 16 MHz the resolution is too coarse for timing statements (24 MHz recommended).')
    crise, cfall = edges(sig['clk']); srise, sfall = edges(sig['strobe'])
    fr = frames_from(sig)
    print('Frames with 96 clocks: %d' % len(fr))
    if not fr: return

    # clock
    hi = [f - r for r in crise[:5000] for f in cfall[np.searchsorted(cfall, r):][:1]]
    lo = [r - f for f in cfall[:5000] for r in crise[np.searchsorted(crise, f):][:1]]
    hi = [x for x in hi if x < fs * 2e-6]; lo = [x for x in lo if x < fs * 2e-6]   # drop pauses
    print('CLK high phase:              ' + stats(hi, fs))
    print('CLK low phase (within byte): ' + stats(lo, fs))
    print('STB pulse width:             ' + stats([f - r for r, f in zip(srise, sfall[np.searchsorted(sfall, srise[0]):])][:500], fs))
    print('STB rising -> 1st CLK rising: ' + stats([c[0] - a for a, c in fr], fs))

    # changes of D4/D5 relative to the CLK edges, separately per frame section
    in_keys = np.zeros(len(sig['clk']), bool); in_disp = np.zeros(len(sig['clk']), bool)
    for a, c in fr:
        in_keys[a:c[15] + 1] = True             # STB until the 16th sampling edge
        in_disp[c[15] + 1:c[95] + 1] = True
    def rel(name, mask, label):
        r, f = edges(sig[name]); t = np.sort(np.concatenate([r, f])); t = t[mask[t]]
        if not len(t):
            print('%-28s no changes' % label); return
        lr = crise[np.clip(np.searchsorted(crise, t, 'right') - 1, 0, None)]
        lf = cfall[np.clip(np.searchsorted(cfall, t, 'right') - 1, 0, None)]
        nr = crise[np.clip(np.searchsorted(crise, t, 'left'), 0, len(crise) - 1)]
        print('%s (%d changes)' % (label, len(t)))
        print('   after last falling CLK edge:   ' + stats(t - lf, fs))
        print('   after last rising CLK edge:    ' + stats(t - lr, fs))
        print('   until next rising edge (setup): ' + stats(nr - t, fs))
    rel('data', in_disp, 'D5 DATA, display part')
    rel('keys', in_disp, 'D4 KEYS, display part (echo)')
    rel('keys', in_keys, 'D4 KEYS, key part')

    # key bits: when exactly is the bit present?
    found = 0
    for a, c in fr:
        kb = sig['keys'][c[:16]]
        if not kb.any(): continue
        pos = int(np.flatnonzero(kb)[0])
        k = sig['keys']
        start = c[pos] - 1
        while start > a - int(fs * 2e-5) and k[start]: start -= 1
        end = c[pos]
        while end < c[min(pos + 1, 95)] + int(fs * 2e-6) and k[end]: end += 1
        prev_edge = c[pos - 1] if pos else a
        if found < 3:
            print('Key bit position %d: D4 high from %+.0f ns to %+.0f ns relative to the sampling edge'
                  ' (previous edge at %+.0f ns, next at %+.0f ns)' % (
                      pos, ns(start + 1 - c[pos], fs), ns(end - c[pos], fs),
                      ns(prev_edge - c[pos], fs), ns(c[pos + 1] - c[pos], fs) if pos < 95 else float('nan')))
        found += 1
    if not found:
        print('No key press in the capture -> measure with a key press to get the key-bit window.')
    else:
        print('(%d frames with a key bit)' % found)
    print('\nReading: a line changing shortly after the RISING edge with a large setup until the next rising')
    print('edge is shifted on the rising edge and sampled by the other side on the next rising edge.')


# ---------------------------------------------------------------- direction
def analyse_richtung(sig, fs, seite):
    print('\n=== Direction of D4 (measuring point: %s side of the cut D4 wire) ===' % seite)
    fr = frames_from(sig)
    print('Frames with 96 clocks: %d' % len(fr))
    if len(fr) < 10: print('Too few frames - check wiring/channels.'); return
    k = sig['keys']; d = sig['data']
    toggles = int(np.count_nonzero(np.diff(k.astype(np.int8))))
    loop_ok = loop_n = 0; prev = None; keyframes = 0; texts = []
    for a, c in fr:
        kb, db = k[c], d[c]
        if prev is not None:
            loop_n += 1; loop_ok += int((kb[16:] == prev[16:]).all())
        prev = db
        if kb[:16].any(): keyframes += 1
        texts.append(make_frame(0, kb.tolist(), db.tolist()).text.replace('.', ''))
    changes = sum(1 for x, y in zip(texts, texts[1:]) if x != y)
    print('D4 level changes in total:             %d' % toggles)
    print('D4 = D5 of the previous frame (echo):  %d of %d frames' % (loop_ok, loop_n))
    print('Frames with a key bit on D4:           %d' % keyframes)
    print('Display texts: %s  (%d changes)' % (' -> '.join(dict.fromkeys(texts)), changes))
    print()
    aktiv = toggles > 100 and loop_ok > 0.9 * loop_n
    if seite == 'panel':
        if aktiv and keyframes:
            print('-> Echo AND key bits still arrive on the panel side: the PANEL drives D4 (measured).')
        elif aktiv:
            print('-> Panel side active (echo present), but no key bit: was a key pressed during the capture?')
        else:
            print('-> Panel side silent: the panel apparently does NOT drive D4. Check the cut/side.')
    else:
        if aktiv:
            print('-> D4 is active on the controller side despite the cut: the CONTROLLER drives D4?! Check the cut.')
        else:
            print('-> No signal on the controller side (open/pull-up): the controller does not drive D4 -> controller input.')
    if changes == 0:
        print('   The display did not change despite the key press: consistent with the controller reading keys via D4.')
    else:
        print('   The display changed. Was the key pressed while D4 was really cut?')


# ---------------------------------------------------------------- capture
def capture(driver, rate, seconds, name):
    os.makedirs(OUTDIR, exist_ok=True)
    out = os.path.join(OUTDIR, '%s_%s.sr' % (name, time.strftime('%Y%m%d-%H%M%S')))
    mult = {'k': 1e3, 'm': 1e6}.get(rate[-1].lower(), 1)
    n = int(float(rate.rstrip('kKmM')) * mult * seconds)
    cmd = ['sigrok-cli', '-d', driver, '--config', 'samplerate=%s' % rate,
           '--channels', ','.join('D%d' % i for i in range(8)), '--samples', str(n), '-o', out]
    print('Starting:', ' '.join(cmd))
    t0 = time.time()
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if r.returncode or not os.path.exists(out):
        raise SystemExit('sigrok-cli failed (%s): %s\nAt 24m USB may be too slow -> --rate 16m or 12m.'
                         % (r.returncode, (r.stderr or '').strip()[-300:]))
    print('Capture saved: %s (%.1f s)' % (os.path.relpath(out, HERE), time.time() - t0))
    return out

def ask(prompt):
    try: return input(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt): print(); raise SystemExit('Cancelled.')

SAFETY = """
Safety first
  - J7 pins 2 and 4 carry 12 V (measured 2026-12-12). With a 1:1 cable they land on analyzer
    inputs CH2/CH4 (D1/D3). Use single wires on pins 5-8 and 10 only.
  - Re-plug at the controller only with the spa switched off (mains voltage).
"""

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('modus', choices=['analyze', 'timing', 'direction', 'analyse', 'richtung'])
    ap.add_argument('datei', nargs='?', help='analyze only: capture (.sr/.zip)')
    ap.add_argument('--driver', default='fx2lafw')
    ap.add_argument('--rate')
    ap.add_argument('--seconds', '--sekunden', dest='sekunden', type=float)
    ap.add_argument('--channels', default='clk=D7,strobe=D6,data=D5,keys=D4')
    a = ap.parse_args()
    chmap = dict(x.split('=') for x in a.channels.split(','))
    a.modus = {'analyze': 'analyse', 'direction': 'richtung'}.get(a.modus, a.modus)

    if a.modus == 'analyse':
        if not a.datei: raise SystemExit('analyze needs a file.')
        sig, fs = load(a.datei, chmap); analyse_timing(sig, fs); return

    print(SAFETY)
    if a.modus == 'timing':
        rate, sec = a.rate or '24m', a.sekunden or 4
        print('Timing measurement (%s, %.0f s). Usual wiring, cut nothing.' % (rate, sec))
        print('During the capture press DISPLAY briefly twice (only changes the display).')
        ask('Enter = start capture. When "Starting:" appears, wait about 1 s, then press. ')
        path = capture(a.driver, rate, sec, 'timing')
        sig, fs = load(path, chmap); analyse_timing(sig, fs)
    else:
        rate, sec = a.rate or '8m', a.sekunden or 6
        print("""Direction measurement. Preparation (power off!):
  - Cut the D4 wire (KEYS) between controller and panel; all other wires stay connected.
  - Connect analyzer channel D4 to ONE side of the cut (panel or controller side).
  - Simpler alternative (used on 2026-12-12): unplug the panel and measure on the controller side.
  Ideally measure both sides one after the other (run the script twice).
  During the capture press DISPLAY briefly twice.""")
        seite = ''
        while seite not in ('p', 'c', 's'):
            seite = ask('Which side is analyzer D4 connected to? [p]anel / [c]ontroller: ')
        seite = 'panel' if seite == 'p' else 'controller'
        ask('Enter = start capture (after "Starting:" wait about 1 s, then press DISPLAY twice). ')
        path = capture(a.driver, rate, sec, 'richtung_' + seite)
        sig, fs = load(path, chmap); analyse_richtung(sig, fs, seite)
        print('\nAfterwards reconnect D4 (power off).')

if __name__ == '__main__':
    main()
