#!/usr/bin/env bash
# Build turningpoint's signal files for tp_zone_long, one stock at a time:
# the unified file plus one position file per zone map, written to the
# shared store. Runs turningpoint's own CLIs in turningpoint's own venv; needs
# liveohlc (:8765) and zonedet (:7329) up.
#
#   scripts/build_turning_points.sh RELIANCE TCS INFY
#   FROM=2019-03-12 TO=2026-05-29T15:30:00 scripts/build_turning_points.sh SBIN
#   INTERVAL=15minute ZONE_MAPS=day OUT=.../turning_points_15m_day scripts/build_turning_points.sh ACC
#
# ZONE_MAPS (coarsest first, space-separated) picks the zone maps. Unset, the
# unified file gets turningpoint's default maps (every map coarser than the
# interval: week + day for 60minute) and the day and week position files are
# written, exactly as before ZONE_MAPS existed.
set -euo pipefail

TP_ROOT=${TP_ROOT:-/Users/rohitchaudhary/SuperTrader/turningpoint}
OUT=${OUT:-/Users/rohitchaudhary/SuperTrader/databases/turning_points}
FROM=${FROM:-2019-03-12}
TO=${TO:-2026-05-29T15:30:00}
INTERVAL=${INTERVAL:-60minute}
ZONE_MAPS=${ZONE_MAPS:-}

[ $# -gt 0 ] || { echo "usage: $0 SYMBOL [SYMBOL ...]" >&2; exit 2; }
mkdir -p "$OUT"
cd "$TP_ROOT"
for sym in "$@"; do
  f="$OUT/unified_${sym}_${INTERVAL}_${FROM}_${TO%%T*}.parquet"
  echo "=== $sym -> $f  ($(date +%H:%M:%S))"
  if [ -n "$ZONE_MAPS" ]; then
    # shellcheck disable=SC2086  # word-split the map list on purpose
    ./venv/bin/python -m scripts.unified_sample "$sym" "$INTERVAL" "$FROM" "$TO" \
      --zone-intervals $ZONE_MAPS -o "$f"
  else
    ./venv/bin/python -m scripts.unified_sample "$sym" "$INTERVAL" "$FROM" "$TO" -o "$f"
  fi
  for m in ${ZONE_MAPS:-day week}; do
    ./venv/bin/python -m zone_proximity position "$f" --zone-interval "$m" > /dev/null
  done
  echo "=== $sym done ($(date +%H:%M:%S))"
done
