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

**`--config` builds what a backtest config will read.** The config's
`interval`, its strategy's `maps` and the folder of its `signals` path decide
the bar interval, the zone maps built (and so which history a stock must have)
and where the files go. That is how the 60m and 15m variants stay apart: each
has its own config and its own signal folder, and the same file drives the
build and the backtest.

    caffeinate -i ./venv/bin/python scripts/build_tune_batch.py \
        --config configs/tp_zone_long_15m_day.json --since 2018-01-01

Without `--config` it builds the benchmark's signal files: 60minute, day + week,
into `databases/turning_points/` (since 2026-12-09 the benchmark reads only the
day map; the week files are built as before so the files stay as measured). `--since` starts no stock before that date,
for a tune window shorter than the phase; the date goes into the file names.
"""

from __future__ import annotations

import argparse
import json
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

#: Zone maps coarsest first: turningpoint's own order, so a map list passed
#: explicitly lays the unified file's columns out as its default would.
ZONE_ORDER = ("week", "day", "60minute")
DEFAULT_MAPS = ("week", "day")

#: A day-bar gap this long means the stock stopped trading mid-window, and a map
#: whose lookback lands in the hole cannot be built. Measured on the sample:
#: UNITECH's 83-day gap (2018-11-30 to 2019-02-21) builds fine and is kept;
#: GVKPIL-BE's 375-day suspension (2021-08-02 to 2022-08-12) does not.
MAX_INTERIOR_GAP_DAYS = 180
STORE = Path("/Users/rohitchaudhary/SuperTrader/databases/turning_points")
BUILDER = REPO_ROOT / "scripts" / "build_turning_points.sh"


def _ready_from(src: ApiSource, symbol: str,
                maps: tuple[str, ...] = DEFAULT_MAPS) -> tuple[pd.Timestamp, str]:
    """The first date every zone map in `maps` has enough history, and which
    map bound it.

    Read through `ApiSource`, because liveohlc is where zonedet gets its bars —
    and `week` is not an on-disk interval, so the parquet store cannot answer.
    """
    worst, who = FIRST_BAR, "the store's first intraday bar"
    for interval, need in ((m, ZONE_MIN_BARS[m]) for m in maps):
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


def plan(maps: tuple[str, ...] = DEFAULT_MAPS, since: str | None = None,
         ) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """(buildable, skipped): each stock's FROM, and why a stock is left out.

    A stock starts at whichever is later: its `eligible_from`, the store's first
    intraday bar, or the date its zone maps can first be built. That last one is
    a hard data requirement, not a choice about the sample — zonedet refuses a
    map it has too little history for — so it is computed, recorded, and the
    stocks it pushes past the tune end are reported rather than dropped quietly.
    `since`, when given, is a fourth floor: a later start for the whole batch.
    """
    lo, hi = phase_window("tune")
    lo_ts, hi_ts = pd.Timestamp(lo), pd.Timestamp(hi)
    since_ts = pd.Timestamp(since) if since else lo_ts
    if not lo_ts <= since_ts < hi_ts:
        raise SystemExit(f"--since {since} is outside the tune phase {lo}..{hi}")
    # Members since `since`, so a later start also drops stocks that had left.
    usable, excluded = cohorts.backtestable(as_of=hi, since=since_ts)
    left_out = [(m.symbol, why) for m, why in excluded]
    api, src = ApiSource(), LocalParquetSource()

    buildable: list[tuple[str, str]] = []
    for m in usable:
        sym = str(m.tradingsymbol)
        ready, who = _ready_from(api, sym, maps)
        start = max(m.eligible_from, FIRST_BAR, ready, since_ts)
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


def out_path(symbol: str, interval: str, frm: str, to: str, store: Path = STORE) -> Path:
    return store / f"unified_{symbol}_{interval}_{frm}_{to.split('T')[0]}.parquet"


def from_config(path: str) -> tuple[str, tuple[str, ...], Path]:
    """(interval, zone maps coarsest first, signal folder) of a RunConfig JSON."""
    cfg = json.loads(Path(path).read_text())
    sp = cfg.get("strategy_params", {})
    maps = sp.get("maps")
    if not maps or set(maps) - set(ZONE_ORDER):
        raise SystemExit(f"{path}: strategy_params.maps must be a subset of {ZONE_ORDER}, "
                         f"got {maps!r}")
    if not sp.get("signals"):
        raise SystemExit(f"{path}: no strategy_params.signals to take the folder from")
    folder = Path(sp["signals"])
    folder = folder if folder.suffix == "" else folder.parent
    return (cfg.get("interval", "60minute"),
            tuple(m for m in ZONE_ORDER if m in maps), folder)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", help="a RunConfig JSON whose interval, zone maps and "
                    "signal folder decide what is built (default: the benchmark's "
                    "60minute, day + week, databases/turning_points)")
    ap.add_argument("--interval", default="60minute",
                    help="ignored with --config, which sets it")
    ap.add_argument("--since", help="start no stock before this date (a tune window "
                    "shorter than the phase)")
    ap.add_argument("--to", default="2022-12-31T15:30:00")
    ap.add_argument("--only", nargs="*", help="limit to these tradingsymbols")
    ap.add_argument("--force", action="store_true",
                    help="rebuild stocks whose unified file already exists")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.config:
        args.interval, maps, store = from_config(args.config)
    else:
        maps, store = DEFAULT_MAPS, STORE
    buildable, left_out = plan(maps, args.since)
    if args.only:
        want = set(args.only)
        buildable = [(s, f) for s, f in buildable if s in want]

    todo, done = [], []
    for sym, frm in buildable:
        if not args.force and out_path(sym, args.interval, frm, args.to, store).exists():
            done.append(sym)
        else:
            todo.append((sym, frm))

    print(f"tune window ends {args.to}, interval {args.interval}, zone maps "
          f"{' + '.join(maps)}, into {store}"
          + (f", no stock before {args.since}" if args.since else ""))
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
               "INTERVAL": args.interval, "OUT": str(store), "PYTHONUNBUFFERED": "1"}
        if args.config:
            env["ZONE_MAPS"] = " ".join(maps)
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
