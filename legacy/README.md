# Legacy material (superseded)

Early exploration from November 2026, kept for reference. **Superseded** by the decoder, client and documentation in the repository root – some conclusions here turned out wrong (e.g. sampling on the falling clock edge, "digits are not standard 7-segment").

| Path | Content |
|---|---|
| `early_tools/scripts/` | first capture helpers (guided Jet 1 / warmer / cooler captures, polling monitor) and the first frame decoder `sundance_panel96_decode.py` |
| `early_tools/tests/` | unit tests for those scripts |
| `early_tools/recordings/` | the four annotated 8 MHz captures plus a boot capture, with annotation JSON from sundance-capture-cockpit (the same captures as `recordings/` as `.sr`) |
| `sundance_595165_analysis_bundle.zip` | analysis that modelled the panel as a 74HC595/74HC165 shift-register chain: analyzer script, per-frame CSVs and reports |

The 2.3 GB of raw 24 MHz `samples.bin` captures from that phase are not included.
