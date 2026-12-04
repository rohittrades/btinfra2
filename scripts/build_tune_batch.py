#!/usr/bin/env python
"""Build turningpoint's signal files for every Nifty 50 cohort stock the tune
phase can trade, each from its own `eligible_from`.

`scripts/build_turning_points.sh` takes one `FROM` for every stock it is given.
The cohorts' late entrants each need their own, so this drives that script once
a stock. It is resumable: a stock whose unified file is already on disk is
skipped unless `--force`, so an interrupted batch can simply be re-run.

A stock that fails does not stop the batch — in a run this long, one bad symbol
should cost its own slot, not the other forty. Failures are listed at the end
and the exit code counts them.

    ./venv/bin/python scripts/build_tune_batch.py --dry-run
    caffeinate -i ./venv/bin/python scripts/build_tune_batch.py
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd

from btinfra.config import REPO_ROOT, phase_window
from btinfra.data import ApiSource, LocalParquetSource, cohorts

#: First intraday bar in the Kite store; no stock can start before it.
FIRST_BAR = pd.Timestamp("2015-02-02")

#: Bars of each zone interval that must exist BEFORE a cutoff for zonedet to
#: build that map. These are `zones.params.LOOKBACK_BARS` plus zonedet's own ATR
#: seed, measured against the live service on 2026-12-04 by binary search over
#: weekly cutoffs: week 156+14, day 250+28. The WEEK map binds — it wants 3.2
#: years of history, so a stock listed inside the window waits years, not months.
#: Re-measure if zonedetv1's parameters change; a wrong value here shows up as a
#: loud build failure, not a silent one.
ZONE_MIN_BARS = {"week": 170, "day": 278}

#: A day-bar gap this long means the stock stopped trading mid-window, and a map
#: whose lookback lands in the hole cannot be built. Measured on the sample:
#: UNITECH's 83-day gap (2018-11-30 to 2019-02-21) builds fine and is kept;
#: GVKPIL-BE's 375-day suspension (2021-08-02 to 2022-08-12) does not.
MAX_INTERIOR_GAP_DAYS = 180
STORE = Path("/Users/rohitchaudhary/SuperTrader/databases/turning_points")
BUILDER = REPO_ROOT / "scripts" / "build_turning_points.sh"


def _ready_from(src: ApiSource, symbol: str) -> tuple[pd.Timestamp, str]:
    """The first date every zone map has enough history, and which map bound it.

    Read through `ApiSource`, because liveohlc is where zonedet gets its bars —
    and `week` is not an on-disk interval, so the parquet store cannot answer.
    """
    worst, who = FIRST_BAR, "the store's first intraday bar"
    for interval, need in ZONE_MIN_BARS.items():
        bars = src.get(symbol, interval, pd.Timestamp("2000-01-01"),
                       pd.Timestamp("2026-12-31"))
        idx = pd.DatetimeIndex(
            bars["datetime"] if "datetime" in bars.columns else bars.index)
        if len(idx) < need:
            return pd.Timestamp.max, f"only {len(idx)} {interval} bars ever, needs {need}"
        when = idx[need - 1].normalize()
        if when > worst:
            worst, who = when, f"the {interval} map's {need}-bar lookback"
    return worst, who


def _interior_gap(src: LocalParquetSource, symbol: str,
                  lo: pd.Timestamp, hi: pd.Timestamp) -> str | None:
    """A reason string if the stock stopped trading inside [lo, hi], else None."""
    bars = src.get(symbol, "day", lo, hi)
    idx = pd.DatetimeIndex(
        bars["datetime"] if "datetime" in bars.columns else bars.index)
    if len(idx) < 2:
        return f"only {len(idx)} day bars in the window"
    gaps = idx.to_series().diff().dt.days
    big = gaps[gaps > MAX_INTERIOR_GAP_DAYS]
    if len(big):
        at = big.index[0]
        prev = idx[idx.get_loc(at) - 1]
        return (f"stopped trading {prev.date()} and resumed {at.date()}, a "
                f"{int(big.iloc[0])}-day hole inside the window")
    return None


def plan(interval: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """(buildable, skipped): each stock's FROM, and why a stock is left out.

    A stock starts at whichever is later: its `eligible_from`, the store's first
    intraday bar, or the date its zone maps can first be built. That last one is
    a hard data requirement, not a choice about the sample — zonedet refuses a
    map it has too little history for — so it is computed, recorded, and the
    stocks it pushes past the tune end are reported rather than dropped quietly.
    """
    lo, hi = phase_window("tune")
    lo_ts, hi_ts = pd.Timestamp(lo), pd.Timestamp(hi)
    usable, excluded = cohorts.backtestable(as_of=hi, since=lo)
    left_out = [(m.symbol, why) for m, why in excluded]
    api, src = ApiSource(), LocalParquetSource()

    buildable: list[tuple[str, str]] = []
    for m in usable:
        sym = str(m.tradingsymbol)
        ready, who = _ready_from(api, sym)
        start = max(m.eligible_from, FIRST_BAR, ready)
        if start >= hi_ts:
            when = "never" if ready is pd.Timestamp.max else str(ready.date())
            left_out.append((m.symbol, f"no zone map before {when}, at or after "
                                       f"the tune end {hi_ts.date()} ({who})"))
            continue
        gap = _interior_gap(src, sym, start, hi_ts)
        if gap:
            left_out.append((m.symbol, gap))
            continue
        buildable.append((sym, start.strftime("%Y-%m-%d")))
    # Longest window first: the expensive stocks finish while attention is on it.
    buildable.sort(key=lambda sf: sf[1])
    return buildable, left_out


def out_path(symbol: str, interval: str, frm: str, to: str) -> Path:
    return STORE / f"unified_{symbol}_{interval}_{frm}_{to.split('T')[0]}.parquet"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--interval", default="60minute")
    ap.add_argument("--to", default="2022-12-31T15:30:00")
    ap.add_argument("--only", nargs="*", help="limit to these tradingsymbols")
    ap.add_argument("--force", action="store_true",
                    help="rebuild stocks whose unified file already exists")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    buildable, left_out = plan(args.interval)
    if args.only:
        want = set(args.only)
        buildable = [(s, f) for s, f in buildable if s in want]

    todo, done = [], []
    for sym, frm in buildable:
        if not args.force and out_path(sym, args.interval, frm, args.to).exists():
            done.append(sym)
        else:
            todo.append((sym, frm))

    print(f"tune window ends {args.to}, interval {args.interval}")
    print(f"{len(buildable)} buildable · {len(done)} already on disk · "
          f"{len(todo)} to build · {len(left_out)} left out of the sample")
    if left_out:
        print("\nleft out (report these with any result from this batch):")
        for sym, why in sorted(left_out):
            print(f"  {sym:14s} {why}")
    if done:
        print(f"\nalready built: {' '.join(sorted(done))}")
    print(f"\nto build, in order:")
    for i, (sym, frm) in enumerate(todo, 1):
        yrs = (pd.Timestamp(args.to.split('T')[0]) - pd.Timestamp(frm)).days / 365.25
        print(f"  {i:3d}. {sym:12s} {frm} → {args.to[:10]}  ({yrs:.2f}y)")
    if args.dry_run or not todo:
        return 0

    failures: list[tuple[str, int]] = []
    t_batch = time.perf_counter()
    for i, (sym, frm) in enumerate(todo, 1):
        env = {**os.environ, "FROM": frm, "TO": args.to,
               "INTERVAL": args.interval, "PYTHONUNBUFFERED": "1"}
        print(f"\n### [{i}/{len(todo)}] {sym}  {frm} → {args.to[:10]}  "
              f"({time.strftime('%H:%M:%S')})", flush=True)
        t0 = time.perf_counter()
        rc = subprocess.run([str(BUILDER), sym], env=env).returncode
        dt = time.perf_counter() - t0
        if rc:
            failures.append((sym, rc))
            print(f"### {sym} FAILED rc={rc} after {dt/60:.1f}m — going on", flush=True)
        else:
            print(f"### {sym} ok in {dt/60:.1f}m", flush=True)
        elapsed = (time.perf_counter() - t_batch) / 60
        print(f"### batch {i}/{len(todo)} done, {elapsed:.0f}m elapsed, "
              f"~{elapsed/i*(len(todo)-i):.0f}m left", flush=True)

    print(f"\n=== {len(todo) - len(failures)}/{len(todo)} built in "
          f"{(time.perf_counter() - t_batch)/60:.0f}m ===")
    if failures:
        print("failed: " + ", ".join(f"{s} (rc={r})" for s, r in failures))
    return len(failures)


if __name__ == "__main__":
    sys.exit(main())
