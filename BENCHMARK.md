# Benchmark — `tp_zone_long`, daily zones only, tune phase, point-in-time Nifty 50

**This is the only result in this repo, and the one every future study is
measured against.** Everything run before 2026-12-08 was deleted on purpose: the
runs, their write-ups, the signal-file archives and the zone cache. Do not cite,
recover or reconstruct an older figure. If a number is not in this file or in the
run folder below, it has not been measured on the current inputs.

**It replaced the day + week benchmark on 2026-12-09** by the user's decision: the
entry now qualifies on the **daily** demand zone only. §13 records what that
change did, trade by trade. Charges stay NSE equity delivery (futures charges were
considered and not adopted).

| | |
|---|---|
| run | `results/cohort67_day_tune_20261209_151601/` |
| logs | `results/cohort67_day_tune_run_20261209_151600.log` (batch), `results/null_cohort67_fresh_20261208_103424.log` (null), `results/build_cohorts_60m_fresh_20261208_013358.log` (signal build) |
| phase | tune, 2015-01-01 → 2022-12-31. The holdout (2023 on) is untouched and not built |
| measured | 2026-12-09 |

## 1. What was run

**Strategy** `tp_zone_long`, config `configs/tp_zone_long_reliance_60m.json`
(its `symbols`, `name` and `signals` are overridden per stock; only the
signals file's *directory* is used):

| parameter | value |
|---|---|
| interval | 60minute |
| **maps** | **day** (a swing low qualifies on its rank-1 daily DZ only) |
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
| OHLCV | `databases/livedf/ready`, built 2026-12-08T00:19:04 by livedf `scripts/build.py` @ `71eec87`, raw manifest sha256 `d37da0460309bf53…`, data to 2026-11-30. Re-checked 2026-12-09: all 3,112 files listed in `results/livedf_ready_sha256_before_15m.txt` are byte-identical (the 15minute files added since are new, not changes) |
| served by | liveohlc on :8765 (commit `0abcd40`), checked bar-for-bar against `livedf/ready` on day and 60-minute bars on 2026-12-08: identical |
| zones | zonedetv1 `fe61df2`, source fingerprint `f315b8999b19`. Every map computed fresh into an emptied cache on 2026-12-08 |
| turning points | turningpoint `047b393` (branch `extended-turning-points`), built with `scripts/build_tune_batch.py --force` on 2026-12-08: 67/67 stocks, 0 failures, 538 minutes |
| signal files | `databases/turning_points/`, the 2026-12-08 build, **reused as is**. It holds day and week position files; this run reads only the day files. The weekly map never set a stock's start date: every stock's file starts on the same date as its daily-only build in `databases/turning_points_15m_day/`, so a daily-only build would not have started any stock earlier · **51,301 turning points** over 452.3 stock-years · every `decision_close` matches the store exactly |
| universe | `nifty50_cohorts.csv`, sha256 `9ecb9ba64c081eae…` |
| backtester | btinfra2: the commit that changed this file |

## 3. Headline

| | |
|---|---|
| trades | **3,858** (3,954 signals: 26 refused as off-universe, 70 skipped by the 100% gross cap) |
| win rate | **35.43%**, against a breakeven of 34.79% at this win/loss shape |
| avg win / avg loss | +2.03R / −1.08R |
| **avg R, net** | **+0.0201R** (sd 1.574, **t = +0.79**) |
| avg R, gross | +0.1075R (t = +4.24) |
| total, net | +77.6R |
| profit factor | 1.03 |
| bars held | median 31, mean 41.6 |
| exits | stop 2,178 · target 915 · time 462 · stop_gap 194 · target_gap 87 · end of window 22 |

The edge is **0.65 points of win rate** above breakeven. Net of costs it is not
distinguishable from zero.

## 4. Against random entry

The null (`scripts/sanity_checks.py --phase tune --interval 60minute --checks
1,2,3`) enters at random on the same universe, only while a stock was a member:
20 trials × 200 entries, 20-bar hold, from a pool of 651,052 forward returns
(mean +0.125%, sd 3.679%). **It does not depend on the entry rule**, so the
2026-12-08 run stands: same store, universe, window and charges.

Both sides are in the same units, P&L over entry notional, per trade:

| | per trade | se | t vs zero |
|---|---|---|---|
| strategy, gross | +0.3055% | 0.0766% | +3.99 |
| strategy, net | +0.0830% | 0.0765% | +1.08 |
| null, gross | +0.136% | | |
| null, net | −0.086% (charges 0.222%) | 0.0678% (trial sd 0.303% / √20) | |
| **strategy − null, net** | **+0.169%** | | **z = +1.65** |

**The entry beats random selection gross, and charges take most of the
difference.** z = +1.65 is short of 2: this sample cannot tell the strategy
from random entry. Across the null's trials, net per trade runs p10 −0.356%,
median −0.011%, p90 +0.279%, and 9 of 20 trials are positive.

The comparison is kinder to the strategy than it looks: it holds a median 31
bars against the null's 20, so it is credited with more exposure.

## 5. Costs

Costs average **0.0874R a trade** (median 0.0839R), at a median price/R of 37.6.
That is **4.3× the net edge**. Gross is +0.1075R and net +0.0201R; the whole
difference is charges, since slippage is zero. **Any real slippage comes straight
out of the +0.0201R.**

Trading stock futures instead would cut the charge schedule to a fraction of
delivery's (roughly 1/6 at 0.02% futures STT, 1/3 at the 0.05% in force from
1 April 2026) and so could raise avg R. That is not modelled here: it would also
need the futures' carry, rollover legs, lot sizes and margin.

## 6. Statistical power

z = +1.65 is limited from both sides. The null's 20 trials alone cap the gap's z
at 2.49, and the strategy's own sampling error alone at 2.21.

- With an exact null (many more trials), z = 3 needs about **7,100** strategy
  trades at this gap and spread.
- Scaling both sides together, about **12,700**.

This run has 3,858. The null is cheap to tighten (more trials); the strategy's
side is not, since it is capped by the universe and the 8-year phase.

## 7. By year

| year | trades | avg R net | t | total R |
|---|---|---|---|---|
| 2015 | 399 | −0.0897 | −1.24 | −35.8 |
| 2016 | 538 | +0.0081 | +0.12 | +4.4 |
| 2017 | 442 | +0.3476 | +4.18 | +153.6 |
| **2018** | **592** | **−0.1827** | **−3.09** | **−108.1** |
| 2019 | 471 | −0.1175 | −1.66 | −55.3 |
| 2020 | 428 | +0.1911 | +2.45 | +81.8 |
| 2021 | 464 | +0.2070 | +2.76 | +96.0 |
| 2022 | 524 | −0.1126 | −1.72 | −59.0 |

The win rate is stable but yearly totals swing widely. **2018 is the worst
year** and the only negative one past |t| = 3. 2019 and 2022 come next. Without
2018, the rest is +0.0569R (t = +2.04). That is an observation, not a filter:
dropping a year after seeing it is fitting.

## 8. Stocks that left the index lose

The 18 stocks whose last membership ends before the tune end: ACC, AMBUJACEM,
AUROPHARMA, BANKBARODA, BHEL, BOSCHLTD, GAIL, HINDPETRO, IDEA, INDUSTOWER,
LUPIN, NMDC, PNB, SAMMAANCAP, TATAPOWER, VEDL, YESBANK, ZEEL.

| | stocks | trades | avg R net | t |
|---|---|---|---|---|
| left the index | 18 | 622 | **−0.1567** | **−2.66** |
| stayed | 49 | 3,236 | **+0.0541** | **+1.93** |

Year by year (t-statistics):

| year | 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 |
|---|---|---|---|---|---|---|---|---|
| stayed | −0.88 | +0.94 | +4.39 | **−2.18** | −0.69 | +2.31 | +2.75 | −1.59 |
| left | −0.91 | −1.49 | +0.63 | **−2.62** | **−3.41** | +0.81 | +0.35 | 4 trades, all stops |

These are two separate effects. 2018 is negative in *both* groups, so it is a real
year effect rather than the leavers in disguise. The leavers' mean is negative in
five of eight years, and clearly so in 2018 and 2019 (t −2.62 and −3.41), so it
is not only 2018.

Stayers without 2018 come to +0.0880R (t = +2.88) on 2,768 trades. That is a
**hypothesis, not a result**: it drops a year and a third of the names after
seeing them. "Leaving the index" is also only known after the fact, so testing
it needs a screen that can be computed at entry time, written down before
measuring.

## 9. Concentration

- **WIPRO +39.3R, RELIANCE +35.8R and ASIANPAINT +27.5R make 132% of the
  +77.6R net.** The top 5 (with SBIN +24.1R and ADANIPORTS +21.6R) make 191%,
  so the other 62 together lose.
- Without the top 3, the other 64 stocks average **−0.0069R (t = −0.27)**.
- Only **31 of 67** stocks have a positive mean R. The worst three are
  POWERGRID −44.8R, CIPLA −27.5R and IOC −21.2R.

## 10. The cell tables are at noise level

With one zone map, three categorical breakdowns are left (`day_class`,
`day_atr_move_cat`, `tp_type`; `maps_hit` is `day` on every trade). They have 9
cells with at least 100 trades. **None reaches |t| > 2**, against about 0.4
expected from chance alone. The largest is `day_class` = through_band, 1,094
trades, +0.0536R, t = +1.12.

None of them is a finding. Testing one as a filter means stating it in advance
and confirming it somewhere it was not selected. The stock × move-size table in
`batch_report.txt` has single-digit counts per cell; do not read single cells.

## 11. The universe gate, checked on this run's trades

- **0 of 3,858 trades opened outside their stock's membership.**
- 5 trades were still open when their stock left the index, the longest
  exiting 20 calendar days after the stock's last membership day, as the exit
  policy allows. The first entry is 2015-04-08 and the last exit 2022-12-30, so
  nothing reaches the holdout.
- VEDL, the only stock that left and rejoined (in 2015, out 2016-17, back
  2018-20), traded in both periods. 17 signals in its gap years were refused
  (`off_univ`); 26 were refused across all stocks.

## 12. Reproduce it

Needs liveohlc on :8765, and zonedet on :7329 for the build only.

The build makes day **and** week position files (the script's default); this
benchmark reads only the day ones. Building them as before keeps the unified and
day files identical to the ones measured.

```bash
cd /Users/rohitchaudhary/SuperTrader/btinfra2 && caffeinate -i ./venv/bin/python scripts/build_tune_batch.py --force
```

```bash
cd /Users/rohitchaudhary/SuperTrader/btinfra2 && ./venv/bin/python scripts/smoke/smoke_tp_zone_long.py
```

```bash
cd /Users/rohitchaudhary/SuperTrader/btinfra2 && ./venv/bin/python scripts/run_batch.py configs/tp_zone_long_reliance_60m.json --name cohort67_day_tune --symbols $(./venv/bin/python -c "from btinfra.data import cohorts; u,_=cohorts.backtestable(as_of='2022-12-31', since='2015-01-01'); print(' '.join(sorted(str(m.tradingsymbol) for m in u)))")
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
costs and store. If its entry set overlaps this one, match both runs'
`pooled_lots.parquet` trade by trade (`scripts/compare_batches.py` matches on
`(symbol, tp)`), which is far more powerful than comparing two pooled means.
Report it against the null above, in % per trade, not against zero, and list the
3 missing stocks with it. If the store, the zones or the universe file change,
this benchmark is void: rebuild and re-measure it, and replace this file.

## 13. What dropping the weekly map changed

Measured against the day + week run it replaced
(`results/cohort67_fresh_tune_20261208_103306/`, same inputs), trade by trade
with `scripts/compare_batches.py`; the table is in the run folder as
`compare_vs_cohort67_fresh_tune_20261208_103306.txt`.

| | trades | avg R net | total R net |
|---|---|---|---|
| removed: qualified on the weekly map only | 914 | +0.021 | +18.9 |
| added: signals the gross cap had skipped | 5 | | +1.5 |

**The removed trades averaged the same as the ones kept**, so the per-trade
edge did not move (+0.0199R → +0.0201R net, +0.1066R → +0.1075R gross). What
changed is the count: 4,767 → 3,858 trades, so t fell from +0.88 to +0.79 and
the gap over random entry from z = +1.82 to +1.65. The removed trades lost
before 2019 (487 trades, −0.067R) and won from 2019 on (427, +0.121R); that is
the year effect of §7, not a property of the weekly map.

## 14. One ₹60L account, 15 positions (portfolio simulation)

Measured 2026-12-11. The sections above give every stock its own ₹10L. Here
the same trades share **one account of ₹60L**, split into **15 equal
positions** (the user's choice; the 1%-risk sizing is not used). Run:
`results/tp_zone_portfolio_60l_20261211_155722/` (`report.txt` there).

**What changes, and what doesn't.** Strategy `tp_zone_portfolio`
(`strategies/tp_zone_long/portfolio.py`), config
`configs/tp_zone_portfolio_60l.json`, runner `scripts/run_portfolio.py`. The
entry, stop, target, time stop, exit order, signal files, cohort gate, charges
and phase are the benchmark's. Only the money is shared:

- a new trade gets **1/15 of the account's value** at its decision close (sizes
  grow and shrink with the account), and at most 15 trades are open at once. A
  second signal in a stock already held takes its own position;
- **no free position → the signal is skipped** (`no_slot`);
- every exit on a bar is taken before any entry, so a freed position can be
  reused on that close. When more stocks signal on one bar than there are free
  positions, they are taken in a random order fixed by a seed (0 here);
- the account never borrows: a trade needs its cost plus a 0.2% charges reserve
  in cash, and is cut to fit when gains elsewhere leave less cash than 1/15 of
  the account (187 trades). Lowest cash in the run: ₹211.

**Checked against this benchmark.** With positions that never run out (₹60 Cr
split 1,500 ways, `results/check_portfolio_uncapped_20261211_155647/`), the
portfolio takes **3,928 trades: all 3,858 benchmark trades, identical in
entry, stop, target, exit time, exit price, exit reason and bars held, plus
exactly the 70 signals the benchmark's per-stock gross cap skipped.** So the
only difference in the real run is which signals find a free position.
`scripts/smoke/smoke_tp_zone_portfolio.py` covers the new rules on synthetic
bars.

| 2015-02-02 → 2022-12-30 | portfolio | Nifty 50 |
|---|---|---|
| ₹60L became | **₹73.1L** | ₹123.5L |
| total return | +21.9% | +105.8% |
| CAGR | **+2.5%** | +9.6% |
| ann. vol | 13.0% | 17.5% |
| Sharpe | 0.26 | 0.62 |
| max drawdown | **−38.0%** (peak 2018-01-23, trough 2020-03-23, back 2021-09-15) | −38.4% |

The Nifty 50 here is the price index: no dividends and no costs, so it is
kinder to the strategy than a total-return index would be. The portfolio's idle
cash earns nothing (on average 64% of the account is invested).

**Charges are most of the story.** Gross P&L ₹42.9L, charges ₹29.8L (0.22% of
each position a round trip), net ₹13.1L: charges took 69% of the gross.

**Positions.** 9.6 of 15 in use on average; all 15 full on 15% of bars, none
on 3%. Of 3,928 in-universe signals, 3,213 became trades (82%) and 715 found
no free position.

**The skipped signals were the worse ones.** Using their outcomes from the
check run: taken +0.047R net (t = +1.67), skipped −0.103R (t = −1.83),
difference t = +2.39, and the skipped ones did worse than the taken ones in 6
of 8 years. A likely reason, not yet checked: signals that arrive while every
position is full come in crowds, when many stocks dip together. One run and a t
of 2.4, so treat it as a lead, not a rule.

**The tie order barely matters.** Seeds 0-9: total return +20.2% to +26.3%,
CAGR 2.35% to 2.99%, max drawdown −37.0% to −38.6%, 3,209 to 3,217 trades.

| year | portfolio | Nifty 50 | trades (by entry) | avg R net |
|---|---|---|---|---|
| 2015 (from 2 Feb; first trade in Apr) | −8.3% | −9.7% | 305 | −0.167 |
| 2016 | +5.6% | +3.0% | 460 | +0.089 |
| 2017 | +21.4% | +28.7% | 385 | +0.346 |
| 2018 | −12.2% | +3.2% | 471 | −0.149 |
| 2019 | −7.3% | +12.0% | 401 | −0.088 |
| 2020 | +12.5% | +14.9% | 397 | +0.175 |
| 2021 | +14.9% | +24.1% | 377 | +0.258 |
| 2022 | −1.5% | +4.3% | 417 | −0.081 |

As in §7, 2018-19 sink it: the account fell from its Jan 2018 peak for over two
years while the index rose. No slippage is modelled, and the 3 missing stocks
(HDFC, CAIRN, IDFC) are still missing.

```bash
cd /Users/rohitchaudhary/SuperTrader/btinfra2 && ./venv/bin/python scripts/smoke/smoke_tp_zone_portfolio.py
```

```bash
cd /Users/rohitchaudhary/SuperTrader/btinfra2 && ./venv/bin/python scripts/run_portfolio.py configs/tp_zone_portfolio_60l.json
```

```bash
cd /Users/rohitchaudhary/SuperTrader/btinfra2 && ./venv/bin/python scripts/run_portfolio.py configs/tp_zone_portfolio_60l.json --name check_portfolio_uncapped --set initial_capital=600000000 --set strategy_params.n_positions=1500
```
