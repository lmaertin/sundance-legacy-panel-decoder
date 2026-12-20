#!/bin/sh
# Host tests: dump recordings (Python client as reference), build the C++ parts and compare.
set -e
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
OUT=${TMPDIR:-/tmp}/sundance_fw_test
mkdir -p "$OUT"
PY="$ROOT/.venv/bin/python"
for r in 12-00_8-00 29_9_12-45 F1L_U_CirC swap2 light_test; do
  "$PY" "$ROOT/firmware/test/dump_frames.py" "$ROOT/recordings/$r"* > "$OUT/$r.txt"
done
"$PY" "$ROOT/firmware/test/dump_frames.py" "$ROOT/recordings/messung_keys/taste_display_20261212-162505.sr" \
  clk=D6,strobe=D5,data=D4,keys=D7 > "$OUT/taste_display.txt"
c++ -std=c++17 -O1 -Wall -Wextra -fsanitize=address,undefined -o "$OUT/test_host" \
  "$ROOT/firmware/test/test_host.cpp" "$ROOT"/firmware/sundance_bridge/protocol.cpp \
  "$ROOT"/firmware/sundance_bridge/spa_state.cpp "$ROOT"/firmware/sundance_bridge/controller.cpp
"$OUT/test_host" "$OUT"/*.txt
c++ -std=c++17 -O1 -Wall -Wextra -fsanitize=address,undefined -o "$OUT/test_settings" \
  "$ROOT/firmware/test/test_settings.cpp" "$ROOT/firmware/sundance_bridge/settings_json.cpp"
"$OUT/test_settings"
