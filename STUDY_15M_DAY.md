# Study — `tp_zone_long` on 15-minute turning points, daily zones only

**Status (2026-12-09): built for the full tune window (2015–2022) and checked
(§6.1); the runs (§6 step 2) are next.** Code is on three branches, uncommitted (§5). Nothing the
benchmark depends on has changed: the store's existing files, the 60m signal
files and the zone cache's existing entries are byte-identical (§5.2).

The question: does the benchmark ([BENCHMARK.md](BENCHMARK.md)) change if the
turning points come from **15-minute** bars instead of 60-minute bars, and are
placed on the **daily** demand-zone map only (no weekly map)?

## 1. What changes and what stays

Only the turning-point interval and the zone maps change. Everything else is the
benchmark, so a difference can be put down to those two. **Since 2026-12-09 the
benchmark is daily-only too** (BENCHMARK.md §13), so the zone maps now match and
the interval is the one difference left.

| | benchmark | this study |
|---|---|---|
| turning-point bars | 60minute (Kite download) | **15minute, derived from 5minute** |
| zone maps | day only (was day + week until 2026-12-09) | day only |
| detection params | window 4, drop_nhbrse 4, ATR 15, band 1.6–3.0, extend 1 | **the same** (D2) |
| time stop | 105 bars = 15 sessions | **375 bars = 15 sessions** (D3) |
| classes / tp_types | in_band + through_band / standard + extended | same |
| stop / target / risk / cap | 0.25 day-ATR / 2.5R / 1% / 100% gross | same |
| costs / slippage | delivery / 0 bps | same |
| zonedetv1, universe | `f315b8999b19`, `nifty50_cohorts.csv` | **same, untouched** |
| stock windows | 67 stocks, own `FROM` each | **the same 67 windows** (§3.4), or fewer with a later start |
| phase | tune 2015–2022 | **D1**: all of it or a later start; never 2023+ |

The switch between the two is the config file:

| | 60m benchmark | 15m study |
|---|---|---|
| config | `configs/tp_zone_long_reliance_60m.json` | `configs/tp_zone_long_15m_day.json` |
| signal folder | `databases/turning_points/` | `databases/turning_points_15m_day/` |

The 15m config is the benchmark's with four fields changed: `name`, `interval`,
`time_stop_bars` and the `signals` folder (`maps` was a fifth until the
benchmark went daily-only on 2026-12-09). One strategy serves both; the
build and the backtest read the same config.

## 2. How each piece was solved

| piece | what was done |
|---|---|
| 15-minute bars | **livedf** `scripts/derive.py` writes `ready/15minute/` from `ready/5minute` with livedf's own `utils.resample`, and records it in `ready/DERIVED.json`. |
| serving them | **liveohlc: no change.** It already listed 15minute as an interval read from disk; it serves the new files, with ATR and point-in-time partial bars, without a restart. |
| 15m turning points | **turningpoint**: a 15minute row in every per-interval table (60minute's detection and qualifying values, 375-bar horizon, 25 bars per session, 15-minute decision timing), and `unified_sample --zone-intervals day`. |
| build | **btinfra2** `build_tune_batch.py --config CONFIG [--since DATE]`: interval, zone maps and output folder come from the config. `build_turning_points.sh` takes `ZONE_MAPS`. Without either, both behave exactly as before. |
| backtest | **btinfra2**: `Panel` records its interval; `tp_zone_long` refuses a signal file of another interval, by name. |

## 3. Measured before building

### 3.1 The replay is faithful

turningpoint's own detection code, run offline on `livedf/ready` bars:

- 60minute, all 67 stocks: **51,347** turning points vs the benchmark build's
  51,301; their daily-map cutoffs are **47,015 of 47,100** already in the zone
  cache.
- ACC's 60m signal file rebuilt through the real CLI against the warm cache:
  **identical** to the benchmark's file, 18 s, no cache writes.

### 3.2 Where the build time goes

The 9-hour cold build was almost all zonedet. From the zone-cache timestamps,
ACC spent 5.8 min on 815 daily maps (**0.43 s each**) and 4.8 min on 816 weekly
maps, out of 10.9 min. zonedet runs as one process at ~0.8 of a core.

An intraday turning point reads the daily map as of the **previous calendar
day** (or the same day if its bar ends at 15:30), so every turning point on one
session shares one daily map, and the benchmark build already cached the ones
its 60m turning points needed.

### 3.3 15-minute counts, tune phase, all 67 stocks

| params | turning points | long | daily maps needed | already cached | **new maps** |
|---|---|---|---|---|---|
| 60m's: window 4, drop 4, ATR 15 (**chosen**) | 151,913 | 73,209 | 89,460 | 37,317 | **52,143** |
| 5m's: window 3, drop 3, ATR 8 | 166,960 | 81,531 | 92,890 | 38,635 | **54,255** |

About 3× the 60m turning points.

### 3.4 Stock windows do not move

The weekly map needs 3.2 years of history and could have delayed a late
entrant's start. It delayed none: all 67 starts were set by cohort eligibility.

### 3.5 Costs weigh more on a 15-minute swing

A 15m swing low sits closer to its decision close, so R is smaller and the same
charges are a bigger share of it. Median price/R across all long turning points:

| | price/R | charges per trade (0.222% of notional) |
|---|---|---|
| 60m (check: benchmark measured 0.083R median) | 38.3 | 0.085R |
| 15m | ~60 | **~0.133R** |

The benchmark's gross edge was +0.107R. A 15m version has to clear ~0.13R before
it shows a net profit.

The same ratio sizes each lot: 1% risk × price/R ≈ **60% of equity per lot**,
against ~38% at 60m. Under the 100% gross cap a second lot never fits, so the
capped run is in effect "one lot at a time per stock". The uncapped per-trade run
(§6) is the cleaner read of the entries.

## 4. Build time by tune window

Sequential, as the benchmark was built. **Confirmed by the pilot** (§5.2): ACC's
897 new maps took 418 s all in, 0.47 s a map. Every window ends 2022-12-31; the
holdout is not touched. A later start also drops the stocks that had left the
index by then (`--since 2018-01-01` builds 63 stocks, not 67), so the shorter
windows below are slight overestimates.

| window | `--since` | new daily maps | **build time** | long 15m TPs | signals, rough* |
|---|---|---|---|---|---|
| 2015–2022 | (none) | 52,143 | **~6.8 h** | 73,209 | ~11,700 |
| 2016–2022 | 2016-01-01 | 47,956 | ~6.2 h | 67,089 | ~10,700 |
| 2017–2022 | 2017-01-01 | 42,164 | ~5.5 h | 58,882 | ~9,400 |
| 2018–2022 | 2018-01-01 | 35,925 | ~4.7 h | 50,460 | ~8,100 |
| 2019–2022 | 2019-01-01 | 29,270 | ~3.8 h | 41,197 | ~6,600 |
| 2020–2022 | 2020-01-01 | 22,236 | ~2.9 h | 31,518 | ~5,000 |
| 2021–2022 | 2021-01-01 | 15,035 | ~2.0 h | 21,650 | ~3,500 |
| 2022 | 2022-01-01 | 7,448 | ~1.0 h | 11,117 | ~1,800 |

\* If the share of long turning points that qualify on the daily map is the same
as at 60m (~1 in 6). The ACC pilot came out at 15%.

Read the window choice with two facts from the benchmark: **the year dominates**
(2017 and 2021 strongly positive, 2018 strongly negative), and **the benchmark
needed ~6,700 trades for a z of 3** at its gap. A shorter window is compared
against the benchmark's trades **from the same years**, not its 8-year headline.

Everything after the build takes minutes.

**Two ways to shorten it, neither built:**
- **Stop each stock at its exit.** Like the 60m build, every stock is built to
  2022-12-31 even after it left the index; those turning points can never be
  entered. Over the full window that is 8,419 of the 52,143 new maps (16%,
  ~1 h), mostly the 2016-2018 leavers. Stopping each file at its last
  membership + 31 days would skip them.
- **Parallel zonedet** (4 workers, 4 stocks at a time) should cut zone time to
  roughly a third. Unmeasured; needs a zonedet restart with `--workers 4` and a
  `--jobs` option in the build driver.

## 5. What was changed, repo by repo

All uncommitted, each on its own branch.

| repo | branch (from) | changes |
|---|---|---|
| livedf | `derive-15minute` (`c7da9ea`) | new `scripts/derive.py`; `build.py` reminds to re-derive after `--force`; row-group size for 15/30minute; README + SCHEMA |
| turningpoint | `turning-points-15minute` (`047b393`) | 15minute rows in extrema, qualify, forward, zone_proximity params; `decision_end` and `_FINEST_FIRST`; `unified_sample --zone-intervals`; `tests/test_15minute.py`; two tests that used 15minute as their "unsupported" example now use 30minute |
| btinfra2 | `study-15m-day` (`7edc5d9`) | `build_tune_batch.py --config/--since`; `build_turning_points.sh` `ZONE_MAPS`; `Panel.interval`; signal-file interval guard; `configs/tp_zone_long_15m_day.json`; this file |
| liveohlc | (none) | no change |

### 5.1 The 15-minute store

`ready/15minute/`: 86 symbols, 1,008 partitions (the same symbol-years as
`5minute`), 6,090,895 bars, derived in 17 s. `DERIVED.json` records the
`BUILD.json` it was derived under; re-run `scripts/derive.py --force` after any
`build.py --force`.

### 5.2 Checks, all passed

| check | result |
|---|---|
| store untouched | sha256 of all 3,112 files in `ready/` before deriving (`results/livedf_ready_sha256_before_15m.txt`) and after: **identical**. Only `15minute/` and `DERIVED.json` were added. |
| derive's own checks | every partition reads back equal; each session's volume equals the 5m total; 15m aggregated to 60m equals 5m aggregated to 60m, exactly. 86/86 symbols |
| served = derived | liveohlc's 15m for the 67 stocks over the tune phase, 3,234,643 bars, equal to `resample(5m)`: **no differences** |
| turningpoint tests | 132 passed, including those against the live services |
| 60m build unchanged | ACC rebuilt through the edited shell script, both as before and the way `--config` drives it: unified + day + week position files, parquet and csv, **byte-identical** to the benchmark's |
| 60m plan unchanged | `build_tune_batch.py --dry-run` with and without the 60m config: identical plans |
| 60m backtest unchanged | benchmark config re-run on ACC, RELIANCE, ASIANPAINT, VEDL, ZEEL: 390 lots, **identical** to the benchmark's |
| btinfra2 smoke tests | engine, fills, tp_zone_long, features, data: all OK |
| interval guard | a 60m signal file on a 15m run is refused by name |
| **pilot** (ACC, 15m, day map) | build 418 s; 2,633 turning points (replay: 2,634); 898 new zone-cache entries (replay: 897); file attrs: interval 15minute, zone maps `['day']`, horizon 375; backtest ran, every `decision_close` matched the 15m panel; 66 lots, all on the day map, cost 0.150R/trade median |

The pilot's files are in the scratch folder, not in
`databases/turning_points_15m_day/`, so the real build starts clean. Its 898
zone maps are in the shared cache and will be reused.

The turningpoint test suite also added 48 zone-cache entries (TATASTEEL, May
2026, its own real-service tests) under the same zonedetv1 fingerprint. They are
valid maps; no backtest reads them.

## 6. Run sequence

1. **Build** the chosen window (~D1 hours), on mains power with the lid open:

   ```bash
   cd /Users/rohitchaudhary/SuperTrader/btinfra2 && caffeinate -ims ./venv/bin/python scripts/build_tune_batch.py --config configs/tp_zone_long_15m_day.json --since <D1 start>
   ```

   (Drop `--since` for the full window.) Needs liveohlc on :8765 and zonedet on
   :7329. Log to `results/build_15m_day_<window>_<ts>.log`. The output folder is
   new, so the `--force` trap cannot reach the benchmark's files.
### 6.1 Build result (2026-12-09)

Full window, one run under caffeinate, 343 min, log
`results/build_15m_day_full_20261208_231636.log`: **67/67 built**, no failures.
`databases/turning_points_15m_day/` holds 67 unified and 67 position files
(parquet + csv). Turning points: **151,878** against the replay's 151,913
(−35, 0.02%); 35 stocks match exactly and every stock is within ±2. Every
unified file carries `interval = 15minute` and `zone_intervals = ['day']`.

2. **Runs**, all tune phase, same universe, costs and store:
   - benchmark-shaped batch: `run_batch.py configs/tp_zone_long_15m_day.json`
     over the built stocks, **with** the 100% cap;
   - per-trade batch: the same with every long turning point and
     `--set strategy_params.max_gross=50`, **uncapped**, to filter by class and
     distance afterwards;
   - random-entry null at 15minute over the same window
     (`sanity_checks.py --interval 15minute`).
3. **Write-up**: numbers next to the benchmark's in BENCHMARK.md (the benchmark
   restricted to the same years if the window is shorter), against the null in
   % per trade, with the 3 missing stocks listed. Entry timestamps differ from
   the 60m run's, so trade-by-trade pairing on `(symbol, entry_ts)` does not
   apply; compare per-trade means with their t-statistics.

## 7. Decisions

| | question | decision |
|---|---|---|
| D1 | Tune window | full, 2015–2022 (user, 2026-12-08) |
| D2 | 15m detection parameters | 60m's (window 4, drop 4, ATR 15): same rules on finer bars |
| D3 | Time stop | 375 bars = 15 sessions, the benchmark's horizon |
| D4 | Build speed | sequential, as the benchmark was built |
| D5 | 15m bars | written once by livedf `derive.py`, not derived per request in liveohlc (user, 2026-12-08) |
| D6 | Organisation | one strategy, one config per variant (user, 2026-12-08) |
