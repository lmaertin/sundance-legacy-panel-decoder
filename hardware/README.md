# Hardware: bridge adapter board

Description, circuit, BOM, jumpers and test steps: [../docs/hardware.md](../docs/hardware.md). This folder holds the source files for both builds.

| Path | Content |
|---|---|
| `j7_pinout.json` | J7 pin → signal (measured 2026-12-12) – the source for everything below |
| `perfboard.py` | perfboard generator: writes [perfboard.svg](perfboard.svg) (plan), [perfboard.md](perfboard.md) (part list, wire list, jumpers, test steps) and `perfboard.html` (interactive checklist, template `perfboard_view.html.in`). Also defines the parts, order numbers and nets used by the PCB |
| `kicad_perfboard.py` → `kicad/` | KiCad 10 view of the perfboard: footprints on the exact hole positions, wires as lines on user layers, no tracks; renders `render_top.png`, `render_angled.png`; custom footprint and 3D model of the W5500 module |
| `kicad_jlc.py` → `kicad_jlc/` | **PCB Rev 1**, 84 × 76 mm, 2 layers; renders and Gerber/drill ZIP in `kicad_jlc/manufacturing/` ([kicad_jlc/README.md](kicad_jlc/README.md)) |

`perfboard.html` is a self-contained page: download it and open it locally in a browser. Click wires and parts to mark them as soldered (stored in the browser), mirror the view for the solder side, or use the guided mode wire by wire.

Regenerate (KiCad's bundled Python; on macOS e.g. `/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3`):

```bash
python3 hardware/perfboard.py
$KICAD_PYTHON hardware/kicad_perfboard.py           # also provides the W5500 footprint for the PCB
STAGE=route $KICAD_PYTHON hardware/kicad_jlc.py
hardware/kicad_jlc/export_manufacturing.sh          # DRC, Gerber, drill files, ZIP, renders
```

The scripts look for the KiCad footprint library at the usual macOS and Linux locations; set `KICAD_FP_DIR` (footprints) and `KICAD_CLI` (kicad-cli) otherwise.

Box headers J1/J2/J3: pin 1 top right (▽ on the PCB), pin 2 below it, pin 3 to the left of pin 1.

> [!NOTE]
> The perfboard build is tested and in daily use since 2026-12-19. PCB Rev 1 is DRC clean and its nets match the perfboard netlist, but it has not been manufactured or tested yet.
