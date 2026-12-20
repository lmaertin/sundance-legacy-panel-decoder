#!/usr/bin/env python3
"""Builds the panel icons for the admin page as one inline SVG sprite (sundance_bridge/icons.h).

Sources (from the user's GIMP files, 2026-12-20):
  src/keys/<key>.png        panel keys as drawn on the spa (grey button with a dark outline, transparent outside)
  src/display/<symbol>.png  LCD symbols, black on white/transparent

Each picture is traced with potrace (vector paths, sharp at every zoom level):
  keys:    stacked grey layers inside the silhouette: base #dcddde, highlights #f6f6f6, greys #babcbe/#717375,
           outline #2a2a2b. Half-transparent edge pixels count as outline (the originals have light grey there,
           which shows as a bright halo on a dark page).
  display: dark pixels, trimmed, one path with fill=currentColor, so the symbols take the text colour.
All icons go into one SVG file (<symbol id="k_<key>"> / <symbol id="s_<symbol>">), stored gzipped in the
firmware and served as /i/icons.svg (cached), used with <svg><use href="/i/icons.svg?v=<fw>#k_warmer"/></svg>.
Measured 2026-12-20: 22 separate PNG requests were slow, the bridge reset 5-10 of them when 6 came at once;
the sprite inline in the page (64 KB page) took 1.5-3.5 s to send and dropped bus frames meanwhile.

Needs ImageMagick (`magick`) and potrace (`brew install potrace`).
Run after changing a source:  python3 firmware/icons/make_icons.py
"""
import gzip
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'src')
OUT = os.path.join(HERE, '..', 'sundance_bridge', 'icons.h')
KEY_W = 200   # keys are scaled to this width before tracing (shown 88 px wide)
SYM_H = 120   # symbols are scaled to this height before tracing (shown 18 px high)
UNIT = 1      # potrace output unit: coordinates in 1/UNIT px, integers

# key layers, drawn in this order: (fill, condition on luminance or None = whole silhouette)
# Grey layers are opened (morphology), so the anti-aliased seams along the outline do not become thin extra shapes.
KEY_LAYERS = [
    ('#dcddde', None, False),            # silhouette
    ('#f6f6f6', ('>', 0.91), False),     # highlights
    ('#babcbe', ('<', 0.80, 0.62), True),   # light grey band (Cooler arrow)
    ('#717375', ('<', 0.55, 0.36), True),   # mid grey band (Warmer arrow)
    ('#2a2a2b', ('<', 0.30), False),     # outline
]


def magick(*args):
    subprocess.run(['magick', *args], check=True)


def size(path):
    out = subprocess.run(['magick', 'identify', '-format', '%w %h', path], check=True, capture_output=True, text=True)
    return [int(v) for v in out.stdout.split()]


def trace(pbm):
    """potrace a PBM (black = shape). Returns the path data (potrace units: 1/UNIT px, y up)."""
    svg = subprocess.run(['potrace', '-b', 'svg', '--flat', '-u', str(UNIT), '-o', '-', pbm],
                         check=True, capture_output=True, text=True).stdout
    paths = re.findall(r'<path d="([^"]*)"', svg)
    return ' '.join(' '.join(p.split()) for p in paths)


def path(fill, d, h):
    return '<path fill="%s" transform="translate(0 %d) scale(%g -%g)" d="%s"/>' % (fill, h, 1 / UNIT, 1 / UNIT, d)


def build_key(src, tmp):
    base = os.path.join(tmp, 'k.png')
    # edge pixels (0 < alpha < 1) -> outline colour; then scale
    magick(src, '-channel', 'RGB', '-fx', 'a<0.999 ? 0.165 : u', '+channel',
           '-filter', 'Lanczos', '-resize', '%dx' % KEY_W, base)
    w, h = size(base)
    parts = []
    for fill, cond, opened in KEY_LAYERS:
        pbm = os.path.join(tmp, 'l.pbm')
        # white = inside: alpha > 0.5 (and the luminance condition), then negated (potrace traces black)
        args = [base, '(', '-clone', '0', '-alpha', 'extract', '-threshold', '50%', ')']
        if cond:
            op, t = cond[:2]
            args += ['(', '-clone', '0', '-background', 'black', '-alpha', 'remove', '-alpha', 'off',
                     '-colorspace', 'gray', '-threshold', '%d%%' % (t * 100)]
            if op == '<':
                args += ['-negate']
            args += [')', '-delete', '0', '-compose', 'multiply', '-composite']
            if len(cond) > 2:  # band: also lighter than cond[2]
                args += ['(', base, '-background', 'black', '-alpha', 'remove', '-alpha', 'off', '-colorspace', 'gray',
                         '-threshold', '%d%%' % (cond[2] * 100), ')', '-compose', 'multiply', '-composite']
        else:
            args += ['-delete', '0']
        if opened:
            args += ['-morphology', 'Open', 'Disk:2.5']
        magick(*args, '-negate', pbm)
        d = trace(pbm)
        if d:
            parts.append(path(fill, d, h))
    return w, h, ''.join(parts)


def build_sym(src, tmp):
    pbm = os.path.join(tmp, 's.pbm')
    magick(src, '-background', 'white', '-alpha', 'remove', '-alpha', 'off', '-colorspace', 'Gray', '-trim', '+repage',
           '-filter', 'Lanczos', '-resize', 'x%d' % SYM_H, '-threshold', '50%', pbm)
    w, h = size(pbm)
    return w, h, path('currentColor', trace(pbm), h)


def main():
    symbols = []
    with tempfile.TemporaryDirectory() as tmp:
        for kind, fn, prefix in (('keys', build_key, 'k_'), ('display', build_sym, 's_')):
            for name in sorted(os.listdir(os.path.join(SRC, kind))):
                if not name.endswith('.png'):
                    continue
                w, h, body = fn(os.path.join(SRC, kind, name), tmp)
                symbols.append('<symbol id="%s%s" viewBox="0 0 %d %d">%s</symbol>' % (prefix, name[:-4], w, h, body))
    sprite = ('<svg xmlns="http://www.w3.org/2000/svg">' + ''.join(symbols) + '</svg>').encode()
    gz = gzip.compress(sprite, 9, mtime=0)
    lines = ['// Generated by firmware/icons/make_icons.py - do not edit.',
             '// Panel key (#k_<key>) and LCD symbol (#s_<symbol>) icons: one SVG sprite, gzipped, served as /i/icons.svg.',
             '#pragma once', '#include <stddef.h>', '#include <stdint.h>', '', 'namespace icons {', '',
             'static const uint8_t kSpriteGz[%d] = {' % len(gz)]
    for k in range(0, len(gz), 24):
        lines.append('  ' + ','.join(str(b) for b in gz[k:k + 24]) + ',')
    lines += ['};', '', '}  // namespace icons', '']
    with open(OUT, 'w') as f:
        f.write('\n'.join(lines))
    print('%d icons, sprite %.1f KB, gzipped %.1f KB -> %s' % (len(symbols), len(sprite) / 1024, len(gz) / 1024,
                                                              os.path.relpath(OUT)))


if __name__ == '__main__':
    sys.exit(main())
