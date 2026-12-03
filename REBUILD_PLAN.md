# Rebuild plan — turning points for the tune phase

**Status: planned, nothing started.** Decisions below are settled (2026-12-03);
the work is sequenced but not begun.

## Why this is necessary

The kitedataloader OHLCV store was **re-adjusted for corporate actions** on
2026-12-03 — 1,077 of 2,092 60-minute partition files were rewritten, spanning
every year from 2015 to 2026. This is not a backfill of recent bars: historical
prices changed.

Proof, comparing each old unified file's `decision_close` (what the store said on
2026-11-29) against the store now:

| symbol | decision bars changed | worst difference | example |
|---|---|---|---|
| RELIANCE | 464 / 787 (59%) | ₹52.69 | 631.70 → 607.13 |
| ITC | 675 / 815 (83%) | ₹39.60 | 244.80 → 267.47 |
| TCS | 0 / 804 | — | unchanged |
| INFY | 0 / 813 | — | unchanged |

So every turning point, ATR, zone map and zone-position class derived from those
bars is void for affected symbols. All 43 tune-eligible sample50 stocks had their
60-minute history rewritten, so **nothing on disk is reusable**.

There is already a tripwire: `strategies/tp_zone_long/signals.py` asserts that a
signal file's `decision_close` equals the panel's close at that bar, so a stale
file fails loudly at backtest time rather than silently. That is what makes this
rebuild safe to stage rather than rush.

## Decisions

| | decision |
|---|---|
| stale zonedet cache | **move aside AND fix the key** — add an OHLCV fingerprint so a future re-adjustment invalidates automatically |
| build range | **tune only**: 2015-02-02 → 2022-12-31. The holdout stays off disk so it cannot be read by accident |
| late entrants | **each stock starts at its own `eligible_from`** — build only what the sample permits trading |
| sequencing | **pilot RELIANCE first**, verify, measure, then batch |

## Step 1 — Fix the cache key (do this first)

`zones/cache.py` keys responses on a hash of zonedetv1's *source* only. Its own
docstring names the hole:

> **The bars.** […] a cutoff that once returned a partial history returns the
> same thing again only if the store was not backfilled in between.

The 6 GB cache (`turningpoint/cache/zonedet/f315b8999b19`, 53 symbols) is
therefore stale-but-plausible: 11 of the 43 tune stocks have entries in it.

**Important consequence: doing the key fix first makes the move-aside
unnecessary for correctness.** New paths won't match old entries, so stale
responses become unreachable rather than merely discouraged. Archiving the old
directory is then pure housekeeping, and can happen whenever.

### The change, in turningpoint

1. **`zones/cache.py`** — add
   `ohlcv_fingerprint(client, symbol, cutoff, …) -> str`: fetch the symbol's
   **day** closes from liveohlc up to `cutoff`, hash `(n_rows, first_ts,
   last_ts, closes)`, return 12 hex chars. Compute **once per run** at the run's
   `to_date` and thread it down — not per request, or it costs an API call per
   turning point.
2. **`zones/cache.py`** — `_entry_path` gains a segment under the symbol:
   `cache_dir / name / <ohlcv_fp> / interval / lb<N> / <cutoff>.json`.
   Per-symbol, because the fingerprint is per-symbol; a single top-level
   directory name cannot carry it.
3. **`zones/pipeline.py`** — both call sites (`cache_dir = cache_root /
   zonedet_fingerprint() if cache else None`, ~lines 68 and 132) accept and pass
   `data_fp`, and record it in `attrs` as `ohlcv_fingerprint`.
4. **`scripts/unified_sample.py`** — write `ohlcv_fingerprint` into the unified
   file's attrs beside the existing `zonedet_fingerprint` (~line 255).
5. **Optional, and worth it:** `scripts/show_turning_points.py` and
   `viz/timeline.py` already warn when a file's `zonedet_fingerprint` differs
   from the current source. Extend that check to `ohlcv_fingerprint` and the
   warning becomes "this file was built on different bars".

**Why the day series and not the 60-minute one:** zone maps are built on day and
week, and week derives from day, so the day series is what zonedet actually
reads. Hashing what *liveohlc serves* (rather than the parquet files) also
catches a stale liveohlc process, which a filesystem hash would miss.

**Known gap:** a correction that touched only the 60-minute bars and left day
bars identical would not move this fingerprint. `tp_zone_long`'s
`decision_close` assertion still catches that case at backtest time.

## Step 2 — Start the services

Both are down. Start them, and **restart liveohlc specifically** so it is not
holding pre-adjustment bars in its own cache.

```bash
cd /Users/rohitchaudhary/SuperTrader/liveohlc && ./venv/bin/uvicorn api:app --host 127.0.0.1 --port 8765
```

```bash
cd /Users/rohitchaudhary/Desktop/zonedetv1 && venv/bin/uvicorn api:app --host 0.0.0.0 --port 7329
```

Do not run zonedetv1 with `--reload` for this: an accidental source edit
mid-build would change the fingerprint partway through and split the cache.

## Step 3 — Pilot RELIANCE

```bash
FROM=2015-02-02 TO=2022-12-31T15:30:00 scripts/build_turning_points.sh RELIANCE
```

Verification gate before any batch — all four must hold:

1. **`decision_close` matches the store** at every decision bar (the check that
   exposed the problem; expect 0 mismatches, not 59%).
2. **Turning-point count is plausible**: RELIANCE produced 787 over 7.2 years
   (~109/year) on the old bars, so expect roughly 850 ± 150 over 7.9 years.
   A wildly different count means the re-adjustment changed detection, which is
   expected in detail but not in order of magnitude.
3. **`ohlcv_fingerprint` is recorded** in the unified file's attrs, and the two
   position files (daily, weekly) match their unified file.
4. **Wall-clock time per stock**, measured — the batch estimate below is an
   extrapolation and should be replaced by this number.

## Step 4 — The batch

43 tune-eligible stocks, **287.9 stock-years**. `FROM` is
`max(eligible_from, first 60-minute bar)`; `TO` is `2022-12-31T15:30:00`
throughout.

- 32 stocks get the full window, `FROM=2015-02-02` (7.91 years each)
- 11 start later: BIOCON and ICICILIFE 2017-03-31 · HAL, ICICIGI and PAGEIND
  2018-03-31 · WHIRLPOOL 2019-12-31 · SBICARD and SRF 2020-12-31 · ASTRAL and
  LODHA 2021-12-31
- **IRFC is excluded**: `eligible_from` is 2022-12-31, the last day of the tune
  phase, so it has a zero-length window. 42 stocks to build.

**Cost estimate:** RELIANCE holds 2,010 cache entries for 787 turning points
(~2.55 zonedet calls each) at 1.5–2 s a call. 287.9 stock-years × ~109
turning points ≈ 31,400 turning points ≈ 80,000 calls ≈ **33–44 hours**, about
an hour a stock. Replace with the pilot's measured number before committing.

**Disk:** ~56 KB a cache entry × ~80,000 ≈ **5 GB of new cache**, on top of the
6 GB archived. 130 GB free, so not a constraint.

Run it in the background, one stock at a time (the script already loops), and
check progress rather than polling.

## Step 5 — Integration change this forces

`scripts/run_batch.py` derives each stock's signal file by swapping the symbol
into the base config's path (`unified_RELIANCE_…` → `unified_TCS_…`), which
assumes **one shared date range**. Per-stock `FROM` breaks that, and
`--signals-template` with `{symbol}` cannot express it either.

**Fix:** resolve by glob — `unified_<SYM>_<interval>_*.parquet` — and raise if
it matches zero or more than one file. Silent selection among several ranges is
exactly the kind of thing that produces a result nobody can reproduce.

## What stays untouched

- **The holdout (2023-01-01 onwards) is not built.** When it is, the OHLCV may
  well have been re-adjusted again, so those files should be built fresh at that
  point anyway — one more reason this split costs little.
- **RELCAPITAL and VIDEOIND** have no Kite price data at all and cannot be built.
  They are the two dead names the sample keeps to defeat survivorship bias, so
  every result from this rebuild must carry that note, per the standing rule.
