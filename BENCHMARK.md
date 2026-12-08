# Benchmark — `tp_zone_long`, tune phase, point-in-time Nifty 50

**This is the only result in this repo, and the one every future study is
measured against.** Everything run before 2026-12-08 was deleted on purpose: the
runs, their write-ups, the signal-file archives and the zone cache. Do not cite,
recover or reconstruct an older figure. If a number is not in this file or in the
run folder below, it has not been measured on the current inputs.

| | |
|---|---|
| run | `results/cohort67_fresh_tune_20261208_103306/` |
| logs | `results/cohort67_fresh_tune_run_20261208_103305.log` (batch), `results/null_cohort67_fresh_20261208_103424.log` (null), `results/build_cohorts_60m_fresh_20261208_013358.log` (signal build) |
| phase | tune, 2015-01-01 → 2022-12-31. The holdout (2023 on) is untouched and not built |
| measured | 2026-12-08 |

## 1. What was run

**Strategy** `tp_zone_long`, config `configs/tp_zone_long_reliance_60m.json`
(its `symbols`, `name` and `signals` are overridden per stock; only the
signals file's *directory* is used):

| parameter | value |
|---|---|
| interval | 60minute |
| maps | day, week |
| classes | in_band, through_band |
| tp_types | standard, extended |
| zone_filters | none |
| stop_depth_datr | 0.25 |
| rrr (target) | 2.5 |
| time_stop_bars | 105 |
| risk_per_trade | 1% |
| max_gross | 100% |
| product | delivery (full NSE delivery charges) |
| **slippage** | **0 bps**: no slippage is modelled |

**Universe** is the point-in-time Nifty 50 (`btinfra.data.cohorts`,
`databases/nse_universe/lists/nifty50_cohorts.csv`). Cohort year Y is the
membership at the March-Y review, tradable from the first session on or after
1 April Y to the day before cohort Y+1. September reviews are not applied on
their own dates (they arrive with the next April cohort, up to ~6 months late).

- **67 stocks traded**, 381.1 stock-years inside their membership windows, 19
  distinct per-stock windows.
- **3 members are missing, and every result here is that much kinder than
  reality:** HDFC (in the index 2015-2022, no Kite data), CAIRN and IDFC (2015
  cohort, no Kite data).
- **Entries are gated, exits are not.** A stock can only be entered on a bar
  inside its membership. A lot open when the stock leaves runs on to its own
  stop, target or time stop; each window is padded 31 calendar days for that,
  clipped so nothing reaches the holdout.

## 2. Inputs, and where each came from

| input | state used |
|---|---|
| OHLCV | `databases/livedf/ready`, built 2026-12-08T00:19:04 by livedf `scripts/build.py` @ `71eec87`, raw manifest sha256 `d37da0460309bf53…`, data to 2026-11-30 |
| served by | liveohlc on :8765 (commit `0abcd40`, process started 2026-12-08 01:01), checked bar-for-bar against `livedf/ready` on day and 60-minute bars: identical |
| zones | zonedetv1 `fe61df2`, source fingerprint `f315b8999b19` (the server started after the newest source edit). Zone cache emptied first; every map computed fresh |
| turning points | turningpoint `047b393` (branch `extended-turning-points`), built with `scripts/build_tune_batch.py --force`: 67/67 stocks, 0 failures, 538 minutes |
| signal files | `databases/turning_points/`, 402 files (unified + day + week position, parquet + csv) · **51,301 turning points** over 452.3 stock-years, 103.9-126.8 per stock-year · every `decision_close` matches the store exactly, 0 timestamps missing |
| universe | `nifty50_cohorts.csv`, sha256 `9ecb9ba64c081eae…` |
| backtester | btinfra2: the commit that added this file |

## 3. Headline

| | |
|---|---|
| trades | **4,767** (4,917 signals: 30 refused as off-universe, 120 skipped by the 100% gross cap) |
| win rate | **35.56%**, against a breakeven of 34.91% at this win/loss shape |
| avg win / avg loss | +2.02R / −1.08R |
| **avg R, net** | **+0.0199R** (sd 1.569, **t = +0.88**) |
| avg R, gross | +0.1066R (t = +4.69) |
| total, net | +95.0R |
| profit factor | 1.03 |
| bars held | median 31, mean 41.8 |
| exits | stop 2,666 · target 1,124 · time 586 · stop_gap 257 · target_gap 108 · end of window 26 |

The edge is **0.65 points of win rate** above breakeven. Net of costs it is not
distinguishable from zero.

## 4. Against random entry

The null (`scripts/sanity_checks.py --phase tune --interval 60minute --checks
1,2,3`) enters at random on the same universe, only while a stock was a member:
20 trials × 200 entries, 20-bar hold, from a pool of 651,052 forward returns
(mean +0.125%, sd 3.679%).

Both sides are in the same units, P&L over entry notional, per trade:

| | per trade | se | t vs zero |
|---|---|---|---|
| strategy, gross | +0.3145% | 0.0705% | +4.46 |
| strategy, net | +0.0919% | 0.0704% | +1.30 |
| null, gross | +0.136% | | |
| null, net | −0.086% (charges 0.222%) | 0.0678% (trial sd 0.303% / √20) | |
| **strategy − null, net** | **+0.178%** | | **z = +1.82** |

**The entry beats random selection gross, and charges take most of the
difference.** z = +1.82 is short of 2: this sample cannot tell the strategy
from random entry. Across the null's trials, net per trade runs p10 −0.356%,
median −0.011%, p90 +0.279%, and 9 of 20 trials are positive.

The comparison is kinder to the strategy than it looks: it holds a median 31
bars against the null's 20, so it is credited with more exposure.

## 5. Costs

Costs average **0.0867R a trade** (median 0.0834R), at a median price/R of 37.5.
That is **4.3× the net edge**. Gross is +0.1066R and net +0.0199R; the whole
difference is charges, since slippage is zero. **Any real slippage comes straight
out of the +0.0199R.**

## 6. Statistical power

z = +1.82 is limited from both sides. The null's 20 trials alone cap the gap's z
at 2.63, and the strategy's own sampling error alone at 2.53.

- With an exact null (many more trials), z = 3 needs about **6,700** strategy
  trades at this gap and spread.
- Scaling both sides together, about **13,000**.

This run has 4,767. The null is cheap to tighten (more trials); the strategy's
side is not, since it is capped by the universe and the 8-year phase.

## 7. By year

| year | trades | avg R net | t | total R |
|---|---|---|---|---|
| 2015 | 519 | −0.1301 | −2.06 | −67.5 |
| 2016 | 655 | +0.0332 | +0.52 | +21.8 |
| 2017 | 521 | +0.3079 | +4.08 | +160.4 |
| **2018** | **758** | **−0.1779** | **−3.40** | **−134.9** |
| 2019 | 610 | −0.0815 | −1.30 | −49.7 |
| 2020 | 522 | +0.1536 | +2.18 | +80.2 |
| 2021 | 533 | +0.2276 | +3.24 | +121.3 |
| 2022 | 649 | −0.0563 | −0.94 | −36.5 |

The win rate is stable but yearly totals swing widely. **2018 is the worst
year** and the only negative one past |t| = 3. 2015 is second worst. Without
2018, the rest is +0.0573R (t = +2.28). That is an observation, not a filter:
dropping a year after seeing it is fitting.

## 8. Stocks that left the index lose

The 18 stocks whose last membership ends before the tune end: ACC, AMBUJACEM,
AUROPHARMA, BANKBARODA, BHEL, BOSCHLTD, GAIL, HINDPETRO, IDEA, INDUSTOWER,
LUPIN, NMDC, PNB, SAMMAANCAP, TATAPOWER, VEDL, YESBANK, ZEEL.

| | stocks | trades | avg R net | t |
|---|---|---|---|---|
| left the index | 18 | 797 | **−0.1312** | **−2.51** |
| stayed | 49 | 3,970 | **+0.0503** | **+2.00** |

Year by year (t-statistics):

| year | 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 |
|---|---|---|---|---|---|---|---|---|
| stayed | −2.03 | +1.40 | +4.50 | **−2.29** | −0.70 | +1.97 | +3.26 | −0.93 |
| left | −0.71 | −1.48 | +0.23 | **−3.07** | −1.98 | +0.99 | +0.21 | −0.16 |

These are two separate effects. 2018 is negative in *both* groups, so it is a real
year effect rather than the leavers in disguise. The leavers' mean is negative in
five of eight years, and clearly so in 2016, 2018 and 2019 (t −1.48 to −3.07),
so it is not only 2018.

Stayers without 2018 come to +0.0833R (t = +3.02) on 3,376 trades. That is a
**hypothesis, not a result**: it drops a year and a third of the names after
seeing them. "Leaving the index" is also only known after the fact, so testing
it needs a screen that can be computed at entry time, written down before
measuring.

## 9. Concentration

- **RELIANCE +34.4R, ASIANPAINT +29.6R and ADANIPORTS +27.9R make 97% of the
  +95.0R net.** The top 5 make 152%, so the other 62 together lose.
- Without the top 3, the other 64 stocks average **+0.0007R (t = +0.03)**.
- Only **36 of 67** stocks have a positive mean R. The worst three are
  POWERGRID −38.8R, ZEEL −30.7R and CIPLA −25.9R.

## 10. The cell tables are at noise level

Across the six categorical breakdowns (`day_class`, `week_class`,
`day_atr_move_cat`, `week_atr_move_cat`, `maps_hit`, `tp_type`), 26 cells have
at least 100 trades. **3 reach |t| > 2, against about 1.2 expected from chance
alone:**

| cell | trades | avg R net | t |
|---|---|---|---|
| `week_atr_move_cat` = L | 684 | +0.1656 | +2.66 |
| `week_class` = short_3_plus | 996 | +0.1089 | +2.12 |
| `day_class` = short_1_2 | 173 | −0.2333 | −2.11 |

None of them is a finding. Testing one as a filter means stating it in advance
and confirming it somewhere it was not selected. The stock × move-size table in
`batch_report.txt` has single-digit counts per cell; do not read single cells.

## 11. The universe gate, checked on this run's trades

- **0 of 4,767 trades opened outside their stock's membership.**
- 6 trades were still open when their stock left the index, the longest for 19
  days, as the exit policy allows. The first entry is 2015-04-06 and the last
  exit 2022-12-30, so nothing reaches the holdout.
- VEDL, the only stock that left and rejoined (in 2015, out 2016-17, back
  2018-20), traded in both periods. 20 signals in its gap years were refused
  (`off_univ`); 30 were refused across all stocks.

## 12. Reproduce it

Needs liveohlc on :8765, and zonedet on :7329 for the build only.

```bash
cd /Users/rohitchaudhary/SuperTrader/btinfra2 && caffeinate -i ./venv/bin/python scripts/build_tune_batch.py --force
```

```bash
cd /Users/rohitchaudhary/SuperTrader/btinfra2 && ./venv/bin/python scripts/smoke/smoke_tp_zone_long.py
```

```bash
cd /Users/rohitchaudhary/SuperTrader/btinfra2 && ./venv/bin/python scripts/run_batch.py configs/tp_zone_long_reliance_60m.json --name cohort67_fresh_tune --symbols $(./venv/bin/python -c "from btinfra.data import cohorts; u,_=cohorts.backtestable(as_of='2022-12-31', since='2015-01-01'); print(' '.join(sorted(str(m.tradingsymbol) for m in u)))")
```

```bash
cd /Users/rohitchaudhary/SuperTrader/btinfra2 && ./venv/bin/python scripts/sanity_checks.py --phase tune --interval 60minute --checks 1,2,3
```

The build is resumable but **interrupting a `--force` build is a trap**: a
plain re-run skips every stock whose unified file exists, including old ones
not yet rebuilt. Resume with `--force --only <remaining stocks>`. With an empty
zone cache the build takes about 9 hours; keep the machine on mains power with
the lid open.

**Comparing a new study to this benchmark.** Run it on the same universe, phase,
costs and store. If its entry set overlaps this one, merge both runs'
`pooled_lots.parquet` on `(symbol, entry_ts)` and compare trade by trade, which
is far more powerful than comparing two pooled means. Report it against the null
above, in % per trade, not against zero, and list the 3 missing stocks with it.
If the store, the zones or the universe file change, this benchmark is void:
rebuild and re-measure it, and replace this file.
