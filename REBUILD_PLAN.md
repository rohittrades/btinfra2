# Rebuild plan — turning points for the tune phase

**Status: step 1 done, step 2 done, nothing built yet.** Decisions below are
settled (2026-12-03). The cache key is fixed and both services are up; the
pilot has not been run.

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
| stale zonedet cache | **key fixed** (step 1): entries carry a bar fingerprint, so a future re-adjustment invalidates automatically. The move-aside is now optional housekeeping |
| build range | **tune only**: 2015-02-02 → 2022-12-31. The holdout stays off disk so it cannot be read by accident |
| late entrants | **each stock starts at its own `eligible_from`** — build only what the sample permits trading |
| sequencing | **pilot RELIANCE first**, verify, measure, then batch |

## Step 1 — Fix the cache key — **DONE** (2026-12-03, turningpoint)

`zones/cache.py` keyed responses on a hash of zonedetv1's *source* only, so the
6 GB cache (`turningpoint/cache/zonedet/f315b8999b19`, 53 symbols) was
stale-but-plausible after the re-adjustment: 11 of the 43 tune stocks had
entries in it that would have been served as if valid.

**Consequence, as anticipated: the move-aside is unnecessary for correctness.**
Old entries are named `<cutoff>.json` and new ones `<cutoff>-<bar_fp>.json`, so
nothing the code now looks up can match an old entry. Archiving the 6 GB is
pure housekeeping and can happen whenever.

### What landed

1. **`zones/cache.py`** — `ohlcv_fingerprints(symbol, interval, cutoffs, …) ->
   {cutoff: fp}`. It fetches that interval's whole history **once**, hashes it
   in a single pass as a **running prefix hash** (`_prefix_hashes`), and maps
   each cutoff to the hash covering the bars at or before it. 12 hex chars over
   open/high/low/close; volume is left out, since zonedet reads prices.
2. **It is a prefix hash per cutoff, not one hash per run** — the plan's sketch
   would have voided the whole cache every time a study's `to_date` moved
   forward. Measured: `week` 783 bars 0.08 s, `day` 3,715 bars 0.07 s,
   `60minute` 13,670 bars 0.21 s, so ~0.15 s a stock against ~1 h of build.
3. **Per interval, not day-only** — each map is keyed on its own interval's
   bars. RELIANCE at 2022-12-30: week `89c38f720824`, day `a183e0e6b9fa`,
   60minute `64df87d0ac2a`. The plan proposed hashing the day series alone;
   keying each map on the bars it is actually built from is strictly tighter.
4. **`_entry_path`** puts it in the **filename**, `<cutoff>-<bar_fp>.json`, not
   a directory segment: the fingerprint varies per cutoff, so a segment above
   the interval could not carry it.
5. **`cached_zones` raises without a `data_fp`** whenever `cache_dir` is given.
   Caching unkeyed on the bars is the failure this cache already had once, so it
   is refused rather than left to a caller to remember. `cache_dir=None` still
   bypasses the cache.
6. **`zones/pipeline.py`** — `zone_context` and `zone_lives` each compute one
   fingerprint set per zone interval, thread it into `cached_zones`, and record
   `ohlcv_fingerprint` in `attrs`. **`scripts/unified_sample.py`** writes it into
   the unified file beside `zonedet_fingerprint`.

### Verified

Unit tests (4 new, `tests/test_zones.py`, 33 pass): the prefix is stable when
later bars are appended and moves when an earlier bar is rewritten; N cutoffs
cost one request; a cutoff before the first bar gets `"nobars"`; rewritten bars
miss the cache while the old entries stay reachable; `cached_zones` refuses to
cache without a fingerprint.

End-to-end against the live services, RELIANCE: cold `cached_zones` 0.42 s →
warm 0.001 s on the same fingerprint; a changed fingerprint refetches and both
entries coexist; `zone_context` cold 1.50 s → warm 0.04 s, with
`ohlcv_fingerprint` `{'week': '89c38f720824', 'day': '8c2e8a2043d4'}` in attrs
and identical across runs.

### Still open

- **Not done:** extending `scripts/show_turning_points.py` and `viz/timeline.py`
  to warn when a file's `ohlcv_fingerprint` differs from the current bars. The
  item 5 "optional, and worth it" from the original plan; worth doing before
  anyone reads an old file by hand.
- **The server, as opposed to the source.** The source hash reads zonedetv1's
  files on disk, so after editing it the server must be restarted before reading
  through the cache. Unchanged by this fix, and now written in the docstring.
- **Cross-interval corrections.** A map is keyed on its own interval's bars, so
  a correction that touched only the hourly series leaves a daily map's key
  unmoved. `tp_zone_long`'s `decision_close` assertion still catches that at
  backtest time.

## Step 2 — Start the services — **DONE**

Both are up (checked 2026-12-03: liveohlc :8765 answers, zonedet :7329 answers
`/zones`). liveohlc must be **restarted** rather than merely running, so it is
not holding pre-adjustment bars in its own cache.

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
3. **`ohlcv_fingerprint` is recorded** in the unified file's attrs — one entry
   per zone interval, `{'week': …, 'day': …}` — and the two position files
   (daily, weekly) match their unified file.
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
(~2.55 zonedet calls each) at 1.5–2 s a call (0.4–1.5 s measured cold on
2026-12-03, so this may prove pessimistic). 287.9 stock-years × ~109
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
