#!/bin/bash
# Firmware update over the network: build, upload to the bridge (POST /api/update), wait for the reboot.
#
#   firmware/ota.sh                      # bridge at sundance-bridge.local
#   firmware/ota.sh 192.168.1.57         # or by address
#   firmware/ota.sh HOST --no-build      # upload the last build again
#
# Admin password: environment variable SUNDANCE_ADMIN_PASS, otherwise asked for (not echoed).
# On the setup access point (192.168.4.1) no password is needed; just press Enter.
# The first install with the 1 MB filesystem layout must be done over USB (BOOTSEL), see README.
set -euo pipefail

HOST="${1:-sundance-bridge.local}"
BUILD_FIRST=1
[ "${2:-}" = "--no-build" ] && BUILD_FIRST=0
HERE="$(cd "$(dirname "$0")" && pwd)"
FQBN="rp2040:rp2040:rpipico2w:flash=4194304_1048576"
BUILD="${SUNDANCE_BUILD_DIR:-$HOME/.cache/sundance_fw_build}"
BIN="$BUILD/sundance_bridge.ino.bin"
URL="http://$HOST"

if [ -z "${SUNDANCE_ADMIN_PASS:-}" ]; then
  read -r -s -p "Admin password for $HOST: " SUNDANCE_ADMIN_PASS
  echo
fi
# password via a curl config on stdin, so it does not show up in the process list
auth() { printf 'user = "admin:%s"\n' "$SUNDANCE_ADMIN_PASS"; }
info() { auth | curl -4 -sS -m 5 -K - "$URL/api/info"; }

if [ "$BUILD_FIRST" = 1 ]; then
  echo "== build"
  arduino-cli compile --fqbn "$FQBN" --build-path "$BUILD" "$HERE/sundance_bridge" | grep -E "Sketch uses|Der Sketch" || true
fi
[ -f "$BIN" ] || { echo "no build at $BIN" >&2; exit 1; }

echo "== running on $HOST"
BEFORE="$(info)" || { echo "bridge not reachable at $URL (or wrong password)" >&2; exit 1; }
echo "$BEFORE"
UP_BEFORE="$(echo "$BEFORE" | sed -n 's/.*"uptime":\([0-9]*\).*/\1/p')"

echo "== upload $(wc -c < "$BIN" | tr -d ' ') bytes"
RESP="$(auth | curl -4 -sS -m 120 -K - -F "firmware=@$BIN;type=application/octet-stream" "$URL/api/update")"
echo "$RESP"
echo "$RESP" | grep -q '"ok":true' || { echo "update refused" >&2; exit 1; }

echo "== waiting for the reboot"
sleep 8
for i in $(seq 1 30); do
  if AFTER="$(info 2>/dev/null)"; then
    UP="$(echo "$AFTER" | sed -n 's/.*"uptime":\([0-9]*\).*/\1/p')"
    if [ -n "$UP" ] && [ "$UP" -lt "$UP_BEFORE" ]; then
      echo "$AFTER"
      echo "== done"
      exit 0
    fi
  fi
  sleep 3
done
echo "bridge did not come back within 100 s; check the LED, or flash over USB" >&2
exit 1
