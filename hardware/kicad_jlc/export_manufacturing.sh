#!/bin/sh
# Gerber and drill files for PCB manufacturers (e.g. JLCPCB) from sundance_bridge.kicad_pcb, zipped,
# plus DRC report and 3D renders. Set KICAD_CLI if kicad-cli is not at the macOS default location.
set -e
cd "$(dirname "$0")"
CLI="${KICAD_CLI:-}"
if [ -z "$CLI" ]; then
    for c in "$HOME/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli" \
             /Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli "$(command -v kicad-cli || true)"; do
        [ -x "$c" ] && CLI="$c" && break
    done
fi
rm -rf manufacturing && mkdir -p manufacturing/gerber
"$CLI" pcb drc --severity-all -o manufacturing/drc.rpt sundance_bridge.kicad_pcb | grep Found
"$CLI" pcb export gerbers --layers F.Cu,B.Cu,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts \
    --subtract-soldermask --no-protel-ext -o manufacturing/gerber/ sundance_bridge.kicad_pcb >/dev/null
"$CLI" pcb export drill --format excellon --excellon-units mm --excellon-separate-th \
    -o manufacturing/gerber/ sundance_bridge.kicad_pcb >/dev/null
(cd manufacturing/gerber && zip -q ../sundance_bridge_rev1_gerber.zip *)
"$CLI" pcb render --side top -w 1800 -h 1630 -o render_top.png sundance_bridge.kicad_pcb >/dev/null
"$CLI" pcb render --rotate "-45,0,20" --zoom 0.9 -w 1600 -h 1200 -o render_angled.png sundance_bridge.kicad_pcb >/dev/null
echo "done: $(pwd)/manufacturing/sundance_bridge_rev1_gerber.zip"
