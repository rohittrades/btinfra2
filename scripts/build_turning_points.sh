#!/usr/bin/env bash
# Build turningpoint's signal files for tp_zone_long, one stock at a time:
# the unified file plus its daily and weekly position files, written to the
# shared store. Runs turningpoint's own CLIs in turningpoint's own venv; needs
# liveohlc (:8765) and zonedet (:7329) up.
#
#   scripts/build_turning_points.sh RELIANCE TCS INFY
#   FROM=2019-03-12 TO=2026-05-29T15:30:00 scripts/build_turning_points.sh SBIN
set -euo pipefail

TP_ROOT=${TP_ROOT:-/Users/rohitchaudhary/SuperTrader/turningpoint}
OUT=${OUT:-/Users/rohitchaudhary/SuperTrader/databases/turning_points}
FROM=${FROM:-2019-03-12}
TO=${TO:-2026-05-29T15:30:00}
INTERVAL=${INTERVAL:-60minute}

[ $# -gt 0 ] || { echo "usage: $0 SYMBOL [SYMBOL ...]" >&2; exit 2; }
mkdir -p "$OUT"
cd "$TP_ROOT"
for sym in "$@"; do
  f="$OUT/unified_${sym}_${INTERVAL}_${FROM}_${TO%%T*}.parquet"
  echo "=== $sym -> $f  ($(date +%H:%M:%S))"
  ./venv/bin/python -m scripts.unified_sample "$sym" "$INTERVAL" "$FROM" "$TO" -o "$f"
  ./venv/bin/python -m zone_proximity position "$f" > /dev/null
  ./venv/bin/python -m zone_proximity position "$f" --zone-interval week > /dev/null
  echo "=== $sym done ($(date +%H:%M:%S))"
done
