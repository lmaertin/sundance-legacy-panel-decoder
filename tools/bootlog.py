#!/usr/bin/env python3
"""Long-term logger of the panel bus, e.g. for the spa's boot sequence. Read-only.

Logs with wall-clock time (not sample time):
  - bus silent / active again (spa switched off and on)
  - every change of the 4-digit display
  - every key press
  - every symbol bit (bytes 0-5) that changes stably, named from the profile
  - raw bytes with every display change
  - markers: type text + Enter (e.g. "pump running"), Enter alone = "MARK"
If the analyzer drops off USB or sigrok-cli exits, it reconnects automatically.

Usage:   python3 tools/bootlog.py [--minutes 30] [--channels clk=D7,strobe=D6,data=D5,keys=D4]
Output:  screen + recordings/boot/boot_YYYYMMDD-HHMMSS.log ; stop with Ctrl-C or after --minutes.
"""
import argparse, json, os, queue, re, subprocess, sys, threading, time
from collections import deque
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sundance_client import Extractor, bitval, sym_bits, CH_LIVE   # same decoding as the client

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Symbols worth flagging in the log. The circulation pump itself has no symbol and is not visible
# on the bus (measured 2026-12-12); the filter-cycle symbol is still unknown.
FLAG = ('cycle_running',)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--minutes', '--minuten', dest='minutes', type=float, default=30)
    ap.add_argument('--channels', default=CH_LIVE)
    ap.add_argument('--driver', default='fx2lafw')
    ap.add_argument('--rate', default='8m')
    ap.add_argument('--profile', default=os.path.join(HERE, 'sundance_profile.json'))
    a = ap.parse_args()

    bits = {r: int(re.sub(r'\D', '', c)) for r, c in (x.split('=') for x in a.channels.split(','))}
    fs = float(a.rate.rstrip('kKmM')) * {'k': 1e3, 'm': 1e6}.get(a.rate[-1].lower(), 1)
    prof = json.load(open(a.profile, encoding='utf-8')) if os.path.exists(a.profile) else {}
    keys = {int(k): v for k, v in prof.get('keys', {}).items()}
    syms = prof.get('symbols', {})
    bitname = {}
    for n, d in syms.items():
        for b, i, on in sym_bits(d): bitname[(b, i)] = (n, on)

    os.makedirs(os.path.join(HERE, 'recordings', 'boot'), exist_ok=True)
    path = os.path.join(HERE, 'recordings', 'boot', 'boot_%s.log' % time.strftime('%Y%m%d-%H%M%S'))
    logf = open(path, 'w', encoding='utf-8')
    t_start = time.time()

    def log(msg):
        line = '%s  %7.1fs  %s' % (time.strftime('%H:%M:%S'), time.time() - t_start, msg)
        print(line, flush=True); logf.write(line + '\n'); logf.flush()

    # markers from the keyboard
    marks = queue.Queue()
    def reader():
        for line in sys.stdin: marks.put(line.strip() or 'MARK')
    threading.Thread(target=reader, daemon=True).start()

    log('Start. Log: %s' % os.path.relpath(path, HERE))
    log('Channels %s. Marker: text + Enter. Stop: Ctrl-C.' % a.channels)
    log('Flagged symbols: %s' % ', '.join(n + ('' if n in syms else ' [not learned yet]') for n in FLAG))

    hist = {(b, i): deque(maxlen=12) for b in range(6) for i in range(8)}
    stable, last_text, last_keys, last_raw = {}, None, (), None
    cand = []
    last_frame = None; still = False; t_end = t_start + a.minutes * 60
    cmd = ['sigrok-cli', '-d', a.driver, '--config', 'samplerate=%s' % a.rate,
           '--channels', ','.join('D%d' % i for i in range(8)), '--continuous', '-O', 'binary']
    try:
        while time.time() < t_end:
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
            ex = Extractor(fs, bits); got = 0
            os.set_blocking(p.stdout.fileno(), False)
            while time.time() < t_end:
                while not marks.empty(): log('>>> %s' % marks.get())
                try: data = p.stdout.read(1 << 18)
                except BlockingIOError: data = b''
                if data is None: data = b''
                if not data:
                    if p.poll() is not None: break
                    time.sleep(0.02)
                else:
                    got += len(data)
                    for f in ex.feed(np.frombuffer(data, np.uint8)):
                        now = time.time()
                        if still or last_frame is None:
                            log('BUS ACTIVE (frames arriving%s)' % (', after %.1f s of silence' % (now - last_frame) if last_frame else ''))
                            still = False
                        last_frame = now
                        txt = f.text.replace('.', '')     # dot missing in about 20 % of frames
                        if txt != last_text:
                            if cand and cand[0] == txt:
                                cand[1].append(f)
                                if len(cand[1]) >= 4:
                                    g = max(cand[1], key=lambda x: x.text.count('.'))
                                    log('Display: %-6s  (raw %s)' % (g.text, ' '.join('%02X' % x for x in g.data)))
                                    last_text = txt
                            else: cand[:] = [txt, [f]]
                        if f.keys != last_keys:
                            for k in set(f.keys) - set(last_keys): log('Key %s pressed' % keys.get(k, 'pos%d' % k))
                            last_keys = f.keys
                        for (b, i), h in hist.items():
                            h.append(bitval(f.data, b, i))
                            if len(h) < 12: continue
                            v = 1 if sum(h) >= 11 else 0 if sum(h) <= 1 else None
                            if v is None or stable.get((b, i)) == v: continue
                            if (b, i) in stable:
                                n, on = bitname.get((b, i), (None, None))
                                state = '' if n is None else ('  -> %s %s' % (n, 'ON' if v == on else 'OFF'))
                                hint = '   *** %s ***' % n.upper() if n in FLAG else ''
                                log('byte %d bit %d  %d -> %d%s%s' % (b, i, 1 - v, v, state, hint))
                            stable[(b, i)] = v
                if last_frame and not still and time.time() - last_frame > 1.0:
                    log('BUS SILENT (no frames for %.1f s - spa off?)' % (time.time() - last_frame)); still = True
            if p.poll() is None: p.terminate()
            if time.time() < t_end:
                log('sigrok-cli exited (%d bytes) - analyzer gone? Retrying in 3 s ...' % got)
                time.sleep(3)
    except KeyboardInterrupt:
        pass
    finally:
        try: p.terminate()
        except Exception: pass
        log('End.')
        logf.close()
        print('Log saved: %s' % path)


if __name__ == '__main__':
    main()
