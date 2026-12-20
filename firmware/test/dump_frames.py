#!/usr/bin/env python3
"""Recording (.sr/.zip) -> text file for test_host: raw bits and the Python client's decoding per frame.

Line: t_ms DATA96 KEYS96 |text|rotated|inverted|bytes(hex)
Usage: .venv/bin/python firmware/test/dump_frames.py RECORDING [clk=D7,strobe=D6,data=D5,keys=D4] > frames.txt
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'tools'))
import numpy as np, sundance_client as sc

path = sys.argv[1]
ch = dict(kv.split('=') for kv in (sys.argv[2] if len(sys.argv) > 2 else 'clk=D7,strobe=D6,data=D5,keys=D4').split(','))
bits = {k: int(v[1:]) for k, v in ch.items()}
raw, fs, _ = sc.load_sr(path)
stb = (raw >> bits['strobe']) & 1; clk = (raw >> bits['clk']) & 1
sr = np.flatnonzero((stb[1:] == 1) & (stb[:-1] == 0)) + 1
cr = np.flatnonzero((clk[1:] == 1) & (clk[:-1] == 0)) + 1
for a, e in zip(sr[:-1], sr[1:]):
    i0, i1 = np.searchsorted(cr, [a, e]); idx = cr[i0:i1]
    if len(idx) != 96: continue
    k = ((raw[idx] >> bits['keys']) & 1).tolist(); d = ((raw[idx] >> bits['data']) & 1).tolist()
    f = sc.make_frame(a / fs, k, d)
    print('%d %s %s |%s|%d|%d|%s' % (int(a / fs * 1000), ''.join(map(str, d)), ''.join(map(str, k)),
          f.text, f.rotated, f.inverted, ''.join('%02X' % b for b in f.data)))
