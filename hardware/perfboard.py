#!/usr/bin/env python3
"""Generates the placement and wiring plan of the adapter board on perfboard (2.54 mm pitch).

Input:   hardware/j7_pinout.json        (J7 pin -> signal, measured)
Output:  hardware/perfboard.svg         (component side, wires shown through the board)
         hardware/perfboard.md          (part list, wire list, assembly and test steps)
         hardware/perfboard.html        (interactive: tick off soldered wires and parts; template perfboard_view.html.in)

The parts (C) and nets (N) defined here up to the SVG section are also used by kicad_perfboard.py and kicad_jlc.py.

Run:     python3 hardware/perfboard.py
Coordinates: (column|row), column 0..W-1 from the left, row 0..H-1 from the top, component side.
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
# Board: double-sided perfboard 70 x 90 mm, 31 x 26 holes, 2.54 mm pitch.
# Labels on the component side: columns 1..31 (left -> right), rows A..Z (bottom -> top).
# Grid here: x = column - 1 (0..30), y = 0 at the top (row Z) .. 25 at the bottom (row A).
# Margins (from a photo, 90 mm width / 2.54 mm pitch): left to column 1 about 7.8 mm (row letters in between),
# right about 6.2 mm, top to row Z about 2.7 mm, bottom to row A about 3.9 mm (column numbers below).
# Edge pads: one oval pad left and right in rows B..Y (no hole), centre about 2.16 grid left of column 1
# and 1.35 grid right of column 31. They are not used.
W, H = 31, 26                       # holes
ROWS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
BOARD = (-7.8 / 2.54, -2.7 / 2.54, (W - 1) + 6.2 / 2.54, (H - 1) + 3.9 / 2.54)   # board edge in grid units
EDGE_X = {'L': -2.16, 'R': (W - 1) + 1.35}     # centre of the edge pads (drawing only)
EDGE_ROWS = list(range(1, H - 1))              # rows B..Y
def row_name(y): return ROWS[H - 1 - y]
def hl(x, y):
    """Hole name as printed on the board, e.g. 'K12'; half values = between two holes ('K/L 12/13')."""
    def col(v):
        if v < 0: return 'edge/1'
        if v > W - 1: return '%d/edge' % W
        return str(int(v) + 1) if v == int(v) else '%d/%d' % (int(v) + 1, int(v) + 2)
    def row(v):
        return row_name(int(v)) if v == int(v) else '%s/%s' % (row_name(int(v)), row_name(int(v) + 1))
    return row(y) + col(x) if x == int(x) and y == int(y) else '%s %s' % (row(y), col(x))
P = 22                              # pixels per grid unit
OX, OY = 40, 70                     # SVG margin

# ---------------------------------------------------------------- J7 pinout
cfg = json.load(open(os.path.join(HERE, 'j7_pinout.json'), encoding='utf-8'))
J7 = {int(k): v.upper() for k, v in cfg['pins'].items()}
UNMEASURED = cfg.get('status', '').lower() != 'measured'
def j7(sig):
    return [k for k in sorted(J7) if J7[k] == sig]
for need in ('CLK', 'STB', 'DATA', 'KEYS', 'GND', '12V'):
    if not j7(need): sys.exit('j7_pinout.json: signal %s missing' % need)
for one in ('CLK', 'STB', 'DATA', 'KEYS'):
    if len(j7(one)) != 1: sys.exit('j7_pinout.json: %s must appear exactly once' % one)
KEYS = j7('KEYS')[0]

# ---------------------------------------------------------------- Parts
# part: name -> dict(pins={pin: (x, y)}, label, box=(x0,y0,x1,y1) in grid units, desc)
C = {}
def comp(name, pins, desc, box=None, pinlabels=None):
    C[name] = dict(pins=pins, desc=desc, box=box, pl=pinlabels or {})

def header2x5(name, x0, y0, desc, labels=None):
    # Top view, notch at the top: pin 1 top right, pin 2 below it, pin 3 left of pin 1
    # (like the KiCad footprint IDC-Header_2x05 rotated by 90 degrees; checked with kicad_perfboard.py).
    # Body about 20.3 x 8.9 mm: 2 grid units beyond the outer pins (KiCad DRC: courtyard).
    pins = {k: (x0 + 4 - (k - 1) // 2, y0 + (k - 1) % 2) for k in range(1, 11)}
    comp(name, pins, desc, (x0 - 2, y0 - 0.75, x0 + 6, y0 + 1.75), labels or {k: str(k) for k in pins})

header2x5('J1', 0, 2, 'J_CTRL: to the spa controller (J7)')
header2x5('J2', 25, 2, 'J_PANEL: panel cable')

# Pico 2 W, USB to the left: pins 1-20 bottom row (y=23) left->right, pins 21-40 top row (y=16) right->left
pico = {k: (k, 23) for k in range(1, 21)}
pico.update({k: (41 - k, 16) for k in range(21, 41)})
PICO_NAMES = {3: 'GND', 4: 'GP2', 5: 'GP3', 6: 'GP4', 7: 'GP5', 8: 'GND', 9: 'GP6', 10: 'GP7',
              21: 'GP16', 22: 'GP17', 23: 'GND', 24: 'GP18', 25: 'GP19', 26: 'GP20', 27: 'GP21',
              13: 'GND', 18: 'GND', 28: 'GND', 33: 'GND', 36: '3V3', 38: 'GND', 39: 'VSYS', 40: 'VBUS'}
comp('U3', pico, 'Raspberry Pi Pico 2 WH (headers pre-soldered) on 2 female headers 1x20, USB to the left', (0.2, 15.2, 20.8, 23.8),
     {k: v for k, v in PICO_NAMES.items()})

# CD4050B DIP-16: pins 1-8 bottom (y=12) x=9..16, pins 9-16 top (y=9) x=16..9
u1 = {k: (8 + k, 12) for k in range(1, 9)}
u1.update({k: (25 - k, 9) for k in range(9, 17)})
comp('U1', u1, 'CD4050B (6x buffer, VCC 3.3 V, inputs may exceed VCC)', (8.6, 9.3, 16.4, 11.7),
     {1: 'VCC', 2: '1Y', 3: '1A', 4: '2Y', 5: '2A', 6: '3Y', 7: '3A', 8: 'GND',
      9: '4A', 10: '4Y', 11: '5A', 12: '5Y', 13: 'nc', 14: '6A', 15: '6Y', 16: 'nc'})

# 74HCT32N DIP-14: pins 1-7 bottom (y=12) x=21..27, pins 8-14 top (y=9) x=27..21
u2 = {k: (20 + k, 12) for k in range(1, 8)}
u2.update({k: (35 - k, 9) for k in range(8, 15)})
comp('U2', u2, '74HCT32N (4x OR, VCC 5 V)', (20.6, 9.3, 27.4, 11.7),
     {1: '1A', 2: '1B', 3: '1Y', 4: '2A', 5: '2B', 6: '2Y', 7: 'GND',
      8: '3Y', 9: '3A', 10: '3B', 11: '4Y', 12: '4A', 13: '4B', 14: 'VCC'})

def res(name, x0, y0, x1, y1, desc):
    comp(name, {1: (x0, y0), 2: (x1, y1)}, desc)
res('R1', 1, 6, 5, 6, '100 Ohm, CLK')
res('R2', 1, 8, 5, 8, '100 Ohm, STB')
res('R3', 1, 10, 5, 10, '100 Ohm, DATA')
res('R4', 1, 12, 5, 12, '100 Ohm, KEYS panel')
res('R5', 1, 14, 5, 14, '100 Ohm, KEYS controller')
res('R6', 23, 14, 27, 14, '100 Ohm, gate output')
res('R7', 17, 14, 21, 14, '10 kOhm, INJECT pull-down')
res('R8', 11, 14, 15, 14, '1 kOhm, INJECT series resistor (limits the current into the clamp diode of U2 when the Pico runs on USB and the 5 V are missing)')
comp('D1', {'A': (7, 8), 'K': (7, 12)}, '1N5817 Schottky, anode to 5 V, cathode (ring) to VSYS', None,
     {'A': 'A', 'K': 'K'})
comp('C1', {1: (8, 14), 2: (7, 14)}, '100 nF ceramic, U1 (1 = 3.3 V, 2 = GND)')
comp('C2', {1: (19, 9), 2: (19, 10)}, '100 nF ceramic, U2 (1 = 5 V, 2 = GND)')
# Power section at the top between J1 and J2: 12 V arrives at J1 on the right (pin 2 = hole (5|3)).
# Regulators in a row, body towards the board edge, print facing forward.
comp('F1', {1: (7, 3), 2: (9, 3)},
     'Polyfuse radial, 0.2 A hold, >= 30 V (e.g. Littelfuse RXEF020), right after the 12 V tap',
     (6.55, 2.4, 9.45, 3.6), {1: '1', 2: '2'})
comp('PS1', {'VIN': (11, 3), 'GND': (12, 3), 'VOUT': (13, 3)},
     'Recom R-78E5.0-0.5 (SIP-3: pin 1 Vin, 2 GND, 3 Vout, pin 1 as marked in the datasheet), upright, body towards the top edge',
     (9.7, 0.5, 14.3, 3.6), {'VIN': 'VIN', 'GND': 'GND', 'VOUT': '5V'})
comp('C4', {1: (11, 5), 2: (10, 5)}, '10 uF / 35 V electrolytic, radial, regulator input (1 = +)')
comp('C3', {1: (13, 5), 2: (14, 5)}, '10 uF / 35 V electrolytic, radial, regulator output 5 V (1 = +)')
comp('PS2', {'VIN': (17, 3), 'GND': (18, 3), 'VOUT': (19, 3)},
     'LAN only: Recom R-78E3.3-0.5 (SIP-3: pin 1 Vin, 2 GND, 3 Vout), own 3.3 V for the W5500 module, body towards the top edge',
     (15.7, 0.5, 20.3, 3.6), {'VIN': 'VIN', 'GND': 'GND', 'VOUT': '3V3E'})
comp('C5', {1: (20, 5), 2: (21, 5)}, 'LAN only: 10 uF / 35 V electrolytic, radial, PS2 output (1 = +)')
comp('JP1', {'G': (18, 7), 'C': (19, 7), 'P': (20, 7)},
     'Pin header 1x3 + jumper: G-C = press keys through the gate, C-P = direct (read only)', (17.6, 6.5, 20.4, 7.5),
     {'G': 'G', 'C': 'C', 'P': 'P'})
# JP2: jumper between 5 V (PS1) and the D1 anode. On = Pico powered from the spa; off = Pico only from a
# USB supply (U2 stays on PS1, the panel keeps working). Placed above D1 (T8/T9), clear according to KiCad DRC.
comp('JP2', {1: (8, 6), 2: (7, 6)},
     'Pin header 1x2 + jumper: on = Pico powered from the spa (5 V through D1), off = Pico only over USB', (6.6, 5.5, 8.4, 6.5),
     {1: '5V', 2: 'D1'})
# J3: logic analyzer port, same pin order as the analyzer's box header (CH1/CH2 ... CH7/CH8, CLK/GND) and as J7
# (measured 2026-12-12 with the 1:1 cable): pins 5..8 = CH5..CH8 = KEYS/DATA/STB/CLK, pin 10 = GND. In addition KEYS
# of the panel side on pin 4 (CH4 = D3). Pins 1-3 and 9 (the analyzer's clock input) stay free. 5 V levels.
header2x5('J3', 25, 6, 'J_LA: logic analyzer, 1:1 ribbon cable (pin 4 KEYS panel, 5 KEYS controller, 6 DATA, 7 STB, 8 CLK, 10 GND)',
          {4: 'KP', 5: 'KC', 6: 'DAT', 7: 'STB', 8: 'CLK', 10: 'GND'})

# W5500 module Joy-IT SBC-USR-ES1 (reichelt DEBO SPI RJ45) = USR-ES1, plugged onto 2 female headers 1x6.
# USR-ES1 datasheet: board 23 x 25 mm, row spacing 20.32 mm (8 grid units), pin 1 6.4 mm from the RJ45 side,
# RJ45 protrudes 3.5 mm. Top view with RJ45 up: J1 left (GND GND MOSI SCK CS INT), J2 right
# (GND 3V3 3V3 NC RST MISO), pin 1 at the top. Rotated by 180 degrees here: RJ45 points down over the board edge.
ETH_J1 = ['GND', 'GND', 'MOSI', 'SCK', 'CS', 'INT']
ETH_J2 = ['GND', '3V3', '3V3', 'NC', 'RST', 'MISO']
u4 = {'A%d' % k: (30, 24 - k) for k in range(1, 7)}       # J1 row on the right, pin 1 at the bottom
u4.update({'B%d' % k: (22, 24 - k) for k in range(1, 7)})  # J2 row on the left
comp('U4', u4, 'LAN only: W5500 module Joy-IT SBC-USR-ES1 (reichelt DEBO SPI RJ45) on 2 female headers 1x6, '
     'RJ45 pointing down over the board edge (about 3.5 mm overhang)', (21.47, 15.66, 30.53, 25.5),
     dict([('A%d' % k, n) for k, n in enumerate(ETH_J1, 1)] + [('B%d' % k, n) for k, n in enumerate(ETH_J2, 1)]))

# ---------------------------------------------------------------- Order numbers (reichelt, as an example)
# order no. -> (description, product URL or None, price in EUR or None; prices as of 2026-12-17)
ART = {
    'RASP PI PICO 2WH': ('Raspberry Pi Pico 2 WH, RP235x, WiFi', 'https://www.reichelt.de/raspberry_pi_pico_2_wh_rp235x_cortex-m33_wifi_microusb-p398576.html', 8.80),
    'SPL 20': ('Female header 20 pins, single row, 2.54 mm', 'https://www.reichelt.de/buchsenleiste_20-polig_einreihig_rm_2_54_gerade-p19398.html', 0.41),
    'MOS 4050': ('CD4050B buffer, CMOS, 3 ... 15 V, DIP-16', 'https://www.reichelt.de/buffer_cmos_3_15_v_dip-16-p12609.html', 0.67),
    'GS 16P': ('IC socket 16 pins, turned', 'https://www.reichelt.de/ic-sockel_16-polig_superflach_gedreht_vergold_-p8209.html', 0.25),
    '74HCT 32': ('74HCT32 quad OR, DIL-14', 'https://www.reichelt.de/4-fach-oder-gatter_je_2-eingaenge_4_5_5_5_v_dil-14-p3369.html', 0.92),
    'GS 14P': ('IC socket 14 pins, turned', 'https://www.reichelt.de/ic-sockel_14-polig_superflach_gedreht_vergold_-p8207.html', 0.25),
    'LITT RXEF020': ('Resettable fuse (polyfuse)', 'https://www.reichelt.de/rueckstellende_sicherungen_400_ma-p242419.html', 0.30),
    'R-78E50-05': ('DC/DC converter R-78E, 5 V, 500 mA', 'https://www.reichelt.de/dc_dc-wandler_r78e_5_v_500_ma_single-p159161.html', 3.35),
    'R-78E33-05': ('DC/DC converter R-78E, 3.3 V, 500 mA', 'https://www.reichelt.de/dc_dc-wandler_r78e_3_3_v_500_ma_sil-3_single-p177267.html', 3.55),
    'RAD 10/35': ('Electrolytic capacitor, radial, 10 µF / 35 V', 'https://www.reichelt.de/elko_radial_10_f_35_v_rm_2_0_85_c_2000h_20_-p23716.html', 0.06),
    'Z5U-2,5 100N': ('Ceramic capacitor 100 nF, 2.5 mm pitch', 'https://www.reichelt.de/vielschicht-kerko_100_nf_50_100_v_z5u_20_rm_2_5-p22977.html', 0.05),
    '1N 5817': ('Schottky diode 20 V, 1 A, DO-41', 'https://www.reichelt.de/schottkydiode_20_v_1_a_do-41-p41848.html', 0.05),
    'METALL 100': ('Resistor 100 Ω, 0207', 'https://www.reichelt.de/widerstand_metallschicht_100_ohm_0207_0_6_w_1_-p11457.html', 0.09),
    'METALL 10,0K': ('Resistor 10 kΩ, 0207', 'https://www.reichelt.de/widerstand_metallschicht_10_0_kohm_0207_0_6_w_1_-p11449.html', 0.07),
    'METALL 1,00K': ('Resistor 1 kΩ, 0207', None, None),
    'WSL 10G': ('Box header 10 pins, straight', None, None),
    'PFL 10': ('IDC socket 10 pins with strain relief', 'https://www.reichelt.de/pfostenbuchse_10-polig_mit_zugentlastung-p14571.html', 0.10),
    'AWG 28-10G 3M': ('Ribbon cable 10 wires, 3 m', 'https://www.reichelt.de/flachbandkabel_awg28_10-pol_grau_3m-ring-p47637.html', 3.59),
    'ECON SL40G1': ('Pin header 1 x 40, straight', 'https://www.reichelt.de/stiftleiste_1_x_40_polig_gerade_rastermass_2_54_mm-p404316.html', 0.75),
    'JUMPER 2,54 SW': ('Jumper, black', 'https://www.reichelt.de/kurzschlussbruecke_schwarz_rm_2_54-p9017.html', 0.02),
    'DEBO SPI RJ45': ('SPI Ethernet module W5500', 'https://www.reichelt.de/entwicklerboards_-_spi-ethernet_schnittstellenwandler-p305766.html', 12.30),
    'PERFBOARD 70x90': ('Perfboard 70 × 90 mm, double-sided, 31 × 26 holes', None, None),
    '1554FGY': ('Enclosure Hammond 1554F, ABS, IP65, 120 × 90 × 60.5 mm', 'https://www.reichelt.de/de/de/shop/produkt/kunststoffgehaeuse_serie_1554_119_x_89_x_61_mm_grau-293389', 14.00),
    'ISM71502': ('Cable gland M16 (e.g.)', None, None),
}
# part -> [(order no., quantity, note)]; quantity in whole articles (pin header: piece of one strip)
PARTS = {
    'J1': [('WSL 10G', 1, '')], 'J2': [('WSL 10G', 1, '')],
    'U3': [('RASP PI PICO 2WH', 1, ''), ('SPL 20', 2, 'as socket')],
    'U1': [('MOS 4050', 1, ''), ('GS 16P', 1, 'socket')],
    'U2': [('74HCT 32', 1, ''), ('GS 14P', 1, 'socket')],
    'R1': [('METALL 100', 1, '')], 'R2': [('METALL 100', 1, '')], 'R3': [('METALL 100', 1, '')],
    'R4': [('METALL 100', 1, '')], 'R5': [('METALL 100', 1, '')], 'R6': [('METALL 100', 1, '')],
    'R7': [('METALL 10,0K', 1, '')], 'R8': [('METALL 1,00K', 1, '')],
    'D1': [('1N 5817', 1, '')],
    'C1': [('Z5U-2,5 100N', 1, '')], 'C2': [('Z5U-2,5 100N', 1, '')],
    'C3': [('RAD 10/35', 1, '')], 'C4': [('RAD 10/35', 1, '')], 'C5': [('RAD 10/35', 1, '')],
    'PS1': [('R-78E50-05', 1, '')], 'PS2': [('R-78E33-05', 1, '')],
    'F1': [('LITT RXEF020', 1, '')],
    'JP1': [('ECON SL40G1', 0, 'break off 3 pins'), ('JUMPER 2,54 SW', 1, '')],
    'JP2': [('ECON SL40G1', 0, 'break off 2 pins'), ('JUMPER 2,54 SW', 1, '')],
    'J3': [('WSL 10G', 1, '')],
    'U4': [('DEBO SPI RJ45', 1, ''), ('SPL 20', 1, 'cut into 2 × 1×6')],
}
# not on the board: cables, board, enclosure
EXTRA = [('PFL 10', 2, 'cable J7 → J1'), ('PFL 10', 2, 'cable J3 → logic analyzer (1:1)'), ('AWG 28-10G 3M', 1, 'both cables'),
         ('PERFBOARD 70x90', 1, 'board, fully used'), ('1554FGY', 1, 'enclosure (or Gainta G212)'),
         ('ISM71502', 2, 'cable entry, 3 with LAN')]
ECON_NEED = 1   # 3 + 2 pins from one 1x40 strip
LAN_PARTS = {'U4', 'PS2', 'C5'}

def order_rows():
    need = {}
    for ref, items in PARTS.items():
        for art, q, _ in items:
            need[art] = need.get(art, 0) + q
    need['ECON SL40G1'] = ECON_NEED
    for art, q, _ in EXTRA:
        need[art] = need.get(art, 0) + q
    rows = []
    for art, q in need.items():
        name, url, price = ART[art]
        rows.append({'art': art, 'name': name, 'url': url, 'price': price, 'need': q})
    return rows

# ---------------------------------------------------------------- Nets
G = ('J1', j7('GND')[-1])                    # pin 10 (pin 9 is GND as well, only passed through)
N = {}
N['GND'] = [G, ('U1', 8), ('U1', 14), ('U2', 7), ('U2', 4), ('U2', 5), ('U2', 9), ('U2', 10), ('U2', 12),
            ('U2', 13), ('U3', 3), ('U3', 38), ('PS1', 'GND'), ('C1', 2), ('C2', 2), ('C3', 2), ('C4', 2), ('PS2', 'GND'), ('C5', 2),
            ('R7', 1), ('J3', 10), ('U4', 'A1'), ('U4', 'A2'), ('U4', 'B1'), ('U3', 23)]
N['3V3'] = [('U3', 36), ('U1', 1), ('C1', 1)]
N['3V3_ETH'] = [('PS2', 'VOUT'), ('C5', 1), ('U4', 'B2'), ('U4', 'B3')]
N['5V'] = [('PS1', 'VOUT'), ('JP2', 1), ('U2', 14), ('C2', 1), ('C3', 1)]
N['VSYS_D'] = [('JP2', 2), ('D1', 'A')]      # 5 V behind JP2, for the Pico only
N['VSYS'] = [('D1', 'K'), ('U3', 39)]
N['12V'] = [('J1', j7('12V')[0]), ('F1', 1)]   # passed through to the panel unfused
N['12V_F'] = [('F1', 2), ('PS1', 'VIN'), ('C4', 1), ('PS2', 'VIN')]
N['CLK'] = [('J1', j7('CLK')[0]), ('R1', 1), ('J3', 8)]
N['STB'] = [('J1', j7('STB')[0]), ('R2', 1), ('J3', 7)]
N['DATA'] = [('J1', j7('DATA')[0]), ('R3', 1), ('J3', 6)]
N['KEYS_P'] = [('J2', KEYS), ('JP1', 'P'), ('U2', 1), ('R4', 1), ('J3', 4)]
N['KEYS_C'] = [('J1', KEYS), ('JP1', 'C'), ('R5', 1), ('J3', 5)]
N['KEYS_G'] = [('U2', 3), ('R6', 1)]
N['KEYS_GR'] = [('R6', 2), ('JP1', 'G')]
N['INJECT_P'] = [('U3', 10), ('R8', 1)]          # GP7
N['INJECT'] = [('R8', 2), ('U2', 2), ('R7', 2)]
N['CLK_i'] = [('R1', 2), ('U1', 3)]
N['STB_i'] = [('R2', 2), ('U1', 5)]
N['DATA_i'] = [('R3', 2), ('U1', 7)]
N['KP_i'] = [('R4', 2), ('U1', 9)]
N['KC_i'] = [('R5', 2), ('U1', 11)]
N['CLK_3'] = [('U1', 2), ('U3', 7)]          # GP5
N['STB_3'] = [('U1', 4), ('U3', 9)]          # GP6
N['DATA_3'] = [('U1', 6), ('U3', 4)]         # GP2
N['KP_3'] = [('U1', 10), ('U3', 5)]          # GP3
N['KC_3'] = [('U1', 12), ('U3', 6)]          # GP4
for sig, pin in [('MISO', 21), ('CS', 22), ('SCK', 24), ('MOSI', 25), ('RST', 26), ('INT', 27)]:
    mod = ('A%d' % (ETH_J1.index(sig) + 1)) if sig in ETH_J1 else ('B%d' % (ETH_J2.index(sig) + 1))
    N['ETH_' + sig] = [('U4', mod), ('U3', pin)]
for k in sorted(J7):                         # passed through 1:1, except KEYS
    if k == KEYS: continue
    owner = next((n for n, m in N.items() if ('J1', k) in m), None)
    if owner: N[owner].append(('J2', k))       # the tap net contains the pass-through
    else: N['J7_%d_%s' % (k, J7[k])] = [('J1', k), ('J2', k)]

COLORS = {'GND': '#222', '3V3': '#c0392b', '3V3_ETH': '#e74c3c', '5V': '#e67e22', 'VSYS': '#d35400', 'VSYS_D': '#a04000', '12V': '#8e44ad', '12V_F': '#9b59b6',
          'CLK': '#2980b9', 'STB': '#16a085', 'DATA': '#27ae60', 'KEYS_P': '#c2185b', 'KEYS_C': '#ad1457',
          'KEYS_G': '#880e4f', 'KEYS_GR': '#880e4f', 'INJECT': '#f39c12', 'INJECT_P': '#f39c12'}
def color(n):
    if n in COLORS: return COLORS[n]
    if n.startswith('J7_'): return '#7f8c8d'
    base = {'CLK': '#2980b9', 'STB': '#16a085', 'DATA': '#27ae60', 'KP': '#c2185b', 'KC': '#ad1457', 'ETH': '#6d4c41'}
    return base[n.split('_')[0]]

# ---------------------------------------------------------------- Checks
def pos(c, p): return C[c]['pins'][p]
used = {}
for name, c in C.items():
    for p, xy in c['pins'].items():
        if not (0 <= xy[0] < W and 0 <= xy[1] < H): sys.exit('%s.%s outside the board %s' % (name, p, xy))
        if xy in used: sys.exit('hole %s used twice: %s.%s and %s' % (xy, name, p, used[xy]))
        used[xy] = '%s.%s' % (name, p)
seen = {}
for n, members in N.items():
    for m in members:
        if m in seen: sys.exit('%s.%s in two nets: %s, %s' % (m[0], m[1], seen[m], n))
        seen[m] = n

# Wires per net: Prim tree with real path lengths. Starting at the first pin, the next pin to connect is always
# the one closest (over free holes, other pads blocked) to a pin of the same net that is already connected.
# This avoids chains that run across the board and back.
from collections import deque
def bfs(src, blocked):
    dist, org = {}, {}
    dq = deque()
    for p in src: dist[p] = 0; org[p] = p; dq.append(p)
    while dq:
        u = dq.popleft()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            v = (u[0] + dx, u[1] + dy)
            if v in dist or not (0 <= v[0] < W and 0 <= v[1] < H) or v in blocked: continue
            dist[v] = dist[u] + 1; org[v] = org[u]; dq.append(v)
    return dist, org
# Internally connected pins: only one of them needs a wire, and a wire may end at any of them.
# Pico: all GND pins are on the ground plane (Pico 2 W datasheet). W5500 module: GND A1/A2/B1 connected on the
# module (plausible, not measured; check with a continuity tester before building).
INTERNAL = {'GND': [[('U3', k) for k in (3, 8, 13, 18, 23, 28, 33, 38)],
                    [('U4', 'A1'), ('U4', 'A2'), ('U4', 'B1')]]}
wires = []
for n, members in N.items():
    units = []                                        # per unit: list of (name, hole)
    groups = INTERNAL.get(n, [])
    seen_g = set()
    for m in members:
        gi = next((k for k, g in enumerate(groups) if m in g), None)
        if gi is None: units.append([('%s.%s' % m, pos(*m))])
        elif gi not in seen_g:
            seen_g.add(gi); units.append([('%s.%s' % p, pos(*p)) for p in groups[gi]])
    allpts = {xy for u in units for _, xy in u}
    blocked = {xy for xy in used if xy not in allpts}
    tree = {xy: nm for nm, xy in units[0]}
    todo = list(range(1, len(units)))
    while todo:
        dist, org = bfs(tree, blocked)
        best = min(((dist.get(xy, 1e9), i, nm, xy) for i in todo for nm, xy in units[i]))
        _, i, nm, xy = best
        tp = org[xy]
        if tp != xy: wires.append((n, nm, xy, tree[tp], tp))
        for nm2, xy2 in units[i]: tree[xy2] = nm2
        todo.remove(i)
# Add the pins where wires now end to the net (for KiCad); unused group pins stay free
for n, groups in INTERNAL.items():
    ends = {e for w in wires if w[0] == n for e in (w[1], w[3])}
    for g in groups:
        for p in g:
            if '%s.%s' % p in ends and p not in N[n]: N[n].append(p)

# Wire paths: right angles on a half grid (channels between the holes), Dijkstra per wire.
# Costs: step 1, bend 3, other net on the same segment 60 (avoid), crossing 4,
# other pads blocked. Result: routes[i] = corner points in hole coordinates (half values = between holes).
import heapq
def route_all():
    GW, GH = 2 * W - 1, 2 * H - 1
    pads = {(2 * x, 2 * y) for (x, y) in used}
    edge_net = {}                     # ((a),(b)) -> set(nets)
    node_net = {}                     # node -> set(nets)
    DIRS = [(1, 0), (-1, 0), (0, 1), (0, -1)]
    routes = []
    order = sorted(range(len(wires)), key=lambda i: -(abs(wires[i][2][0] - wires[i][4][0]) + abs(wires[i][2][1] - wires[i][4][1])))
    result = {}
    for i in order:
        n, _, a, _, b = wires[i]
        s, t = (2 * a[0], 2 * a[1]), (2 * b[0], 2 * b[1])
        dist = {(s, -1): 0.0}; prev = {}
        pq = [(0.0, s, -1)]
        best = None
        while pq:
            d, u, du = heapq.heappop(pq)
            if d > dist.get((u, du), 1e18): continue
            if u == t: best = (u, du); break
            for k, (dx, dy) in enumerate(DIRS):
                v = (u[0] + dx, u[1] + dy)
                if not (0 <= v[0] < GW and 0 <= v[1] < GH): continue
                if v in pads and v != t: continue
                e = (min(u, v), max(u, v))
                c = 1.0
                if du not in (-1, k): c += 3.0
                others = edge_net.get(e, set()) - {n}
                if others: c += 60.0
                if node_net.get(v, set()) - {n}:
                    c += 4.0
                    if v != t and du not in (-1, k): c += 20.0     # do not bend on another net's wire
                nd = d + c
                if nd < dist.get((v, k), 1e18):
                    dist[(v, k)] = nd; prev[(v, k)] = (u, du)
                    heapq.heappush(pq, (nd, v, k))
        path = []
        st = best
        while st is not None:
            path.append(st[0]); st = prev.get(st)
        path.reverse()
        for u, v in zip(path, path[1:]):
            edge_net.setdefault((min(u, v), max(u, v)), set()).add(n)
        for u in path:
            node_net.setdefault(u, set()).add(n)
        corners = [path[0]]
        for k in range(1, len(path) - 1):
            p0, p1, p2 = path[k - 1], path[k], path[k + 1]
            if (p1[0] - p0[0], p1[1] - p0[1]) != (p2[0] - p1[0], p2[1] - p1[1]): corners.append(p1)
        corners.append(path[-1])
        result[i] = [(x / 2, y / 2) for x, y in corners]
    return [result[i] for i in range(len(wires))]
routes = route_all()
def route_len_mm(r):
    return sum(abs(b[0] - a[0]) + abs(b[1] - a[1]) for a, b in zip(r, r[1:])) * 2.54
def is_elko(c): return 'electrolytic' in c['desc']

# ---------------------------------------------------------------- SVG
def X(x): return OX + (x - BOARD[0]) * P
def Y(y): return OY + (y - BOARD[1]) * P
BW, BH = (BOARD[2] - BOARD[0]) * P, (BOARD[3] - BOARD[1]) * P
svg = []
add = svg.append
SW, SH = OX * 2 + BW + 330, OY + BH + 40
add('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
    'font-family="Helvetica, Arial, sans-serif">' % (SW, SH, SW, SH))
add('<rect width="100%" height="100%" fill="white"/>')
add('<text x="%d" y="28" font-size="18" font-weight="bold">Sundance bridge, perfboard 70 x 90 mm '
    '(%d x %d holes, columns 1–%d, rows A–Z) – component side (labeled side)</text>' % (OX, W, H, W))
SUB = ('Insulated wires run on the back, shown through the board here. ' +
       'Soldering from the back, everything is mirrored. J7 pinout: %s' % ('PLAUSIBLE, NOT MEASURED' if UNMEASURED else 'measured'))
add('<text x="%d" y="50" font-size="12">%s</text>' % (OX, SUB))
add('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="#2e6b4f" fill-opacity="0.18" stroke="#1d4a36" rx="4"/>'
    % (X(BOARD[0]), Y(BOARD[1]), BW, BH))
for mx, my in ((BOARD[0] + 0.85, BOARD[1] + 0.85), (BOARD[2] - 0.85, BOARD[1] + 0.85),
               (BOARD[0] + 0.85, BOARD[3] - 0.85), (BOARD[2] - 0.85, BOARD[3] - 0.85)):   # mounting holes about 3 mm
    add('<circle cx="%.1f" cy="%.1f" r="%.1f" fill="white" stroke="#1d4a36"/>' % (X(mx), Y(my), P * 0.6))
for x in range(W):
    for y in range(H):
        add('<circle cx="%.1f" cy="%.1f" r="4.5" fill="#d9c9a0" fill-opacity="0.45"/><circle cx="%.1f" cy="%.1f" r="1.6" fill="#2e6b4f" fill-opacity="0.5"/>'
            % (X(x), Y(y), X(x), Y(y)))
for x in range(W):
    add('<text x="%.1f" y="%.1f" font-size="8" text-anchor="middle" fill="#2e6b4f">%d</text>' % (X(x), Y(H - 1) + P * 0.95, x + 1))
for y in range(H):
    add('<text x="%.1f" y="%.1f" font-size="8" text-anchor="middle" fill="#2e6b4f">%s</text>' % (X(-0.95), Y(y) + 3, row_name(y)))
# edge pads (unused)
for side, ex in EDGE_X.items():
    for y in EDGE_ROWS:
        add('<ellipse cx="%.1f" cy="%.1f" rx="%.1f" ry="%.1f" fill="#d9c9a0" fill-opacity="0.3"/>' % (X(ex), Y(y), P * 0.53, P * 0.35))
# part bodies
for name, c in C.items():
    if c['box']:
        x0, y0, x1, y1 = c['box']
        add('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="#ffffff" fill-opacity="0.25" '
            'stroke="#333" stroke-width="1.2" rx="3"/>' % (X(x0), Y(y0), X(x1) - X(x0), Y(y1) - Y(y0)))
    elif len(c['pins']) == 2:
        (a, b) = list(c['pins'].values())
        add('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#555" stroke-width="7" '
            'stroke-linecap="round" opacity="0.35"/>' % (X(a[0]), Y(a[1]), X(b[0]), Y(b[1])))
# wires
for i, (n, an, a, bn, b) in enumerate(wires, 1):
    r = routes[i - 1]
    add('<g class="wire" id="w%d" data-nr="%d" data-net="%s" data-a="%s" data-b="%s" data-pa="%.1f,%.1f" data-pb="%.1f,%.1f">'
        % (i, i, n, an, bn, X(a[0]), Y(a[1]), X(b[0]), Y(b[1])))
    add('<polyline points="%s" fill="none" stroke="%s" stroke-width="2.6" stroke-linejoin="round" stroke-opacity="1"/>'
        % (' '.join('%.1f,%.1f' % (X(x), Y(y)) for x, y in r), color(n)))
    # number in the middle of the longest segment
    sa, sb = max(zip(r, r[1:]), key=lambda s: abs(s[1][0] - s[0][0]) + abs(s[1][1] - s[0][1]))
    tx, ty = (X(sa[0]) + X(sb[0])) / 2, (Y(sa[1]) + Y(sb[1])) / 2
    add('<circle cx="%.1f" cy="%.1f" r="7" fill="white" stroke="%s"/>' % (tx, ty, color(n)))
    add('<text x="%.1f" y="%.1f" font-size="8" text-anchor="middle">%d</text>' % (tx, ty + 3, i))
    add('</g>')
# pads and pin labels
WIRED = {e for w in wires for e in (w[1], w[3])}
for name, c in C.items():
    for p, (x, y) in c['pins'].items():
        sq = p == 1 or p in ('A', 'G')
        if sq:
            add('<rect x="%.1f" y="%.1f" width="9" height="9" fill="#b87333"/>' % (X(x) - 4.5, Y(y) - 4.5))
        else:
            add('<circle cx="%.1f" cy="%.1f" r="4.5" fill="#b87333"/>' % (X(x), Y(y)))
        # label only pins with a wire; without a pin name: pin number, + / − for electrolytics
        if '%s.%s' % (name, p) not in WIRED: continue
        lab = c['pl'].get(p) or ({1: '+', 2: '−'}.get(p) if is_elko(c) else None) or str(p)
        add('<text x="%.1f" y="%.1f" font-size="7" text-anchor="middle" fill="#000">%s</text>'
            % (X(x), Y(y) - 6, lab))
    xs = [xy[0] for xy in c['pins'].values()]; ys = [xy[1] for xy in c['pins'].values()]
    lx, ly = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    add('<text x="%.1f" y="%.1f" font-size="11" font-weight="bold" text-anchor="middle" fill="#1a237e">%s</text>'
        % (X(lx), Y(ly) + 4, name))
# pin 1 of the ICs and the Pico: red ring around the pad, label "Pin 1"; DIP notch on the short side at pin 1
for ref in ('U1', 'U2', 'U3'):
    c = C[ref]
    px, py = c['pins'][1]
    add('<circle cx="%.1f" cy="%.1f" r="8" fill="none" stroke="#e53935" stroke-width="2.5"/>' % (X(px), Y(py)))
    add('<text x="%.1f" y="%.1f" font-size="10" font-weight="bold" fill="#e53935" text-anchor="middle">Pin 1</text>'
        % (X(px), Y(py) + 18))
    if ref in ('U1', 'U2'):
        x0, y0, x1, y1 = c['box']
        add('<path d="M %.1f %.1f a 6 6 0 0 1 0 12" fill="#333"/>' % (X(x0), (Y(y0) + Y(y1)) / 2 - 6))
# jumpers in their start position: blue jumper body over both pins, note below
JUMPER_START = [('JP1', 'C', 'P', 'Start: C-P (read only)', 'later G-C = press keys'),
                ('JP2', 1, 2, 'Start: on (Pico from spa)', 'off = USB only')]
for ref, pa, pb, t1, t2 in JUMPER_START:
    (ax, ay), (bx, by) = C[ref]['pins'][pa], C[ref]['pins'][pb]
    x0, x1 = X(min(ax, bx)) - P * 0.42, X(max(ax, bx)) + P * 0.42
    add('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="4" fill="#1565c0" fill-opacity="0.55" stroke="#0d47a1" stroke-width="2"/>'
        % (x0, Y(ay) - P * 0.42, x1 - x0, P * 0.84))
    tx, ty = (x0 + x1) / 2, Y(ay) + P * 0.95
    for k, t in enumerate((t1, t2)):
        add('<text x="%.1f" y="%.1f" font-size="%d" font-weight="%s" text-anchor="middle" fill="#0d47a1" '
            'paint-order="stroke" stroke="#fff" stroke-width="3">%s</text>' % (tx, ty + k * 10, 9 - k, 'bold' if k == 0 else 'normal', t))
# notches of the box headers (side of the odd pin row) and Pico USB
for jn in ('J1', 'J2', 'J3'):
    x0 = min(xy[0] for xy in C[jn]['pins'].values())
    y0 = min(xy[1] for xy in C[jn]['pins'].values())
    add('<rect x="%.1f" y="%.1f" width="%d" height="5" fill="#333"/>' % (X(x0 + 2) - P * 0.6, Y(y0 - 0.9) - 5, int(P * 1.2)))
    add('<text x="%.1f" y="%.1f" font-size="8" text-anchor="middle">%s</text>'
        % (X(x0 + 2), Y(y0 - 0.9) - 8, 'notch (as on the analyzer cable)' if jn == 'J3' else 'notch (align as on J7)'))
ux = X(C['U3']['box'][0])
add('<rect x="%.1f" y="%.1f" width="12" height="%d" fill="#999"/>' % (ux - 10, Y(19.5) - 12, 24))
add('<text x="%.1f" y="%.1f" font-size="8" fill="#fff" transform="rotate(-90 %.1f %.1f)" text-anchor="middle">USB</text>'
    % (ux - 13, Y(19.5), ux - 13, Y(19.5)))
if UNMEASURED:
    add('<text x="%.1f" y="%.1f" font-size="38" font-weight="bold" fill="red" fill-opacity="0.25" '
        'text-anchor="middle" transform="rotate(-20 %.1f %.1f)">J7 NOT MEASURED</text>'
        % (OX + BW / 2, OY + BH / 2, OX + BW / 2, OY + BH / 2))
# legend
lx = OX + BW + 25
add('<text x="%d" y="%d" font-size="13" font-weight="bold">Nets</text>' % (lx, OY + 10))
legend = ['GND', '3V3', '3V3_ETH', '5V', 'VSYS_D', 'VSYS', '12V', '12V_F', 'CLK', 'STB', 'DATA', 'KEYS_P', 'KEYS_C', 'KEYS_G', 'INJECT', 'ETH_SCK']
for i, n in enumerate(legend):
    y = OY + 30 + i * 18
    add('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="3"/>' % (lx, y - 4, lx + 24, y - 4, color(n)))
    add('<text x="%d" y="%d" font-size="11">%s</text>' % (lx + 30, y, 'ETH (W5500, optional)' if n == 'ETH_SCK' else n))
y = OY + 30 + len(legend) * 18
add('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#7f8c8d" stroke-width="3"/>' % (lx, y - 4, lx + 24, y - 4))
add('<text x="%d" y="%d" font-size="11">J1↔J2 1:1 (except KEYS)</text>' % (lx + 30, y))
y += 30
add('<text x="%d" y="%d" font-size="13" font-weight="bold">J7 pinout</text>' % (lx, y))
for k in sorted(J7):
    y += 16
    add('<text x="%d" y="%d" font-size="11">Pin %d: %s%s</text>'
        % (lx, y, k, J7[k], '  (split)' if k == KEYS else ''))
y += 26
for t in ['Pico: GP2 DATA, GP3 KEYS_P, GP4 KEYS_C,', '      GP5 CLK, GP6 STB, GP7 INJECT',
          'Square pad = pin 1 / anode / G', 'Numbers = wire list perfboard.md']:
    add('<text x="%d" y="%d" font-size="11">%s</text>' % (lx, y, t)); y += 15
add('</svg>')
open(os.path.join(HERE, 'perfboard.svg'), 'w', encoding='utf-8').write('\n'.join(svg))

# ---------------------------------------------------------------- Interactive view (HTML)
# The same plan; click a wire = soldered (state stored in the browser, localStorage).
wire_rows = []
for i, (n, an, a, bn, b) in enumerate(wires, 1):
    r = routes[i - 1]
    via = ' → '.join(hl(*xy) for xy in r[1:-1]) or 'straight'
    wire_rows.append({'nr': i, 'net': n, 'a': an, 'pa': hl(*a), 'b': bn, 'pb': hl(*b), 'via': via,
                      'len': int(round(route_len_mm(r) + 10, -1)), 'col': color(n)})
def location(c):
    """Position on the board in board coordinates (row A-Z + column 1-31)."""
    pins = c['pins']
    if len(pins) <= 3:
        def nm(p):
            if is_elko(c) and p == 1: return '+'
            if is_elko(c) and p == 2: return '−'
            return c['pl'].get(p, p)
        return ', '.join('%s %s' % (nm(p), hl(*xy)) for p, xy in pins.items())
    first = 1 if 1 in pins else 'A1'
    xs = [xy[0] for xy in pins.values()]; ys = [xy[1] for xy in pins.values()]
    return 'pin %s at %s, area %s–%s' % (first, hl(*pins[first]), hl(min(xs), min(ys)), hl(max(xs), max(ys)))
def part_bbox(c):
    if c['box']:
        x0, y0, x1, y1 = c['box']
        return [X(x0), Y(y0), X(x1) - X(x0), Y(y1) - Y(y0)]
    xs = [xy[0] for xy in c['pins'].values()]; ys = [xy[1] for xy in c['pins'].values()]
    return [X(min(xs)) - P / 2, Y(min(ys)) - P / 2, (max(xs) - min(xs) + 1) * P, (max(ys) - min(ys) + 1) * P]
part_rows = []
for name, c in C.items():
    items = [{'art': a, 'name': ART[a][0], 'url': ART[a][1], 'qty': q, 'note': note} for a, q, note in PARTS[name]]
    part_rows.append({'ref': name, 'desc': c['desc'], 'loc': location(c),
                      'bbox': [round(v, 1) for v in part_bbox(c)], 'lan': name in LAN_PARTS, 'items': items})
extra_rows = [{'art': a, 'name': ART[a][0], 'url': ART[a][1], 'qty': q, 'note': note} for a, q, note in EXTRA]
html_tpl = open(os.path.join(HERE, 'perfboard_view.html.in'), encoding='utf-8').read()
import hashlib
key = 'sundance_perfboard_' + hashlib.sha1(json.dumps(wire_rows).encode()).hexdigest()[:10]   # parts: KEY + '_parts'; a different plan gets its own state
html = (html_tpl.replace('@@SVG@@', '\n'.join(svg))
        .replace('@@WIRES@@', json.dumps(wire_rows, ensure_ascii=False))
        .replace('@@PARTS@@', json.dumps(part_rows, ensure_ascii=False))
        .replace('@@EXTRA@@', json.dumps(extra_rows, ensure_ascii=False))
        .replace('@@ORDER@@', json.dumps(order_rows(), ensure_ascii=False))
        .replace('@@KEY@@', key)
        )
open(os.path.join(HERE, 'perfboard.html'), 'w', encoding='utf-8').write(html)

# ---------------------------------------------------------------- Markdown
md = []
md.append('# Perfboard build – part list and wire list\n')
md.append('Generated by `hardware/perfboard.py` from `hardware/j7_pinout.json`. Plan: [perfboard.svg](perfboard.svg), '
          'interactive: [perfboard.html](perfboard.html). Circuit and background: [../docs/hardware.md](../docs/hardware.md).\n')
if UNMEASURED:
    md.append('> **J7 pinout not measured (only plausible).** Do not build like this. Measure J7 first, '
              'fill in `j7_pinout.json`, set `status` to `"measured"` and run the script again.\n')
md.append('Board: double-sided perfboard 70 × 90 mm, %d × %d holes, fully used. Holes are named as printed on the board: '
          'row A–Z (A at the bottom, Z at the top) + column 1–%d (left to right), e.g. `K12`. View from the '
          'labeled side (= component side). Half positions like `K/L 12` = between two holes.\n' % (W, H, W))
md.append('## Parts\n\n| Ref | Part | reichelt no. (example) | Position |\n|---|---|---|---|')
for name, c in C.items():
    arts = ', '.join(('%d × ' % q if q > 1 else '') + a + (' (%s)' % note if note else '') for a, q, note in PARTS[name])
    md.append('| %s | %s | %s | %s |' % (name, c['desc'], arts, location(c)))
md.append('\n### Order list\n\n| Order no. | Article | Qty |\n|---|---|---|')
for o in order_rows():
    md.append('| %s | %s | %d |' % (o['art'], o['name'], o['need']))
md.append('\nQuantities include the LAN option (U4, PS2, C5) and 2 cable glands. The reichelt numbers are examples; any equivalent part works.')
md.append('\nAll parts are through-hole (DIP, axial, radial, SIP), no SMD. Wiring: insulated wire (e.g. enamelled wire 0.2 mm or wire-wrap wire).\n')
md.append('## Pico connections\n\n| Pico pin | GPIO | Signal |\n|---|---|---|')
for k, g, s in [(4, 'GP2', 'DATA (U1 3Y)'), (5, 'GP3', 'KEYS panel (U1 4Y)'), (6, 'GP4', 'KEYS controller (U1 5Y)'),
                (7, 'GP5', 'CLK (U1 1Y)'), (9, 'GP6', 'STB (U1 2Y)'), (10, 'GP7', 'INJECT → 1 kΩ (R8) → U2 1B, 10 kΩ to GND there'),
                (36, '3V3(OUT)', 'VCC U1 (U4 gets its own 3.3 V from PS2)'), (39, 'VSYS', '5 V through JP2 and D1 (without the jumper USB only)'),
                (21, 'GP16', 'W5500 MISO (U4)'), (22, 'GP17', 'W5500 CS (U4)'),
                (24, 'GP18', 'W5500 SCK (U4)'), (25, 'GP19', 'W5500 MOSI (U4)'), (26, 'GP20', 'W5500 RST (U4)'),
                (27, 'GP21', 'W5500 INT (U4)')]:
    md.append('| %d | %s | %s |' % (k, g, s))
pico_gnd = sorted({int(e[3:]) for w in wires if w[0] == 'GND' for e in (w[1], w[3]) if e.startswith('U3.')})
md.append('| %s | GND | GND (the Pico GND pins are connected internally; only these are wired) |' % ', '.join(map(str, pico_gnd)))
md.append('\n## Wire list\n\nEach line is one wire on the back (insulated wire). Numbers as in the plan. Wires run at right angles; corner points with `/` lie between two holes. Length includes about 10 mm for stripping.\n')
md.append('| No | Net | from | hole | to | hole | path (corners) | length approx. |\n|---|---|---|---|---|---|---|---|')
for i, (n, an, a, bn, b) in enumerate(wires, 1):
    r = routes[i - 1]
    via = ' → '.join(hl(*xy) for xy in r[1:-1]) or 'straight'
    md.append('| %d | %s | %s | %s | %s | %s | %s | %d mm |' % (i, n, an, hl(*a), bn, hl(*b), via,
                                                                       round(route_len_mm(r) + 10, -1)))
jp1, jp2 = C['JP1']['pins'], C['JP2']['pins']
md.append('\n## Jumpers\n\n| Jumper | Position | Start position | Later / special case |\n|---|---|---|---|')
md.append('| JP1 (KEYS path) | %s | **C-P** (%s–%s): panel directly to the controller, the Pico only reads | '
          '**G-C** (%s–%s): keys through the OR gate, pressing keys possible (only after reading works; the firmware detects the position by itself) |'
          % (', '.join('%s %s' % (p, hl(*xy)) for p, xy in jp1.items()), hl(*jp1['C']), hl(*jp1['P']), hl(*jp1['G']), hl(*jp1['C'])))
md.append('| JP2 (Pico power) | %s | **on**: Pico powered from the spa (PS1 → D1 → VSYS) | '
          '**off**: Pico only from a USB supply; without USB the Pico is off, and with JP1 on C-P the panel keeps working |'
          % ', '.join('%s %s' % (C['JP2']['pl'][p], hl(*xy)) for p, xy in jp2.items()))
md.append('\nThe plan shows the start positions in blue. The two jumpers are independent of each other.')
md.append('''
## Assembly and test

1. Place the parts as in the plan: female headers for the Pico, IC sockets for U1/U2 (notch/pin 1 = square pad), box headers J1/J2 with the notch as on the original J7, J3 aligned the same way.
2. Solder the wires from the list and tick off each finished wire (e.g. in perfboard.html).
3. **Without ICs and Pico:** check continuity J1 pin k ↔ J2 pin k for every pin except KEYS; KEYS between J1 and J2 must be **open**, and closed with JP1 on C-P.
4. No short between 12V, 12V_F, 5V, 3V3 and GND. Without the Pico, GND at C1 and U4 is still open: these parts are grounded through the Pico's internal GND connections (several GND pins of one part are wired only once). F1: continuity 12V ↔ 12V_F (a few ohms).
5. Plug JP2 (jumper 5 V → D1) on. Feed only 12 V into J1 (bench supply, current-limited): 5 V at the regulator output (PS1 Vout) and at U2 pin 14.
6. Insert the Pico (without U1/U2): 3.3 V at U1 pin 1.
7. Insert U1/U2, jumpers in the start position (JP1 **C-P**, JP2 **on**), adapter between controller and panel: the panel must work normally. Logic analyzer with a 1:1 ribbon cable on J3: the client with the default channels (`clk=D7,strobe=D6,data=D5,keys=D4`) shows frames as before; KEYS of the panel side additionally on D3. Check with a multimeter first: J3 pins 1–3 and 9 open, no pin above 5 V.
8. Only after reading works with the firmware, set JP1 to **G-C** (spa off); the firmware then shows "Read/write". Test pressing keys with Display/Invert.

**Powering the Pico from a USB supply:** pull JP2 and connect a 5 V USB supply to the Pico. U2 and therefore the panel keys stay on PS1 (a few mA from 12 V); the Pico draws nothing from the spa. With LAN, U4 stays on PS2 (12 V). Without JP2 and without USB the Pico is off, and the panel still works (INJECT pulled low through 10 kΩ).

Plug and unplug at the controller only with the power off (mains voltage).
''')
open(os.path.join(HERE, 'perfboard.md'), 'w', encoding='utf-8').write('\n'.join(md))
print('OK: %d parts, %d nets, %d wires%s' % (len(C), len(N), len(wires), ' (J7 pinout not measured)' if UNMEASURED else ''))
