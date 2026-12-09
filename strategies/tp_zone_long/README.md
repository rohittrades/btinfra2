# tp_zone_long

Long a **turning point** (a qualified swing low, from the turningpoint repo) that
sits **in** or **through** its daily or weekly **demand zone**, with a stop where
the swing low *gives way*, a 2.5R target and a 15-session time stop. Each signal
is its own lot; a new signal while one is open adds a lot. **The benchmark uses
the daily zone only** (`maps: ["day"]` in its config, since 2026-12-09); the
weekly map stays available as a parameter.

Registered as `tp_zone_long`. Config: [`configs/tp_zone_long_reliance_60m.json`](../../configs/tp_zone_long_reliance_60m.json).

```bash
./venv/bin/python scripts/run_backtest.py configs/tp_zone_long_reliance_60m.json
```

## Universe and clock

| | |
|---|---|
| symbol | RELIANCE (one symbol per run; `symbol` param) |
| bars | `60minute`, liveohlc via `ApiSource` |
| period | 2015-02-02 → 2022-12-31 15:30 — the **tune** phase, the range the
  signal files cover. The last three years are a holdout (`btinfra/config.py`) |
| product | delivery (lots are held across sessions) |
| universe | the **point-in-time Nifty 50** (`entry_windows`, below) |

### The universe gate

A stock may only be **entered** on a bar when it was actually in the Nifty 50
that year, from `databases/nse_universe/lists/nifty50_cohorts.csv` via
`btinfra.data.cohorts`. Without this a run keeps trading a name years after it
left the index, so what began as a large-cap backtest quietly becomes a
midcap one — the drift the cohorts file exists to remove.

**Entries are gated; exits are not** (decided 2026-12-05). A lot still open when
its stock leaves the index at the March review runs on to its own stop, target
or time stop. Squaring off at the review would be an exit these rules never
asked for, and `time_stop_bars` bounds how long such a lot can live. So a
runner pads the end of the window past the last eligible bar — 31 calendar days
at `60minute` and 105 bars — and never past the phase end, so a tune run cannot
reach into the holdout to finish them.

Both runners apply it (`scripts/universe_gate.py`), `--universe none` turns it
off, and a signal refused by it is reported as `not_in_universe` rather than
dropped. Membership can have gaps: VEDL was in for 2015, out for 2016–17, back
for 2018–20, which is why `entry_windows` is a list of spells and not one range.

## Data inputs

The signals come from turningpoint as parquet files, not from code imported here.
They live in the shared store, `databases/turning_points/`:

| file | what this strategy reads from it |
|---|---|
| `unified_RELIANCE_60minute_2015-02-02_2022-12-31.parquet` | each turning point: `side`, `tp_type`, `extreme_ts`, `decision_ts`, `price`, `decision_close`, `atr`, `move`, `day_atr_28`, and the rank-1 own-side zone's `atr_move_cat` (plus any field a zone filter names) |
| `position_RELIANCE_…parquet` | `zone_day_dz_rank1_offset_class`, the position class against the daily DZ |
| `position_week_RELIANCE_…parquet` | `zone_week_dz_rank1_offset_class`, the same against the weekly DZ |

**Never read:** the unified file's `forward_*` columns (hindsight). The loader
(`signals.py`) names every column it reads and refuses `forward_*`. Everything
it reads is known at the close of `decision_ts`, which is turningpoint's own
guarantee.

**The loader fails loudly** if the file is for another symbol, doesn't cover
the run's range, lacks a column (a file built before extended turning points
has no `tp_type`), or if a position file doesn't match its unified file. At
run time the strategy also checks that every decision bar is on the panel and
that `decision_close` equals the panel's close there. Today they match exactly,
since both read liveohlc.

**Building or rebuilding the files,** for any stocks (liveohlc and zonedet must
be up; about 2 minutes a stock once zonedet's maps are mostly cached):

```bash
scripts/build_turning_points.sh RELIANCE TCS INFY
```

That runs turningpoint's own `scripts.unified_sample` and `zone_proximity
position` (daily, then `--zone-interval week`) in turningpoint's venv, writing
to `databases/turning_points/`. `FROM`, `TO` and `INTERVAL` override the range.

**Several stocks at once:** one independent backtest per stock, then a per-stock
table and all trades pooled (including a stock × daily-zone move size table):

```bash
./venv/bin/python scripts/run_batch.py configs/tp_zone_long_reliance_60m.json --symbols RELIANCE TCS INFY
```

Each stock's signal file is found by glob, `unified_<symbol>_<interval>_*.parquet`
in the config's signal directory, and **its window is clipped to what that file
covers** — the files do not share one date range, because a stock listed inside
the window starts at its own date. Two files matching one symbol is an error that
names them rather than a silent choice. The per-stock table reports each window;
stocks with different windows saw different markets, so the equity columns are
not comparable across rows.

## Entry

A swing low (`side == "long"`, standard or extended `tp_type`) qualifies when, on
the **daily or the weekly** map, it is **hit**:

- its position class against that map's rank-1 intact DZ is `in_band` or
  `through_band` (zone_proximity's S2 classes, in `day_atr_28`), and
- that zone passes the map's `zone_filters`, if any.

Enter **at the decision bar's close**, `decision_close`, the moment the turning
point first becomes known.

### Zone filters

Optional, per map, as allowed values of a rank-1 zone field. Today that's
`atr_move_cat`, zonedet's move-size bin for the move that formed the zone
(XS ≤ 1.7, S ≤ 2.25, M ≤ 3.5, L ≤ 5.0, XL > 5.0 zone ATRs):

```json
"zone_filters": {"day": {"atr_move_cat": ["M", "L", "XL"]},
                 "week": {"atr_move_cat": ["M", "L", "XL"]}}
```

A map with no entry isn't filtered. A filter acts on its own map only: a turning
point that fails the daily filter is still taken if it qualifies on the weekly
map. So a daily-only filter on `XS` removes the XS signals that qualified on the
daily map alone, and keeps the ones that also qualified on the weekly map.

One run with a filter, without editing the config:

```bash
./venv/bin/python scripts/run_backtest.py configs/tp_zone_long_reliance_60m.json --set strategy_params.zone_filters='{"day": {"atr_move_cat": ["M","L","XL"]}}'
```

## Exit

Checked on every bar after entry, in this order:

| rule | fills at | reason |
|---|---|---|
| bar opens at or below the stop | the open | `stop_gap` |
| bar opens at or above the target | the open | `target_gap` |
| low reaches the stop (wins if the target was also reached in the same bar) | the stop | `stop` |
| high reaches the target | the target | `target` |
| 105 bars after the entry bar (15 sessions) | that bar's close | `time` |
| last bar of the run, still open | its close | `end` |

- **Stop:** `price − 0.25 × day_atr_28`. This is turningpoint's *story end*:
  the swing low has given way once a bar trades a quarter of a daily ATR past it.
- **Target:** `entry + 2.5 × R`, with `R = entry − stop`.

## Sizing

- `shares = floor(1% × equity ÷ R)`, using equity marked at the decision bar's
  close, before that bar's fills.
- Lots add up. A new lot is shrunk so all open lots' value stays ≤ 100% of
  equity (`capped`), or skipped if under 1 share is left (`skip_reason = cap`).
- A signal on the run's last bar is skipped (`last_bar`).

## Parameters

| param | default | |
|---|---|---|
| `signals` | — | path to the unified file (or a signal table, in tests) |
| `symbol` | `RELIANCE` | |
| `maps` | `["day", "week"]` | maps a turning point can qualify on (OR) |
| `classes` | `["in_band", "through_band"]` | position classes that qualify |
| `tp_types` | `["standard", "extended"]` | |
| `zone_filters` | `{}` | see above |
| `entry_windows` | `None` | spells the stock may be entered in, `[[from, to], ...]`. `None` trades every signal in the file; the runners fill it from the cohorts |
| `stop_depth_datr` | 0.25 | stop distance past the extreme, in daily ATR |
| `rrr` | 2.5 | target in multiples of R |
| `risk_per_trade` | 0.01 | fraction of equity at risk per lot |
| `max_gross` | 1.0 | cap on all open lots' value, as a fraction of equity |
| `time_stop_bars` | 105 | bars after entry before squaring off |

## Outputs

`results/<name>_<timestamp>/` holds the engine's usual files plus:

- **`lots.parquet`:** one row per lot, with entry and exit (bar, time, level, filled price), stop, target, R per share, shares wanted and filled, exit reason, bars held, costs, gross and net P&L, and gross and net R. It also carries the turning point's `tp`, `tp_type`, `maps_hit`, and each map's class and `atr_move_cat`.
- **`signals.parquet`:** every qualifying signal, with its `lot_id` or `skip_reason`. Its attrs record the source files, the filter funnel and turningpoint's own build details.
- **`report.txt`** and **`trade_metrics.json`:** the report printed by the run script.

## Look-ahead and realism notes

- **Entries:** at the decision close, the first instant the turning point is
  known. The zone maps behind the classes are read as of the last completed
  session (turningpoint's `zone_cutoff`).
- **Exits:** stops and targets are levels set at entry. They fill on the bar
  that trades through them, at the level, or at the open on a gap. The engine
  refuses a fill price outside the bar's low–high range.
- **Costs:** delivery charges average 0.087R per lot (median 0.084R) in the
  benchmark, 4.3× its net edge, so gross and net differ a lot. No slippage is
  modelled (`slippage_bps` 0).
- **Cash:** when the gross cap binds, buy-side charges can take cash slightly
  below zero. In the benchmark, 41 of 67 stocks dipped below zero at some
  point, worst −₹1,057 on ₹10L (ASIANPAINT). There's no margin model.
- **Time stop:** the 105 bars are counted on the panel. RELIANCE has 12
  off-hours hourly bars over 2015–2022 (special sessions); they count, as they
  do in turningpoint's forward window.

## Caveats

- **The result is [BENCHMARK.md](../../BENCHMARK.md)**, the only one there is:
  3,858 trades on 67 stocks, daily zones only, +0.0201R net (t = +0.79), not
  distinguishable from random entry after costs. One stock alone is about 90
  lots (RELIANCE: 93 signals, 89 lots), so a per-stock result means little.
  Splits by class, type or zone size are at noise level (BENCHMARK.md §10).
- **Thresholds:** a filter chosen by looking at results is fitted to them. Check it
  on stocks or years it wasn't chosen from, with `scripts/compare_batches.py`.
