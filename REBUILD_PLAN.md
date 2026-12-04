# Rebuild plan — turning points for the tune phase

**Status: all five steps done. The tune phase is rebuilt, verified, and a
backtest runs over it.** The cache key is fixed, both services are up, and the tune
phase is rebuilt: **30,079 turning points over 267.6 stock-years, 0 decision
closes off by more than a rounding error**. Four names cannot be built in tune
at all and are recorded below. Decisions are settled 2026-12-03/04.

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

## Step 3 — Pilot RELIANCE — **DONE** (2026-12-03, 22:41:54 → 22:51:55)

```bash
FROM=2015-02-02 TO=2022-12-31T15:30:00 scripts/build_turning_points.sh RELIANCE
```

**844 turning points × 194 columns in 10m01s.** All four gates hold.

| gate | result |
|---|---|
| 1. `decision_close` matches the store | **0 mismatches / 844**, max abs difference 0.000000, against *both* the local parquet store and liveohlc. 13,663 bars on the panel, 0 decision bars off it. The old file was 464/787 wrong |
| 2. count is plausible | **844 over 7.90 years = 107/year**, against 787 over 7.2 years = 109/year on the old bars. Expected 850 ± 150, so dead centre. 393 long / 451 short; 641 standard / 203 extended |
| 3. fingerprints recorded, position files match | attrs carry `ohlcv_fingerprint {'week': '89c38f720824', 'day': 'a183e0e6b9fa'}` beside `zonedet_fingerprint f315b8999b19`. The day value was independently reproduced against live liveohlc. Both position files: 844 rows, `extreme_ts` aligned row for row |
| 4. wall clock | **10m01s**, i.e. **76s per stock-year** — the number step 4 now uses |

**Qualifying `tp_zone_long` signals:** 111 of the 393 longs are `in_band` or
`through_band` on the daily (98) or weekly (24) rank-1 DZ. Spread by year:
18 · 25 · 14 · 14 · 11 · 7 · 7 · 15 from 2015 to 2022. For comparison the old
2019-2026 file gave 91. Still a small sample, as the strategy README says.

**Cache behaviour, as designed:** the build wrote 1,568 new-key entries (784
week + 784 day) at 64.2 KB each, 98.3 MB. That is **1.86 zonedet calls per
turning point**, not the 2.55 estimated — cutoffs are shared between turning
points — at 0.38 s a call. RELIANCE's 2,010 old-key entries (119 MB) were
untouched and unread, confirming they are off-path.

## Step 4 — The batch — **DONE** (2026-12-03 23:18 → 2026-12-04, 4h 37m)

```bash
caffeinate -i -m -s ./venv/bin/python scripts/build_tune_batch.py
```

`build_turning_points.sh` takes one `FROM` for every stock it is handed, and the
late entrants each need their own, so step 4 got a driver:
**`scripts/build_tune_batch.py`**. It is resumable (a stock whose unified file
exists is skipped, so an interrupted batch is re-run with the same command), a
failure costs one slot rather than the whole batch, and it computes each stock's
start and each exclusion's reason from the data rather than a hand-kept list.

### What was built

**39 stocks · 30,079 turning points · 267.6 stock-years.** All four gates hold
across every file:

| gate | result over all 39 |
|---|---|
| 1. `decision_close` vs the store | **0 off-panel, 0 mismatches, worst abs difference 0.000000** |
| 2. count | **88 to 137 a year, median 113**; RELIANCE's 107 sits mid-band |
| 3. fingerprints + position files | **39/39** and **39/39** |
| 4. wall clock | 1.1m to 11.6m a stock; **4h 37m in all**, ~62 s a stock-year |

The first pass built 35 of 41 in 4h 29m; the three repaired stocks took 8m more.
At 62 s a stock-year the 6-hour estimate from the pilot was itself 25% pessimistic.

### The week map binds, not the day map

Six stocks failed the first pass, all with the same zonedet refusal: too little
history before the cutoff. The cause is a **data requirement nobody had written
down** — zonedet needs `LOOKBACK_BARS` plus an ATR seed before a cutoff, and for
the **week** map that is 170 weekly bars, **3.2 years**. A stock listed inside
the window therefore waits years, not months. Measured against the live service
on 2026-12-04 by binary search, and now encoded as `ZONE_MIN_BARS` in the driver
with instructions to re-measure if zonedetv1's parameters change.

Each stock's `FROM` is now `max(eligible_from, first intraday bar, the date every
zone map can first be built)`. For three stocks that is later than
`eligible_from`, and the lost months are a hard constraint, not a choice:

| symbol | eligible_from | built from | bound by | tune years |
|---|---|---|---|---|
| ICICILIFE | 2017-03-31 | 2019-12-23 | week map | 3.01 (385 points) |
| ICICIGI | 2018-03-31 | 2020-12-21 | week map | 2.00 (248 points) |
| HAL | 2018-03-31 | 2021-06-21 | week map | 1.52 (208 points) |

`sample50_seed2010.csv` is **unchanged** — the locked universe keeps its own
`eligible_from`, and this later start is a property of the strategy's data needs,
recorded here and in the driver rather than written back into the sample.

### The four that cannot be built in tune

Per the standing rule, these travel with every result from this batch:

| symbol | why |
|---|---|
| SBICARD | no zone map before 2023-06-12 — listed 2020-03-16, so 170 weekly bars land **inside the holdout** |
| LODHA | no zone map before 2024-07-15, same reason (listed 2021-04-19) |
| IRFC | no zone map before 2024-04-22; its `eligible_from` was already the tune end |
| GVKPIL | **stopped trading 2021-08-02 and resumed 2022-08-12**, a 375-day hole inside the window. Its pre-halt 6.5 years are buildable but it is dropped from tune, decided 2026-12-04 |

So the tune phase runs on **39 of 50**: 11 left out — 2 dead names, 5 not listed
in the window, 3 whose first zone map falls in the holdout, and 1 suspended
mid-window. Every one of those eleven is a name survivorship bias would have
deleted silently, which is the point of the sample.

**A kept caveat:** UNITECH has an **83-day gap** (2018-11-30 to 2019-02-21) and
builds fine. Its 88 points a year is the lowest in the sample and that gap is
why. The driver's `MAX_INTERIOR_GAP_DAYS = 180` keeps UNITECH and drops GVKPIL;
the threshold sits between the only two gaps the sample contains.

**Disk:** the batch wrote about 3.5 GB of new-key cache entries, on top of the
6 GB of old-key entries still on disk. 130 GB free, so not a constraint.

## Step 5 — Integration change this forces — **DONE** (2026-12-04)

`scripts/run_batch.py` derived each stock's signal file by swapping the symbol
into the base config's path (`unified_RELIANCE_…` → `unified_TCS_…`), which
assumes **one shared date range**. Nine distinct `FROM` dates are now on disk —
2015-02-02 (31 stocks), then 2017-03-31, 2018-03-31, 2019-12-23, 2019-12-31,
2020-12-21, 2020-12-31, 2021-06-21 and 2021-12-31 — so that path could not
address eight of the 39 stocks.

### Two changes, not one

**1. The signal file is found by glob**, `unified_<symbol>_<interval>_*.parquet`
in the config's signal directory. Zero matches is an error naming where it
looked; **several matches is a refusal that lists them**, because silently
choosing among ranges is how a result nobody can reproduce gets made.
`--signals-template` still overrides for picking a range deliberately.

**2. Each stock's run window is clipped to what its file covers.** This was the
part the plan missed. `signals.load_signals` refuses a file that does not cover
the run's `[start, end]`, so a glob alone would still have failed on all eight
late starters: a batch asked for 2015-2022 would hand HAL's 2021-06-21 file a
2015 start and raise. `run_batch.py` now reads each file's own
`from_date`/`to_date` attrs — the same ones that check reads — and clips. Both
resolution and clipping happen for every stock **before any backtest starts**, so
a missing or ambiguous file stops the batch immediately rather than an hour in.

The per-stock table gained `from`, `to` and `years` columns, and the report says
in a line that stocks covering different windows saw different markets, so their
equity columns are not comparable across rows. The pooled section, which weighs
each trade equally in R, is unaffected.

### The stale files are archived

Leaving them in place made every overlapping symbol ambiguous under the new glob,
so the move-aside stopped being optional housekeeping. **294 files (83 MB) for 49
symbols** — the pre-sample50 Nifty-50 work in ranges `2019-03-12_2026-05-29` and
`2021-02-01_2026-05-29` — moved to
`databases/turning_points/_archive_pre_readjustment_2026-12-03/`, with a README
there saying why they must not be read. 234 live files remain, exactly 39 stocks
× (unified + two position files) × (parquet + csv).

That archive broke `configs/tp_zone_long_reliance_60m.json`, which pointed
straight at one of the moved files, so the config now names the rebuilt RELIANCE
file and the tune window (2015-02-02 → 2022-12-31T15:30:00). The strategy README
was carrying the old 2019-2026 period too, and now documents the glob and the
per-stock window.

### Verified

All 39 symbols resolve to exactly one file and a correctly clipped window, and
the two refusal paths were exercised on purpose: RELIANCE matched two files
before the archive and was refused by name; an unknown symbol reported where it
looked.

A real three-stock batch across two different windows then ran end to end —
RELIANCE 2015-02-02 (107 lots, +0.329R net), HAL 2021-06-21 (18 lots, −0.047R),
UNITECH 2015-02-02 (67 lots, −0.145R) — and the single-stock `run_backtest.py`
path agrees with the batch's RELIANCE row exactly (38.90% return, 107
round-trips). **No conclusion should be drawn from three stocks**; this was an
integration check, not a result.

## What stays untouched

- **The holdout (2023-01-01 onwards) is not built.** When it is, the OHLCV may
  well have been re-adjusted again, so those files should be built fresh at that
  point anyway — one more reason this split costs little.
- **RELCAPITAL and VIDEOIND** have no Kite price data at all and cannot be built.
  They are the two dead names the sample keeps to defeat survivorship bias, so
  every result from this rebuild must carry that note, per the standing rule —
  alongside the other nine in step 4's exclusion tables.
- **The old 2019-2026 signal files** are archived, not deleted, under
  `databases/turning_points/_archive_pre_readjustment_2026-12-03/`. They were
  built on pre-adjustment bars and must not be read; `signals.py`'s
  `decision_close` assertion refuses them anyway.
- **The 6 GB of old-key zonedet cache entries** are still on disk and still
  unreachable. Deleting them would reclaim the space; nothing depends on it.
