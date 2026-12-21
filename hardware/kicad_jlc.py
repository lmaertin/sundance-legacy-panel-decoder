#!/usr/bin/env python3
"""PCB Rev 1 of the Sundance bridge for manufacturing (e.g. JLCPCB; 2 layers, through-hole parts only),
same circuit as the perfboard build. Measuring is done on the analyzer port J3.

Parts and nets come from hardware/perfboard.py (sections up to "# ---- SVG"); the placement here
is new (PLACE, in mm from the top left corner of the placement area). Nothing sits under the Pico or the
LAN module, so both can be soldered in without sockets; R1-R8, C1, C2 and D1 are in two rows below the Pico.
Tracks are laid by a simple grid router (0.635 mm, 2 layers, vias), GND in addition as a plane on both layers.

Run (KiCad's Python with pcbnew), e.g. on macOS:
  STAGE=route /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 \
      hardware/kicad_jlc.py
STAGE=place (default) only places the parts and saves; STAGE=route also routes, fills and labels.
Output: hardware/kicad_jlc/sundance_bridge.kicad_pcb (+ .kicad_pro)
"""
import heapq, math, os, sys
import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'kicad_jlc')
LIB = os.environ.get('KICAD_FP_DIR') or next(
    p for p in (os.path.expanduser('~/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints'),
                '/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints',
                '/usr/share/kicad/footprints') if os.path.isdir(p))
OLD = os.path.join(HERE, 'kicad')                       # custom footprint U4 + 3D model from there (kicad_perfboard.py)

src = open(os.path.join(HERE, 'perfboard.py'), encoding='utf-8').read()
cut = src.index('# ---------------------------------------------------------------- SVG')
g = {'__file__': os.path.join(HERE, 'perfboard.py'), '__name__': 'perfboard_data'}
exec(compile(src[:cut], 'perfboard.py', 'exec'), g)
C, N = g['C'], g['N']

# Pico: connect all GND pins the router can reach. The GND pins are connected on the Pico,
# so each single one may stay open as long as at least MIN_PICO_GND are connected.
OPTIONAL_GND = set()
MIN_PICO_GND = 3
for p in (3, 8, 13, 18, 23, 28, 33, 38):
    if ('U3', p) not in N['GND']: N['GND'].append(('U3', p))
    OPTIONAL_GND.add(('U3', str(p)))

W0, H0 = 80.0, float(os.environ.get('BOARD_H', '49.0'))  # placement area in mm (47.5 could not be routed completely)
# Default: hole pattern 77 x 68 mm of the enclosures Hammond 1554F (reichelt 1554FGY) and Gainta G212;
# a 3D-printed enclosure uses the same pattern. 'corners' = earlier variant 94 x 52 mm with corner holes.
VARIANT = os.environ.get('VARIANT', 'enclosure')
if VARIANT == 'corners':          # holes in the corners, margin left/right
    MX, MT, MB = 7.0, 3.0, 0.0    # no margin at the bottom: the RJ45 jack of the LAN module sticks out
else:                             # Hammond 1554F / Gainta G212: M3 inserts 77 x 68 mm
    # placement area moved up: room below the RJ45 jack for plug and cable.
    # Limit at the top: M3 screw head (about 5.5 mm) at the upper holes next to J1/J2.
    MT = float(os.environ.get('MARGIN_TOP', '7.0'))
    MX, MB = 2.0, 27.0 - MT
W, H = W0 + 2 * MX, H0 + MT + MB  # board in mm
if VARIANT == 'corners':
    HOLES = [(3.5, 3.5), (W - 3.5, 3.5), (3.5, H - 3.5), (W - 3.5, H - 3.5)]
else:
    HOLES = [(W / 2 + dx, H / 2 + dy) for dy in (-34.0, 34.0) for dx in (-38.5, 38.5)]
OX, OY = 100.0, 100.0             # top left corner in KiCad coordinates
G = 0.635                         # router grid
def V(x, y): return pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))

def same(c): return {p: str(p) for p in C[c]['pins']}
FP = {
    'J1': ('Connector_IDC', 'IDC-Header_2x05_P2.54mm_Vertical', same('J1')),
    'J2': ('Connector_IDC', 'IDC-Header_2x05_P2.54mm_Vertical', same('J2')),
    'J3': ('Connector_IDC', 'IDC-Header_2x05_P2.54mm_Vertical', same('J3')),
    'U1': ('Package_DIP', 'DIP-16_W7.62mm_Socket', same('U1')),
    'U2': ('Package_DIP', 'DIP-14_W7.62mm_Socket', same('U2')),
    'D1': ('Diode_THT', 'D_DO-41_SOD81_P7.62mm_Horizontal', {'K': '1', 'A': '2'}),
    'PS1': ('Converter_DCDC', 'Converter_DCDC_RECOM_R-78E-0.5_THT', {'VIN': '1', 'GND': '2', 'VOUT': '3'}),
    'PS2': ('Converter_DCDC', 'Converter_DCDC_RECOM_R-78E-0.5_THT', {'VIN': '1', 'GND': '2', 'VOUT': '3'}),
    'JP1': ('Connector_PinHeader_2.54mm', 'PinHeader_1x03_P2.54mm_Vertical', {'G': '1', 'C': '2', 'P': '3'}),
    'JP2': ('Connector_PinHeader_2.54mm', 'PinHeader_1x02_P2.54mm_Vertical', {1: '1', 2: '2'}),
    'C1': ('Capacitor_THT', 'C_Disc_D3.0mm_W1.6mm_P2.50mm', same('C1')),
    'C2': ('Capacitor_THT', 'C_Disc_D3.0mm_W1.6mm_P2.50mm', same('C2')),
    'C3': ('Capacitor_THT', 'CP_Radial_D5.0mm_P2.50mm', same('C3')),
    'C4': ('Capacitor_THT', 'CP_Radial_D5.0mm_P2.50mm', same('C4')),
    'C5': ('Capacitor_THT', 'CP_Radial_D5.0mm_P2.50mm', same('C5')),
    'F1': ('Capacitor_THT', 'C_Disc_D7.5mm_W2.5mm_P5.00mm', same('F1')),
    'U3': ('Module', 'RaspberryPi_Pico_Common_THT', same('U3')),
    'U4': (None, 'Joy-IT_SBC-USR-ES1_W5500_Socket', same('U4')),
}
for r in ('R1', 'R2', 'R3', 'R4', 'R5', 'R6', 'R7', 'R8'):
    FP[r] = ('Resistor_THT', 'R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal', same(r))
VALUE = {'J1': 'SPA (J7)', 'J2': 'PANEL', 'J3': 'ANALYZER', 'U1': 'CD4050B', 'U2': '74HCT32', 'U3': 'Pico 2 WH',
         'D1': '1N5817', 'PS1': 'R-78E5.0-0.5', 'PS2': 'R-78E3.3-0.5', 'JP1': 'G-C inject / C-P read',
         'JP2': 'VSYS from spa', 'U4': 'W5500 SBC-USR-ES1', 'C1': '100n', 'C2': '100n', 'C3': '10u',
         'C4': '10u', 'C5': '10u', 'F1': 'RXEF020', 'R7': '10k', 'R8': '1k'}
for r in ('R1', 'R2', 'R3', 'R4', 'R5', 'R6'): VALUE[r] = '100'

# placement: name -> (rotation in degrees, left, top) of the courtyard box in mm from the placement area corner.
PLACE = {
    # SPA CTRL and SPA PANEL stacked on the left (one cable exit in the enclosure), analyzer top right
    # (usually empty in operation)
    'J1': (270, 0.5, 0.9), 'PS2': (0, 22.4, 0.6), 'C5': (0, 35.0, 1.0), 'PS1': (0, 41.3, 0.6),
    'F1': (90, 54.0, 0.8), 'J3': (270, 58.05, 0.9),
    # middle row
    'J2': (270, 0.5, 12.0), 'U2': (90, 22.4, 11.4), 'JP2': (90, 41.4, 11.4), 'JP1': (90, 41.4, 15.6),
    'C3': (0, 50.6, 11.4), 'C4': (0, 50.6, 17.6), 'U1': (90, 56.8, 11.4),
    # bottom: LAN module on the left (jack sticks out 3.5 mm at the bottom), Pico on the right (USB at the right edge)
    'U4': (0, None, None), 'U3': (270, None, None),
}

def load(name):
    lib, fpname, pmap = FP[name]
    path = os.path.join(OLD, 'sundance_adapter.pretty') if lib is None else os.path.join(LIB, lib + '.pretty')
    fp = pcbnew.FootprintLoad(path, fpname)
    if fp is None: sys.exit('footprint %s not found (run kicad_perfboard.py first for U4)' % fpname)
    return fp, pmap

def bbox(fp):
    b = fp.GetCourtyard(pcbnew.F_CrtYd).BBox()
    return (pcbnew.ToMM(b.GetX()), pcbnew.ToMM(b.GetY()), pcbnew.ToMM(b.GetRight()), pcbnew.ToMM(b.GetBottom()))

def put(fp, rot, left, top):
    """Put the courtyard corner at (left, top), then move pad 1 onto the router grid."""
    fp.SetOrientationDegrees(rot)
    fp.SetPosition(V(0, 0))
    fp.BuildCourtyardCaches()
    x0, y0, _, _ = bbox(fp)
    fp.SetPosition(V(OX + MX + left - x0, OY + MT + top - y0))
    p1 = sorted(fp.Pads(), key=lambda p: p.GetNumber())[0].GetPosition()
    px, py = pcbnew.ToMM(p1.x), pcbnew.ToMM(p1.y)
    dx = round((px - OX) / G) * G + OX - px
    dy = round((py - OY) / G) * G + OY - py
    q = fp.GetPosition()
    fp.SetPosition(pcbnew.VECTOR2I(q.x + pcbnew.FromMM(dx), q.y + pcbnew.FromMM(dy)))
    fp.BuildCourtyardCaches()

def socket_courtyard(fp, rows):
    """Courtyard of a plug-in module only around its headers (rows: lists of pad numbers)."""
    for item in fp.GraphicalItems():           # move the old box to Fab (removing it crashes KiCad 10)
        if item.GetLayer() == pcbnew.F_CrtYd: item.SetLayer(pcbnew.F_Fab)
    for row in rows:
        ps = [fp.FindPadByNumber(str(n)).GetPosition() for n in row]
        xs = [pcbnew.ToMM(p.x) for p in ps]; ys = [pcbnew.ToMM(p.y) for p in ps]
        m = 1.6
        x0, y0, x1, y1 = min(xs) - m, min(ys) - m, max(xs) + m, max(ys) + m
        o = fp.GetPosition(); ox, oy = pcbnew.ToMM(o.x), pcbnew.ToMM(o.y)
        pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        for a, b in zip(pts, pts[1:] + pts[:1]):
            sh = pcbnew.PCB_SHAPE(fp, pcbnew.SHAPE_T_SEGMENT)
            sh.SetLayer(pcbnew.F_CrtYd); sh.SetWidth(pcbnew.FromMM(0.05))
            sh.SetStart(V(*a)); sh.SetEnd(V(*b))
            fp.Add(sh)
    fp.BuildCourtyardCaches()

# ---------------------------------------------------------------- board
board = pcbnew.BOARD()
nets = {}
for n in N:
    ni = pcbnew.NETINFO_ITEM(board, n); board.Add(ni); nets[n] = ni
fps = {}
for name in C:
    fp, pmap = load(name)
    board.Add(fp)
    fp.SetReference(name); fp.SetValue(VALUE.get(name, name))
    fp.Value().SetVisible(False)
    fps[name] = (fp, pmap)
    for n, members in N.items():
        for (c, p) in members:
            if c == name: fp.FindPadByNumber(pmap[p]).SetNet(nets[n])

for name, (rot, left, top) in PLACE.items():
    if left is not None: put(fps[name][0], rot, left, top)

# LAN module bottom left, lower edge of the module board at the placement edge (jack sticks out)
u4 = fps['U4'][0]
put(u4, 0, 0.5, 0)
x0, y0, x1, y1 = bbox(u4)
put(u4, 0, 0.5, H0 + 3.75 - (y1 - y0))
# Pico bottom right, USB to the right
u3 = fps['U3'][0]
u3.SetOrientationDegrees(PLACE['U3'][0])
u3.SetPosition(V(0, 0))
u3.BuildCourtyardCaches()
x0, y0, x1, y1 = bbox(u3)
put(u3, PLACE['U3'][0], W0 - 0.5 - (x1 - x0), H0 - 0.5 - (y1 - y0))
socket_courtyard(u3, [range(1, 21), range(21, 41)])

# Pico pad extent
pads = {n: u3.FindPadByNumber(str(n)).GetPosition() for n in (1, 20, 21, 40)}
px0 = min(pcbnew.ToMM(p.x) for p in pads.values()) - OX
px1 = max(pcbnew.ToMM(p.x) for p in pads.values()) - OX
py0 = min(pcbnew.ToMM(p.y) for p in pads.values()) - OY
py1 = max(pcbnew.ToMM(p.y) for p in pads.values()) - OY
# Nothing under the Pico and the LAN module, so both can be soldered in directly without sockets.
# The small parts sit in two rows below the Pico.
pico_bottom = max(pcbnew.ToMM(p.y) for p in pads.values()) - OY + 1.6   # lower edge of the header
BELOW = [  # (part, rotation, left relative to the Pico's lower left, row)
    ('R1', 0, 0.0, 0), ('R2', 0, 11.0, 0), ('R3', 0, 22.0, 0), ('R4', 0, 33.0, 0),
    ('C1', 0, 44.0, 0), ('C2', 0, 48.9, 0),
    # lower row starts with D1 right of the RJ45 jack (not below it: room for large plugs)
    ('D1', 0, -1.6, 1), ('R5', 0, 9.6, 1), ('R6', 0, 20.4, 1), ('R7', 0, 31.2, 1), ('R8', 0, 42.0, 1),
]
ROW_DY = 4.8   # room for the reference below each resistor
for name, rot, l, row in BELOW:
    put(fps[name][0], rot, px0 - MX - 2.0 + l, pico_bottom - MT + 0.4 + row * ROW_DY)

# M3 mounting holes (no copper; nut/screw head rest on the solder mask)
for k, (hx, hy) in enumerate(HOLES):
    hfp = pcbnew.FootprintLoad(os.path.join(LIB, 'MountingHole.pretty'), 'MountingHole_3.2mm_M3')
    board.Add(hfp); hfp.SetReference('H%d' % (k + 1)); hfp.Reference().SetVisible(False)
    hfp.SetValue('M3'); hfp.Value().SetVisible(False)
    hfp.SetPosition(V(OX + hx, OY + hy))
    fps['H%d' % (k + 1)] = (hfp, {})

# outline
pts = [(0, 0), (W, 0), (W, H), (0, H)]
for a, b in zip(pts, pts[1:] + pts[:1]):
    s = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
    s.SetStart(V(OX + a[0], OY + a[1])); s.SetEnd(V(OX + b[0], OY + b[1]))
    s.SetLayer(pcbnew.Edge_Cuts); s.SetWidth(pcbnew.FromMM(0.1)); board.Add(s)

# check courtyard overlaps (before routing)
boxes = {n: bbox(f) for n, (f, _) in fps.items()}
bad = []
names = list(boxes)
for i, a in enumerate(names):
    for b in names[i + 1:]:
        if a in ('U3',) or b in ('U3',): continue
        A, B = boxes[a], boxes[b]
        if A[0] < B[2] and B[0] < A[2] and A[1] < B[3] and B[1] < A[3]: bad.append((a, b))
for n, b in boxes.items():
    print('%-4s x %6.1f..%6.1f  y %6.1f..%6.1f' % (n, b[0] - OX, b[2] - OX, b[1] - OY, b[3] - OY))
print('overlaps (without Pico):', bad)

os.makedirs(OUT, exist_ok=True)
STAGE = os.environ.get('STAGE', 'place')
if STAGE == 'place':
    pcbnew.SaveBoard(os.path.join(OUT, 'sundance_bridge.kicad_pcb'), board)
    sys.exit(0)

# ---------------------------------------------------------------- Router
# Grid G on both layers. Cell state: 0 free, >0 net, -1 blocked.
# Clearances: track at most 0.4 mm wide, clearance 0.2 mm -> tracks on neighbouring grid lines
# (0.635 mm) are allowed; pads block cells closer than 0.4 mm to their edge for other nets,
# vias (0.6/0.3 mm) need free 4-neighbours and 0.5 mm clearance to every pad.
POWER = {'GND', '3V3', '3V3_ETH', '5V', 'VSYS', 'VSYS_D', '12V', '12V_F', 'J7_1_5V', 'J7_3_5V', 'J7_4_12V', 'J7_9_GND'}
TW_SIG, TW_PWR, VIA_D, VIA_H = 0.3, 0.4, 0.6, 0.3
NX, NY = int(W / G) + 1, int(H / G) + 1
NID = {n: i + 1 for i, n in enumerate(N)}
NAME = {v: k for k, v in NID.items()}

def rect_dist(x, y, r):
    dx = max(r[0] - x, 0, x - r[2]); dy = max(r[1] - y, 0, y - r[3])
    return math.hypot(dx, dy)

PADS = []   # (net id, rect in mm relative to the board, part, pad)
for name, (fp, pmap) in fps.items():
    for p in fp.Pads():
        b = p.GetBoundingBox()
        r = (pcbnew.ToMM(b.GetX()) - OX, pcbnew.ToMM(b.GetY()) - OY,
             pcbnew.ToMM(b.GetRight()) - OX, pcbnew.ToMM(b.GetBottom()) - OY)
        n = p.GetNetname()
        PADS.append((NID.get(n, -1), r, name, p.GetNumber()))

# keep-out areas of the footprints (Pico: no tracks under the Wi-Fi antenna)
KEEPOUT = []
for name, (fp, pmap) in fps.items():
    for z in fp.Zones():
        if z.GetIsRuleArea():
            b = z.GetBoundingBox()
            KEEPOUT.append((pcbnew.ToMM(b.GetX()) - OX, pcbnew.ToMM(b.GetY()) - OY,
                            pcbnew.ToMM(b.GetRight()) - OX, pcbnew.ToMM(b.GetBottom()) - OY))
print('keep-out areas:', [tuple(round(v, 1) for v in r) for r in KEEPOUT])

def base_grid():
    own = [[0] * (NX * NY) for _ in range(2)]
    via = [0] * (NX * NY)
    padcells = {}
    for k, (nid, r, comp, num) in enumerate(PADS):
        i0, i1 = max(0, int((r[0] - 0.6) / G)), min(NX - 1, int((r[2] + 0.6) / G) + 1)
        j0, j1 = max(0, int((r[1] - 0.6) / G)), min(NY - 1, int((r[3] + 0.6) / G) + 1)
        cells = []
        for j in range(j0, j1 + 1):
            for i in range(i0, i1 + 1):
                d = rect_dist(i * G, j * G, r)
                c = j * NX + i
                if d < 0.5: via[c] = -1
                if d < 0.4:
                    for L in (0, 1):
                        if own[L][c] == 0: own[L][c] = nid
                        elif own[L][c] != nid: own[L][c] = -1
                if d == 0: cells.append(c)
        padcells[k] = cells
    for j in range(NY):
        for i in range(NX):
            x, y = i * G, j * G
            e = min(x, y, W - x, H - y)
            c = j * NX + i
            if e < 0.8:
                own[0][c] = own[1][c] = -1
            if e < 0.9: via[c] = -1
            if any(r[0] - 0.4 <= x <= r[2] + 0.4 and r[1] - 0.4 <= y <= r[3] + 0.4 for r in KEEPOUT):
                own[0][c] = own[1][c] = -1; via[c] = -1
    return own, via, padcells

DIRS = [(1, 0, 1.0), (1, 1, 1.414), (0, 1, 1.0), (-1, 1, 1.414),
        (-1, 0, 1.0), (-1, -1, 1.414), (0, -1, 1.0), (1, -1, 1.414)]
VIA_COST = 8.0
BEND_F = float(os.environ.get('BEND_F', '1.0'))   # factor for the bend penalty (0 = off)
BEND = {k: v * BEND_F for k, v in {0: 0.0, 1: 0.6, 2: 1.5, 3: 4.0, 4: 9.0}.items()}   # 45/90/135 degree bends cost extra

def astar(own, via, nid, sources, targets, tx, ty):
    """sources/targets: sets of (layer, cell). State (layer, cell, direction); returns a (layer, cell) path."""
    ok = (0, nid)
    best = {}
    pq = []
    for L, c in sources:
        st = (L, c, 8)
        best[st] = 0.0
        heapq.heappush(pq, (math.hypot(c % NX - tx, c // NX - ty), 0.0, st))
    prev = {}
    while pq:
        f, gc, st = heapq.heappop(pq)
        if gc > best.get(st, 1e18): continue
        L, c, d0 = st
        if (L, c) in targets:
            path = [(L, c)]
            while st in prev:
                st = prev[st]
                if (st[0], st[1]) != path[-1]: path.append((st[0], st[1]))
            return path[::-1]
        i, j = c % NX, c // NX
        for d, (di, dj, cost) in enumerate(DIRS):
            ii, jj = i + di, j + dj
            if not (0 <= ii < NX and 0 <= jj < NY): continue
            cc = jj * NX + ii
            if own[L][cc] not in ok: continue
            if di and dj and (own[L][j * NX + ii] not in ok or own[L][jj * NX + i] not in ok): continue
            if d0 != 8:
                k = abs(d - d0) % 8; k = min(k, 8 - k)
                cost += BEND[k]
            t = (L, cc, d)
            ng = gc + cost
            if ng < best.get(t, 1e18):
                best[t] = ng; prev[t] = st
                heapq.heappush(pq, (ng + math.hypot(ii - tx, jj - ty), ng, t))
        if via[c] in (0, nid) and own[1 - L][c] in ok:
            if all(own[LL][nb] in ok for LL in (0, 1) for nb in (c - 1, c + 1, c - NX, c + NX)
                   if 0 <= nb < NX * NY):
                t = (1 - L, c, 8)
                ng = gc + VIA_COST
                if ng < best.get(t, 1e18):
                    best[t] = ng; prev[t] = st
                    heapq.heappush(pq, (ng + math.hypot(i - tx, j - ty), ng, t))
    return None

def commit(own, via, nid, path):
    for (L, c), (L2, c2) in zip(path, path[1:]):
        if L != L2:   # via: reserve the neighbours
            for LL in (0, 1):
                for nb in (c, c - 1, c + 1, c - NX, c + NX):
                    if 0 <= nb < NX * NY and own[LL][nb] == 0: own[LL][nb] = nid
            via[c] = nid
            continue
        i, j, i2, j2 = c % NX, c // NX, c2 % NX, c2 // NX
        if i != i2 and j != j2:   # diagonal: reserve both side cells
            for sc in (j * NX + i2, j2 * NX + i):
                if own[L][sc] == 0: own[L][sc] = nid
    for L, c in path:
        if own[L][c] == 0: own[L][c] = nid

def route_all(order):
    own, via, padcells = base_grid()
    result, failed = {}, []
    for n in order:
        nid = NID[n]
        pk = [k for k, p in enumerate(PADS) if p[0] == nid]
        if len(pk) < 2: continue
        centre = {k: ((PADS[k][1][0] + PADS[k][1][2]) / 2, (PADS[k][1][1] + PADS[k][1][3]) / 2) for k in pk}
        # Prim: grow the tree from the first pad, always to the nearest unconnected pad
        conn = {pk[0]}
        tree = {(L, c) for c in padcells[pk[0]] for L in (0, 1)}
        paths = []
        rest = set(pk[1:])
        while rest:
            k = min(rest, key=lambda k: min(math.dist(centre[k], centre[m]) for m in conn))
            tgt = {(L, c) for c in padcells[k] for L in (0, 1)}
            tx, ty = centre[k][0] / G, centre[k][1] / G
            path = astar(own, via, nid, tree, tgt, tx, ty)
            rest.discard(k)
            if path is None:
                failed.append((n, PADS[k][2], PADS[k][3]))
                continue
            commit(own, via, nid, path)
            paths.append(path)
            conn.add(k)
            tree |= set(path) | tgt
        result[n] = paths
    return result, failed

def net_len(n):
    pts = [((p[1][0] + p[1][2]) / 2, (p[1][1] + p[1][3]) / 2) for p in PADS if p[0] == NID[n]]
    if len(pts) < 2: return 0
    return max(math.dist(a, b) for a in pts for b in pts)

order = sorted([n for n in N if n != 'GND'], key=net_len) + ['GND']
best = None
for attempt in range(8):
    res, failed = route_all(order)
    sig_failed = [f for f in failed if f[0] != 'GND']
    print('attempt %d: %d connections open %s' % (attempt + 1, len(failed), failed[:8]))
    if best is None or len(failed) < len(best[1]): best = (res, failed, list(order))
    if not failed: break
    first = []
    for f in failed:
        if f[0] not in first: first.append(f[0])
    order = first + [n for n in order if n not in first]
    if 'GND' in order: order.remove('GND'); order.append('GND')
res, failed, order = best

# write tracks and vias into the board
def xy(c): return (OX + (c % NX) * G, OY + (c // NX) * G)
nseg = nvia = 0
for n, paths in res.items():
    w = TW_PWR if n in POWER else TW_SIG
    for path in paths:
        # merge consecutive steps on the same layer and in the same direction into one track
        k = 0
        while k < len(path) - 1:
            L, c = path[k]
            if path[k + 1][0] != L:
                v = pcbnew.PCB_VIA(board)
                v.SetPosition(V(*xy(c))); v.SetWidth(pcbnew.FromMM(VIA_D)); v.SetDrill(pcbnew.FromMM(VIA_H))
                v.SetNet(nets[n]); board.Add(v); nvia += 1
                k += 1
                continue
            d = (path[k + 1][1] % NX - c % NX, path[k + 1][1] // NX - c // NX)
            m = k + 1
            while m + 1 < len(path) and path[m + 1][0] == L and \
                    (path[m + 1][1] % NX - path[m][1] % NX, path[m + 1][1] // NX - path[m][1] // NX) == d:
                m += 1
            t = pcbnew.PCB_TRACK(board)
            t.SetStart(V(*xy(c))); t.SetEnd(V(*xy(path[m][1])))
            t.SetWidth(pcbnew.FromMM(w)); t.SetLayer(pcbnew.F_Cu if L == 0 else pcbnew.B_Cu)
            t.SetNet(nets[n]); board.Add(t); nseg += 1
            k = m
for n, comp, num in failed:   # extra Pico GND pins that cannot be reached stay unconnected
    if n == 'GND' and (comp, num) in OPTIONAL_GND:
        fps[comp][0].FindPadByNumber(num).SetNetCode(0)
        print('  %s pin %s stays unconnected (extra GND pin)' % (comp, num))
failed = [f for f in failed if not (f[0] == 'GND' and (f[1], f[2]) in OPTIONAL_GND)]
pico_gnd = [p.GetNumber() for p in fps['U3'][0].Pads() if p.GetNetname() == 'GND']
print('Pico GND connected:', sorted(pico_gnd, key=int))
if len(pico_gnd) < MIN_PICO_GND: sys.exit('too few Pico GND pins connected')
print('tracks %d, vias %d, open %d: %s' % (nseg, nvia, len(failed), failed))

# GND plane on both layers
for layer in (pcbnew.F_Cu, pcbnew.B_Cu):
    z = pcbnew.ZONE(board)
    z.SetLayer(layer); z.SetNet(nets['GND'])
    z.SetLocalClearance(pcbnew.FromMM(0.3))
    z.SetMinThickness(pcbnew.FromMM(0.25))
    z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
    z.SetThermalReliefGap(pcbnew.FromMM(0.4)); z.SetThermalReliefSpokeWidth(pcbnew.FromMM(0.4))
    ol = z.Outline(); ol.NewOutline()
    for x, y in ((0.3, 0.3), (W - 0.3, 0.3), (W - 0.3, H - 0.3), (0.3, H - 0.3)):
        ol.Append(pcbnew.FromMM(OX + x), pcbnew.FromMM(OY + y))
    board.Add(z)

# rules (JLCPCB 2-layer limits are lower: track/clearance 0.127 mm, drill 0.3 mm)
ds = board.GetDesignSettings()
ds.m_CopperEdgeClearance = pcbnew.FromMM(0.3)
# vias tented on both sides: Pico/LAN module may sit directly on the board without sockets
ds.m_TentViasFront = True
ds.m_TentViasBack = True
ds.m_MinThroughDrill = pcbnew.FromMM(0.3)
ds.m_HoleToHoleMin = pcbnew.FromMM(0.5)
ds.m_TrackMinWidth = pcbnew.FromMM(0.2)
ds.m_ViasMinSize = pcbnew.FromMM(0.6)

# ---------------------------------------------------------------- silkscreen
def bb(item, m=0.0):
    b = item.GetBoundingBox()
    return (pcbnew.ToMM(b.GetX()) - m, pcbnew.ToMM(b.GetY()) - m, pcbnew.ToMM(b.GetRight()) + m, pcbnew.ToMM(b.GetBottom()) + m)
def hit(a, b): return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]

# plug-in modules: outline only on Fab, the silkscreen shows the headers
for name, rows in (('U3', [range(1, 21), range(21, 41)]),
                   ('U4', [['A1', 'A2', 'A3', 'A4', 'A5', 'A6'], ['B1', 'B2', 'B3', 'B4', 'B5', 'B6']])):
    fp = fps[name][0]
    for item in fp.GraphicalItems():
        if item.GetLayer() == pcbnew.F_SilkS: item.SetLayer(pcbnew.F_Fab)
    for row in rows:
        ps = [fp.FindPadByNumber(str(n)).GetPosition() for n in row]
        xs = [pcbnew.ToMM(q.x) for q in ps]; ys = [pcbnew.ToMM(q.y) for q in ps]
        m = 1.35
        pts = [(min(xs) - m, min(ys) - m), (max(xs) + m, min(ys) - m), (max(xs) + m, max(ys) + m), (min(xs) - m, max(ys) + m)]
        for a, b in zip(pts, pts[1:] + pts[:1]):
            sh = pcbnew.PCB_SHAPE(fp, pcbnew.SHAPE_T_SEGMENT)
            sh.SetLayer(pcbnew.F_SilkS); sh.SetWidth(pcbnew.FromMM(0.12)); sh.SetStart(V(*a)); sh.SetEnd(V(*b))
            fp.Add(sh)

for name, (fp, _) in fps.items():
    for item in fp.GraphicalItems():
        if item.GetLayer() == pcbnew.F_SilkS:
            b = bb(item)
            if b[1] < OY + 0.4 or b[0] < OX + 0.4 or b[2] > OX + W - 0.4 or b[3] > OY + H - 0.4:
                item.SetLayer(pcbnew.F_Fab)
PADBOX = [bb(p, 0.25) for f, _ in fps.values() for p in f.Pads()]
SILK = []   # (owner, box)
for name, (fp, _) in fps.items():
    for item in fp.GraphicalItems():
        if item.GetLayer() == pcbnew.F_SilkS: SILK.append((name, bb(item, 0.15)))
# Short English labels: only references and connector names at the parts; part types and values
# are in the BOM (optional legend with LEGEND=1).
EXTRA = {'J2': 'SPA PANEL', 'J3': 'ANALYZER'}   # J1 placed at a fixed position, see below
LEGEND_COLS = [
    [('U1', 'CD4050B'), ('U2', '74HCT32'), ('U3', 'Raspberry Pi Pico 2 W'), ('U4', 'W5500 LAN (optional)')],
    [('PS1', 'R-78E5.0 (5 V)'), ('PS2', 'R-78E3.3 (LAN only)'), ('F1', 'PTC fuse'), ('D1', '1N5817')],
    [('R1-R6', '100 \u03a9'), ('R7', '10 k\u03a9'), ('R8', '1 k\u03a9'), ('C1-C2', '100 nF'), ('C3-C5', '10 \u00b5F')],
]   # keep column 3 short: mounting hole bottom right
REF_OUTER = {'PS1', 'PS2', 'F1', 'C1', 'C2'}
R_BELOW = ['R%d' % i for i in range(1, 9)] + ['D1']   # reference fixed, centred below the part
INSIDE = set()

def place_label(owner, t, size=1.0, inside=False, quiet=False, outer_first=False):
    t.SetTextSize(V(size, size)); t.SetTextThickness(pcbnew.FromMM(0.15)); t.SetTextAngleDegrees(0)
    t.SetLayer(pcbnew.F_SilkS); t.SetVisible(True)
    fb = bbox(fps[owner][0]) if owner in fps else None
    x0, y0, x1, y1 = fb[0] - OX, fb[1] - OY, fb[2] - OX, fb[3] - OY
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    t.SetPosition(V(0, 0)); tb = bb(t); hw = (tb[2] - tb[0]) / 2 + 0.3
    cands = [(cx, cy)]
    yy = y0 + 0.7
    while yy < y1 - 0.6:                     # free spots inside the part (e.g. box header)
        xx = x0 + hw
        while xx < x1 - hw:
            cands.append((xx, yy)); xx += 0.5
        yy += 0.25
    cands.sort(key=lambda q: abs(q[0] - cx) + abs(q[1] - cy))
    if not inside:                           # candidate spots outside the part, so the text stays visible after assembly
        outer = [(cx, y0 - 0.9), (cx, y1 + 0.9), (x1 + hw, cy), (x0 - hw, cy), (x1 + hw, y0 + 0.9), (x0 - hw, y0 + 0.9),
                  (cx, y1 + 2.2), (cx, y1 + 3.2), (x0 - hw, y1 + 0.9), (x1 + hw, y1 + 0.9)]
        cands = outer + cands if outer_first else cands + outer
    for x, y in cands:
        t.SetPosition(V(OX + x, OY + y))
        b = bb(t)
        if b[0] < OX + 0.6 or b[1] < OY + 0.6 or b[2] > OX + W - 0.6 or b[3] > OY + H - 0.6: continue
        if any(hit(b, p) for p in PADBOX): continue
        if any(hit(b, sb) for o, sb in SILK): continue
        SILK.append(('#', bb(t, 0.15)))
        return True
    if quiet: return False
    print('no room for label', owner, t.GetText())
    t.SetVisible(False) if isinstance(t, pcbnew.PCB_FIELD) else t.SetLayer(pcbnew.F_Fab)
    return False

# jumper positions
jp = fps['JP1'][0]
for num, lab in (('1', 'G'), ('2', 'C'), ('3', 'P')):
    q = jp.FindPadByNumber(num).GetPosition()
    t = pcbnew.PCB_TEXT(board); t.SetText(lab); t.SetLayer(pcbnew.F_SilkS)
    t.SetTextSize(V(0.8, 0.8)); t.SetTextThickness(pcbnew.FromMM(0.15))
    t.SetPosition(pcbnew.VECTOR2I(q.x, q.y + pcbnew.FromMM(2.5))); board.Add(t); SILK.append(('#', bb(t, 0.15)))

def label_fit(owner, t, sizes, inside=False, outer_first=False):   # shrink before a label is dropped
    for k, sz in enumerate(sizes):
        quiet = k < len(sizes) - 1
        if quiet:
            t.SetTextSize(V(sz, sz)); t.SetPosition(V(0, 0))
        if place_label(owner, t, sz, inside, quiet=quiet, outer_first=outer_first): return True
    return False
for name, (fp, _) in fps.items():
    if name.startswith('H') and name[1:].isdigit(): continue
    if name in ('U3', 'U4'): continue         # placed on the module area, see below
    if name in R_BELOW:
        r = fp.Reference(); r.SetLayer(pcbnew.F_SilkS); r.SetVisible(True)
        r.SetTextSize(V(0.8, 0.8)); r.SetTextThickness(pcbnew.FromMM(0.15)); r.SetTextAngleDegrees(0)
        pa = [p.GetPosition() for p in fp.Pads()]
        r.SetPosition(V(sum(pcbnew.ToMM(q.x) for q in pa) / len(pa), pcbnew.ToMM(pa[0].y) + 2.1))
        SILK.append((name, bb(r, 0.15)))
        continue
    label_fit(name, fp.Reference(), (0.9, 0.8), outer_first=name in REF_OUTER)
for name, s_ in EXTRA.items():
    t = pcbnew.PCB_TEXT(board); t.SetText(s_); board.Add(t)
    if not (name in INSIDE and place_label(name, t, 0.8, True, quiet=True)):
        t.SetPosition(V(0, 0)); label_fit(name, t, (0.8,), outer_first=name not in ('J1', 'J2', 'J3'))
t = pcbnew.PCB_TEXT(board); t.SetText('Sundance 880 bridge\nRev 1  2026-12'); t.SetLayer(pcbnew.B_SilkS)
t.SetTextSize(V(1.0, 1.0)); t.SetTextThickness(pcbnew.FromMM(0.15)); t.SetMirrored(True)
u4b = bbox(fps['U4'][0])
t.SetPosition(V((u4b[0] + u4b[2]) / 2, OY + MT + 32)); board.Add(t)

def free_text(txt, x, y, size=0.8, bold=False, warn=True, left=False):   # fixed position; reports collisions
    t = pcbnew.PCB_TEXT(board); t.SetText(txt); t.SetLayer(pcbnew.F_SilkS)
    t.SetTextSize(V(size, size)); t.SetTextThickness(pcbnew.FromMM(0.2 if bold else 0.15))
    if left: t.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_LEFT)
    t.SetPosition(V(OX + x, OY + y)); board.Add(t)
    b = bb(t)
    if warn and any(hit(b, p) for p in PADBOX) or warn and any(hit(b, sb) for o, sb in SILK) or b[0] < OX + 0.6 or b[2] > OX + W - 0.6:
        print('label collides:', txt)
    SILK.append(('#', bb(t, 0.15)))
if VARIANT != 'corners':
    free_text('SUNDANCE 880 BRIDGE  Rev 1', W / 2, 3.2, 1.2, True)
    b = bbox(fps['J1'][0])   # left of the pin 1 arrow, right of the mounting hole
    free_text('SPA CTRL (J7)', b[0] - OX + 8.6, b[1] - OY - 0.75, warn=False)
    b = bbox(fps['JP2'][0]); free_text('JP2', (b[0] + b[2]) / 2 - OX + 1.4, b[1] - OY - 1.0, warn=False)
    b = bbox(fps['U4'][0])
    b3 = bbox(fps['U3'][0]); r3 = fps['U3'][0].Reference()
    r3.SetLayer(pcbnew.F_SilkS); r3.SetVisible(True); r3.SetTextSize(V(0.9, 0.9)); r3.SetTextAngleDegrees(0)
    r3.SetPosition(V((b3[0] + b3[2]) / 2, (b3[1] + b3[3]) / 2))   # between the headers, free
    u4 = fps['U4'][0]; u4.Reference().SetLayer(pcbnew.F_SilkS); u4.Reference().SetVisible(True)
    u4.Reference().SetTextSize(V(0.9, 0.9)); u4.Reference().SetTextAngleDegrees(0)
    u4.Reference().SetPosition(V((b[0] + b[2]) / 2, (b[1] + b[3]) / 2 - 4.0))   # on the module area
    # jumper legend below the resistors (below the RJ45 jack a plug would cover it)
    jy = max(bbox(fps[n][0])[3] for n, *_ in BELOW) - OY + 2.9   # below the references R5-R8
    jx = bbox(fps['D1'][0])[0] - OX + 0.3
    for i, line in enumerate(('JP1  G-C: send keys', 'JP1  C-P: read only',
                              'JP2  on: power from spa', 'JP2  off: USB only (w/o LAN)')):
        free_text(line, jx, jy + i * 2.0, size=1.1, left=True)
    # legend: three columns across the full width below the jumper legend and the part rows
    rows_end = max(bbox(fps[n][0])[3] for n, *_ in BELOW) - OY + 1.0     # incl. the reference below
    y0, dy = max(rows_end, jy + 3 * 1.6) + 1.8, 1.7
    COLS = (7.5, 32.0, 58.0)
    if os.environ.get('LEGEND') == '1':   # types/values are in the BOM; not printed by default
        for col, entries in enumerate(LEGEND_COLS):
            for row, (ref, typ) in enumerate(entries):
                free_text('%-5s %s' % (ref, typ), COLS[col], y0 + row * dy, left=True)

pcb = os.path.join(OUT, 'sundance_bridge.kicad_pcb' if VARIANT == 'enclosure' else 'sundance_bridge_%s.kicad_pcb' % VARIANT)
pcbnew.ZONE_FILLER(board).Fill(board.Zones())   # last, after rules and labels
pcbnew.SaveBoard(pcb, board)
# project rules (JLCPCB 2-layer can do less; these are the limits for the DRC):
# a pad may hang on the GND plane with a single spoke (it then also has tracks or is an extra GND pin)
import json
json.dump({'meta': {'filename': 'sundance_bridge.kicad_pro', 'version': 1},
           'board': {'design_settings': {'rules': {
               'min_resolved_spokes': 1, 'min_clearance': 0.2, 'min_track_width': 0.2,
               'min_via_diameter': 0.6, 'min_through_hole_diameter': 0.3, 'min_hole_to_hole': 0.5,
               'min_copper_edge_clearance': 0.3, 'min_hole_clearance': 0.25}}}},
          open(os.path.splitext(pcb)[0] + '.kicad_pro', 'w'), indent=2)
print('OK:', os.path.relpath(pcb, HERE), '%.1f x %.1f mm' % (W, H))
