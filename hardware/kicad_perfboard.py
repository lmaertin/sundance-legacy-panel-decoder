#!/usr/bin/env python3
"""Generates a KiCad view of the perfboard build (2.54 mm grid) from the same data as perfboard.py.

Parts, positions and nets come from hardware/perfboard.py (sections up to "# ---- SVG"),
the J7 pinout from hardware/j7_pinout.json. Each hole (column|row) sits at
(X0 + column * 2.54 mm | Y0 + row * 2.54 mm).

Copper: no tracks. On perfboard the connections are insulated wires on the back;
in KiCad they are nets on the pads (ratsnest) and in addition right-angled, numbered lines
on the layers Wire_* (User.1/3/4/5, numbers as in perfboard.md).

Run (KiCad's Python with pcbnew), e.g. on macOS:
  /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 \
      hardware/kicad_perfboard.py
Output: hardware/kicad/sundance_adapter.kicad_pcb (+ .kicad_pro)
"""
import math, os, sys
import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'kicad')
LIB = os.environ.get('KICAD_FP_DIR') or next(
    p for p in (os.path.expanduser('~/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints'),
                '/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints',
                '/usr/share/kicad/footprints') if os.path.isdir(p))

# ---------------------------------------------------------------- data from perfboard.py
src = open(os.path.join(HERE, 'perfboard.py'), encoding='utf-8').read()
cut = src.index('# ---------------------------------------------------------------- SVG')
g = {'__file__': os.path.join(HERE, 'perfboard.py'), '__name__': 'perfboard_data'}
exec(compile(src[:cut], 'perfboard.py', 'exec'), g)
C, N, W, H, wires, routes, UNMEASURED = g['C'], g['N'], g['W'], g['H'], g['wires'], g['routes'], g['UNMEASURED']
BOARD = g['BOARD']

P = 2.54
X0, Y0 = 50.8, 50.8                  # hole (0|0) in mm, on the 2.54 mm grid
def mm(xy): return (X0 + xy[0] * P, Y0 + xy[1] * P)
def V(x, y): return pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))

# ---------------------------------------------------------------- Footprints
# name -> (library, footprint, {our pin: pad number}); custom footprints in CUSTOM
def same(c): return {p: str(p) for p in C[c]['pins']}
FP = {
    'J1': ('Connector_IDC', 'IDC-Header_2x05_P2.54mm_Vertical', same('J1')),
    'J2': ('Connector_IDC', 'IDC-Header_2x05_P2.54mm_Vertical', same('J2')),
    'U1': ('Package_DIP', 'DIP-16_W7.62mm_Socket', same('U1')),
    'U2': ('Package_DIP', 'DIP-14_W7.62mm_Socket', same('U2')),
    'D1': ('Diode_THT', 'D_DO-41_SOD81_P10.16mm_Horizontal', {'K': '1', 'A': '2'}),
    'PS1': ('Converter_DCDC', 'Converter_DCDC_RECOM_R-78E-0.5_THT', {'VIN': '1', 'GND': '2', 'VOUT': '3'}),
    'PS2': ('Converter_DCDC', 'Converter_DCDC_RECOM_R-78E-0.5_THT', {'VIN': '1', 'GND': '2', 'VOUT': '3'}),
    'JP1': ('Connector_PinHeader_2.54mm', 'PinHeader_1x03_P2.54mm_Vertical', {'G': '1', 'C': '2', 'P': '3'}),
    'JP2': ('Connector_PinHeader_2.54mm', 'PinHeader_1x02_P2.54mm_Vertical', {1: '1', 2: '2'}),
    'J3': ('Connector_IDC', 'IDC-Header_2x05_P2.54mm_Vertical', same('J3')),
    'C1': ('Capacitor_THT', 'C_Disc_D3.0mm_W1.6mm_P2.50mm', same('C1')),
    'C2': ('Capacitor_THT', 'C_Disc_D3.0mm_W1.6mm_P2.50mm', same('C2')),
    'C3': ('Capacitor_THT', 'CP_Radial_D5.0mm_P2.50mm', same('C3')),
    'C4': ('Capacitor_THT', 'CP_Radial_D5.0mm_P2.50mm', same('C4')),
    'C5': ('Capacitor_THT', 'CP_Radial_D5.0mm_P2.50mm', same('C5')),
    'F1': ('Capacitor_THT', 'C_Disc_D7.5mm_W2.5mm_P5.00mm', same('F1')),   # RXEF020: radial, about 7.4 x 3 mm, 5.1 mm pitch
    'U3': ('Module', 'RaspberryPi_Pico_Common_THT', same('U3')),
}
for r in ('R1', 'R2', 'R3', 'R4', 'R5', 'R6', 'R7', 'R8'):
    FP[r] = ('Resistor_THT', 'R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal', same(r))
VALUE = {'J1': 'J_CTRL (J7)', 'J2': 'J_PANEL', 'U1': 'MOS 4050', 'U2': '74HCT32', 'U3': 'Pico 2 WH',
         'D1': '1N5817', 'PS1': 'R-78E5.0-0.5', 'PS2': 'R-78E3.3-0.5 (LAN)', 'JP1': 'press keys G-C / direct C-P', 'JP2': 'VSYS from spa',
         'J3': 'Logic Analyzer', 'U4': 'W5500 SBC-USR-ES1 (LAN)', 'C1': '100n', 'C2': '100n', 'C3': '10u', 'C4': '10u',
         'C5': '10u (LAN)', 'F1': 'RXEF020', 'R7': '10k', 'R8': '1k'}
for r in ('R1', 'R2', 'R3', 'R4', 'R5', 'R6'): VALUE[r] = '100'


def module_footprint(name, fpname, overhang=None, model=None):
    """Custom footprint for a plug-in module: pads on our holes, outline = box from perfboard.py.
    overhang = (x0, x1, depth in mm) for a part that sticks out below the outline (RJ45)."""
    fp = pcbnew.FOOTPRINT(None)
    fp.SetFPID(pcbnew.LIB_ID('sundance_adapter', fpname))
    pins = C[name]['pins']
    first = next(iter(pins))
    x0, y0 = mm(pins[first])
    for k, xy in pins.items():
        pad = pcbnew.PAD(fp)
        pad.SetAttribute(pcbnew.PAD_ATTRIB_PTH)
        pad.SetShape(pcbnew.PAD_SHAPE_RECT if str(k) in ('1', 'A1', 'B1') else pcbnew.PAD_SHAPE_OVAL)
        pad.SetSize(V(1.7, 1.7)); pad.SetDrillSize(V(1.0, 1.0))
        pad.SetLayerSet(pad.PTHMask())
        pad.SetNumber(str(k))
        x, y = mm(xy)
        pad.SetFPRelativePosition(V(x - x0, y - y0))
        fp.Add(pad)
    bx = C[name]['box']
    def rel(x, y): return V(x - x0, y - y0)
    def rect(xa, ya, xb, yb, layer, w):
        pts = [(xa, ya), (xb, ya), (xb, yb), (xa, yb)]
        for a, b in zip(pts, pts[1:] + pts[:1]):
            sh = pcbnew.PCB_SHAPE(fp, pcbnew.SHAPE_T_SEGMENT)
            sh.SetStart(rel(*a)); sh.SetEnd(rel(*b)); sh.SetLayer(layer); sh.SetWidth(pcbnew.FromMM(w))
            fp.Add(sh)
    xa, ya = X0 + (bx[0] - 0) * P, Y0 + bx[1] * P
    xb, yb = X0 + bx[2] * P, Y0 + bx[3] * P
    rect(xa, ya, xb, yb, pcbnew.F_SilkS, 0.12)
    rect(xa, ya, xb, yb, pcbnew.F_Fab, 0.1)
    cy = yb
    if overhang:
        ox0, ox1, depth = overhang
        rect(X0 + ox0 * P, yb, X0 + ox1 * P, yb + depth, pcbnew.F_Fab, 0.1)
        rect(X0 + ox0 * P, yb, X0 + ox1 * P, yb + depth, pcbnew.F_SilkS, 0.12)
        cy = yb + depth
    rect(xa - 0.25, ya - 0.25, xb + 0.25, cy + 0.25, pcbnew.F_CrtYd, 0.05)
    if model:
        m = pcbnew.FP_3DMODEL(); m.m_Filename = model; fp.Add3DModel(m)
    return fp

def wrl_boxes(path, boxes):
    """Simple VRML model made of boxes. boxes: (x0, x1, y0, y1, z0, z1, (r, g, b)) in mm,
    x to the right, y down (as on the board), z up, relative to the footprint origin."""
    out = ['#VRML V2.0 utf8']
    for x0, x1, y0, y1, z0, z1, rgb in boxes:
        sx, sy, sz = (x1 - x0) / 2.54, (y1 - y0) / 2.54, (z1 - z0) / 2.54     # KiCad VRML: 1 unit = 2.54 mm
        cx, cy, cz = (x0 + x1) / 2 / 2.54, -(y0 + y1) / 2 / 2.54, (z0 + z1) / 2 / 2.54
        out.append('Transform { translation %.4f %.4f %.4f children [ Shape { appearance Appearance { material '
                   'Material { diffuseColor %.2f %.2f %.2f } } geometry Box { size %.4f %.4f %.4f } } ] }'
                   % (cx, cy, cz, rgb[0], rgb[1], rgb[2], sx, sy, sz))
    open(path, 'w').write('\n'.join(out) + '\n')

def usr_es1_model(path):
    """SBC-USR-ES1 on female headers: origin = pad A1 (J1 row on the right, pin 1 at the bottom).
    Dimensions from the USR-ES1 datasheet: board 23 x 25 mm, pin 1 6.4 mm from the RJ45 edge, RJ45 16.1 mm wide,
    3.5 mm overhang, total height 24 mm. Female header about 8.5 mm high (assumption)."""
    sock, pcbt = 8.5, 1.6
    front = 6.4                       # pin 1 to board edge (RJ45 side, at the bottom here)
    back = front - 25.0
    jack_top = sock + 24.0 - 1.0      # about 24 mm module height from the bottom of the pins (rough)
    wrl_boxes(path, [
        (-1.27, 1.27, -6 * 2.54 + 1.27, 1.27, 0, sock, (0.1, 0.1, 0.1)),                  # female header J1 row
        (-8 * 2.54 - 1.27, -8 * 2.54 + 1.27, -6 * 2.54 + 1.27, 1.27, 0, sock, (0.1, 0.1, 0.1)),  # J2 row
        (-8 * 2.54 - 1.34, 1.34, back, front, sock, sock + pcbt, (0.05, 0.45, 0.25)),     # module board
        (-4 * 2.54 - 8.05, -4 * 2.54 + 8.05, front + 3.5 - 21.0, front + 3.5, sock + pcbt,
         min(jack_top, sock + pcbt + 13.5), (0.75, 0.75, 0.78)),                          # RJ45 jack
    ])

# RJ45 jack 16.1 mm wide, centred, 3.5 mm overhang (USR-ES1 datasheet)
SHAPES = os.path.join(OUT, 'sundance_adapter.3dshapes')
os.makedirs(SHAPES, exist_ok=True)
usr_es1_model(os.path.join(SHAPES, 'Joy-IT_SBC-USR-ES1_on_sockets.wrl'))
CUSTOM = {'U4': lambda: module_footprint('U4', 'Joy-IT_SBC-USR-ES1_W5500_Socket', (26 - 8.05 / 2.54, 26 + 8.05 / 2.54, 3.5),
                                         '${KIPRJMOD}/sundance_adapter.3dshapes/Joy-IT_SBC-USR-ES1_on_sockets.wrl')}
missing = [c for c in C if c not in FP and c not in CUSTOM]
if missing: sys.exit('no footprint for %s' % missing)

def load(name):
    if name in CUSTOM:
        return CUSTOM[name](), {p: str(p) for p in C[name]['pins']}
    lib, fpname, pmap = FP[name]
    fp = pcbnew.FootprintLoad(os.path.join(LIB, lib + '.pretty'), fpname)
    if fp is None: sys.exit('footprint %s:%s not found' % (lib, fpname))
    return fp, pmap

def place(board, name):
    """Rotate and move the footprint so that its pads sit on our holes."""
    fp, pmap = load(name)
    board.Add(fp)
    pins = C[name]['pins']
    first = next(iter(pins))
    best = None
    for rot in (0, 90, 180, 270):
        fp.SetOrientationDegrees(rot)
        fp.SetPosition(V(0, 0))
        pad1 = fp.FindPadByNumber(pmap[first])
        off = pad1.GetPosition()
        tx, ty = mm(pins[first])
        fp.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(tx) - off.x, pcbnew.FromMM(ty) - off.y))
        err = 0.0
        for p, xy in pins.items():
            q = fp.FindPadByNumber(pmap[p]).GetPosition()
            ex, ey = mm(xy)
            err = max(err, math.hypot(pcbnew.ToMM(q.x) - ex, pcbnew.ToMM(q.y) - ey))
        if best is None or err < best[0]: best = (err, rot)
    err, rot = best
    if err > 0.3: sys.exit('%s: pads do not fit the grid (deviation %.2f mm)' % (name, err))
    fp.SetOrientationDegrees(rot)
    fp.SetPosition(V(0, 0))
    # centre of the pads onto the centre of the holes (evens out 2.50 vs. 2.54 mm)
    qs = [fp.FindPadByNumber(pmap[p]).GetPosition() for p in pins]
    cx = sum(pcbnew.ToMM(q.x) for q in qs) / len(qs); cy = sum(pcbnew.ToMM(q.y) for q in qs) / len(qs)
    tx = sum(mm(xy)[0] for xy in pins.values()) / len(pins); ty = sum(mm(xy)[1] for xy in pins.values()) / len(pins)
    fp.SetPosition(V(tx - cx, ty - cy))
    fp.SetReference(name)
    fp.SetValue(VALUE.get(name, name))
    fp.Reference().SetVisible(True)
    fp.Value().SetVisible(False)
    return fp, pmap, err

# ---------------------------------------------------------------- board
board = pcbnew.BOARD()
nets = {}
for n in N:
    ni = pcbnew.NETINFO_ITEM(board, n)
    board.Add(ni); nets[n] = ni

report = []
for name in C:
    fp, pmap, err = place(board, name)
    for n, members in N.items():
        for (c, p) in members:
            if c == name:
                fp.FindPadByNumber(pmap[p]).SetNet(nets[n])
    report.append((name, err))

# outline: board 70 x 90 mm (margins from perfboard.py BOARD)
x1, y1 = X0 + BOARD[0] * P, Y0 + BOARD[1] * P
x2, y2 = X0 + BOARD[2] * P, Y0 + BOARD[3] * P
for a, b in [((x1, y1), (x2, y1)), ((x2, y1), (x2, y2)), ((x2, y2), (x1, y2)), ((x1, y2), (x1, y1))]:
    s = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
    s.SetStart(V(*a)); s.SetEnd(V(*b)); s.SetLayer(pcbnew.Edge_Cuts); s.SetWidth(pcbnew.FromMM(0.1))
    board.Add(s)

# free perfboard holes as dots (layer User.2 'Perfboard')
used = {xy for c in C.values() for xy in c['pins'].values()}
for x in range(W):
    for y in range(H):
        if (x, y) in used: continue
        s = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_CIRCLE)
        cx, cy = mm((x, y))
        s.SetCenter(V(cx, cy)); s.SetEnd(V(cx + 0.4, cy)); s.SetLayer(pcbnew.User_2); s.SetWidth(pcbnew.FromMM(0.1))
        board.Add(s)
# wires at right angles as in perfboard.py, one layer per group (own colour, can be hidden separately)
GROUPS = [(pcbnew.User_1, 'Wire_Power', ('GND', '3V3', '3V3_ETH', '5V', 'VSYS', '12V', '12V_F')),
          (pcbnew.User_3, 'Wire_Bus', ('CLK', 'STB', 'DATA', 'KEYS', 'KP', 'KC', 'INJECT')),
          (pcbnew.User_4, 'Wire_Ethernet', ('ETH',)),
          (pcbnew.User_5, 'Wire_J7_through', ('J7_',))]
ls = board.GetEnabledLayers()
for lay, lname, _ in GROUPS:
    ls.AddLayer(lay)
ls.AddLayer(pcbnew.User_2)
board.SetEnabledLayers(ls)
for lay, lname, _ in GROUPS:
    board.SetLayerName(lay, lname)
board.SetLayerName(pcbnew.User_2, 'Perfboard')
def group_layer(n):
    for lay, _, prefixes in GROUPS:
        if any(n == p or n.startswith(p) for p in prefixes):
            return lay
    return pcbnew.User_3
for i, (n, an, a, bn, b) in enumerate(wires, 1):
    r = routes[i - 1]
    lay = group_layer(n)
    # one wire = one group: clicking a segment selects the whole wire, the name gives both pins
    grp = pcbnew.PCB_GROUP(board)
    grp.SetName('W%02d %s - %s (%s)' % (i, an, bn, n))
    board.Add(grp)
    for p, q in zip(r, r[1:]):
        sh = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
        sh.SetStart(V(*mm(p))); sh.SetEnd(V(*mm(q))); sh.SetLayer(lay); sh.SetWidth(pcbnew.FromMM(0.3))
        board.Add(sh); grp.AddItem(sh)
    sa, sb = max(zip(r, r[1:]), key=lambda s_: abs(s_[1][0] - s_[0][0]) + abs(s_[1][1] - s_[0][1]))
    t = pcbnew.PCB_TEXT(board)
    t.SetText(str(i)); t.SetLayer(lay)
    vert = sa[0] == sb[0]
    t.SetPosition(V((mm(sa)[0] + mm(sb)[0]) / 2 + (0.6 if vert else 0), (mm(sa)[1] + mm(sb)[1]) / 2 - (0 if vert else 0.6)))
    t.SetTextSize(V(0.9, 0.9)); t.SetTextThickness(pcbnew.FromMM(0.15))
    if vert: t.SetTextAngleDegrees(90)
    board.Add(t); grp.AddItem(t)

def text(s, x, y, size=1.2, layer=pcbnew.F_SilkS):
    t = pcbnew.PCB_TEXT(board); t.SetText(s); t.SetLayer(layer)
    t.SetPosition(V(x, y)); t.SetTextSize(V(size, size)); t.SetTextThickness(pcbnew.FromMM(size * 0.15))
    t.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_LEFT)
    board.Add(t)
text('Sundance bridge perfboard 70 x 90 mm, %dx%d holes' % (W, H), x1, y2 + 2.0, 1.5, pcbnew.Cmts_User)
text('J7 pinout: %s' % ('PLAUSIBLE, NOT MEASURED - do not build' if UNMEASURED else 'measured'),
     x1, y2 + 4.5, 1.2, pcbnew.Cmts_User)
text('Wires (back side): layers Wire_Power / Wire_Bus / Wire_Ethernet / Wire_J7_through, numbers as in hardware/perfboard.md', x1, y2 + 6.5, 1.0, pcbnew.Cmts_User)

os.makedirs(OUT, exist_ok=True)
pcb = os.path.join(OUT, 'sundance_adapter.kicad_pcb')
pcbnew.SaveBoard(pcb, board)
# store the custom footprints as a project library so KiCad finds them
lib = os.path.join(OUT, 'sundance_adapter.pretty')
os.makedirs(lib, exist_ok=True)
import re
txt = open(pcb, encoding='utf-8').read()
pos = 0
while '(footprint "sundance_adapter:' in txt[pos:]:
    # cut the footprint block out of the saved board (FootprintSave is not usable in KiCad 10)
    i = txt.index('(footprint "sundance_adapter:', pos)
    depth, j = 0, i
    while True:
        ch = txt[j]
        if ch == '(': depth += 1
        elif ch == ')':
            depth -= 1
            if depth == 0: break
        j += 1
    block = txt[i:j + 1]
    fpname = re.match(r'\(footprint "sundance_adapter:([^"]+)"', block).group(1)
    block = block.replace('(footprint "sundance_adapter:%s"' % fpname, '(footprint "%s"' % fpname, 1)
    block = re.sub(r'\n\t\t\(at [^)]*\)', '', block, count=1)           # position on the board
    block = re.sub(r'\s*\(net \d+ "[^"]*"\)', '', block)               # nets (KiCad <= 9)
    block = re.sub(r'\s*\(net "[^"]*"\)', '', block)                   # nets (KiCad 10)
    open(os.path.join(lib, fpname + '.kicad_mod'), 'w', encoding='utf-8').write(block + '\n')
    pos = j + 1
open(os.path.join(OUT, 'fp-lib-table'), 'w').write(
    '(fp_lib_table\n  (version 7)\n  (lib (name "sundance_adapter")(type "KiCad")(uri "${KIPRJMOD}/sundance_adapter.pretty")(options "")(descr "Modules for the Sundance bridge"))\n)\n')
pro = os.path.join(OUT, 'sundance_adapter.kicad_pro')
if not os.path.exists(pro):
    open(pro, 'w').write('{\n  "meta": {"filename": "sundance_adapter.kicad_pro", "version": 1}\n}\n')
worst = max(report, key=lambda r: r[1])
print('OK: %s, %d parts, %d nets, %d wires; largest grid deviation %.2f mm (%s)%s'
      % (os.path.relpath(pcb, HERE), len(C), len(N), len(wires), worst[1], worst[0],
         ' (J7 pinout not measured)' if UNMEASURED else ''))
