# btinfra2

The **engine core of [btinfra](../btinfra)**, without its strategies or its
research tooling: a modular, **event-driven** backtester for the SuperTrader
projects. Price data comes from the **liveohlc API**, which serves stocks,
indices, and equal-weight synthetic indices off livedf's store
(`databases/livedf/ready`).

The Python package is still named `btinfra`, so `import btinfra as bt` works as
it did there. Each repo has its own `venv/`, so the two never collide.

> **The backtest timeline is 2015 → 2026, and the last three years are a
> holdout.** Kite intraday history begins **2015-02-02** (day bars reach back to
> 2008, but intraday is the binding constraint, so nothing here claims a longer
> record). That span is split once and for all, in
> [`btinfra/config.py`](btinfra/config.py) as `PHASES`:
>
> | phase | window | use |
> |---|---|---|
> | `tune` | 2015-01-01 → 2022-12-31 | 8 complete years. Fit, search, choose — everything. |
> | `holdout` | 2023-01-01 → 2026-12-31 | 3 years. **The golden test, run once, at the end.** |
> | `all` | 2015-01-01 → 2026-12-31 | only for work that fits nothing (engine checks, data integrity). |
>
> **Every look at the holdout spends it.** A threshold picked after seeing a
> holdout number is a tuning-period threshold wearing a disguise, and there is no
> second holdout to catch it. Use `phase_window("tune")` rather than typing dates.

> **New here?**
> - [BENCHMARK.md](BENCHMARK.md): **the one result this repo has**, the
>   `tp_zone_long` tune-phase run every future study is measured against. No
>   older result exists to cite.
> - [WALKTHROUGH.md](WALKTHROUGH.md): a guided tour of the code, one piece at a
>   time, with runnable examples.
> - [ARCHITECTURE.md](ARCHITECTURE.md): the reference map, covering data flow,
>   the per-bar loop, and how to add a strategy or a data source.
> - [SANITY_CHECKS.md](SANITY_CHECKS.md): what the engine was measured against —
>   buy-and-hold vs the benchmark, its short mirror, and the random-entry null a
>   strategy has to beat.

## What was carried over, and what was left behind

Taken from btinfra at `a0b0903` (branch `cross_tf_trade_conti`, 2026-09-08).
None of the package files had uncommitted changes.

| Kept | Left in btinfra |
|---|---|
| data layer: `ApiSource`, `LocalParquetSource`, `KiteSource`, calendar, universe, `FeatureAPI` | every strategy, including the built-in buy-and-hold, SMA crossover and momentum examples |
| engine, execution (costs, slippage), portfolio | `SequenceClient` (the db_builder `:7501` client) |
| strategy base class + registry | the regime test matrix (`regimes.py`) and its runner |
| equity-curve metrics + tearsheet | the ENTRY metrics tier and trade-log scoring |
| runner (`RunConfig`, `run`, `sweep`) | scan, backtest and chart scripts; PLAYBOOK, METRICS, REGIME_TESTING, STRATEGIES docs |
| smoke tests (rewired to their own throwaway strategies) | git history |

## Design at a glance

- **Event-driven engine**: a real per-bar simulation loop (honest look-ahead
  handling, path-dependent logic), with signal math vectorized inside strategies
  for speed.
- **N-position portfolio from day one**: single-name is just N=1;
  cross-sectional (rank across a universe) is first-class.
- **Lean custom core**: pandas, numpy and pyarrow only. No heavyweight backtest
  framework (they don't run cleanly on py3.14 / pandas 3.0 anyway).
- **One `DataSource` seam**: price data comes from the **liveohlc API**
  (`ApiSource`, the default; there is no automatic parquet fallback).
  `LocalParquetSource` and `KiteSource` sit behind the same seam, so swapping
  sources is a one-line config change.

## Quick start

**Prerequisite:** the liveohlc API must be running (default
`http://127.0.0.1:8765`; override via `LIVEOHLC_BASE_URL`). If it's down, runs
fail loudly.

```bash
python3 -m venv venv
./venv/bin/pip install -e .
./venv/bin/python scripts/smoke/smoke_engine.py     # engine vs hand-computed numbers (reads parquet, no API)
./venv/bin/python scripts/smoke/smoke_fills.py      # explicit-fill hook + same-bar re-mark (fully offline)
./venv/bin/python scripts/smoke/smoke_tp_zone_long.py  # tp_zone_long on synthetic bars (+ its loader, if the files exist)
./venv/bin/python scripts/smoke/smoke_features.py   # feature seam (fully offline)
./venv/bin/python scripts/smoke/smoke_data.py       # parquet store integrity (+ API catalog)
./venv/bin/python scripts/smoke/smoke_api.py        # API source vs parquet (needs liveohlc up)
```

> **Known failure: `smoke_api.py` step 3.** Since liveohlc's 2026-08-26 change,
> `to_date` is a point-in-time cutoff: a bar is returned only once it has
> *closed*. So `to_date=<date>T00:00:00` with `interval=day` no longer returns
> that day. `DataSource.get` documents `end` as inclusive and
> `LocalParquetSource` still honours that, so the two sources disagree on the
> last bar of a day window. That breaks step 3's api-vs-local equality check.
> This is carried over from btinfra unchanged; picking one convention is still
> an open decision. See the note at the top of `btinfra/data/api.py`.

## Writing and running a strategy

Strategies live in the top-level [`strategies/`](strategies/) package, outside the
engine. Importing it registers them; it isn't installed into the venv, so the
scripts put the repo root on `sys.path` first. One ships today:
[`tp_zone_long`](strategies/tp_zone_long/README.md), long hourly turning points
(from the turningpoint repo) at their daily/weekly demand zone, run per stock
across the point-in-time Nifty 50; its result, on the daily zone only, is
[BENCHMARK.md](BENCHMARK.md). Run any
registered strategy from a JSON `RunConfig`:

```bash
./venv/bin/python scripts/run_backtest.py configs/tp_zone_long_reliance_60m.json
```

That prints the equity metrics, buy-and-hold of the symbol over the same bars
and, for a strategy that keeps a trade log, trade stats in R, and saves it all
under `results/`. `--set key=value` overrides a field for one run.
`scripts/run_batch.py CONFIG --symbols A B C` runs the same config once per stock
and adds a per-stock table and the trades of all stocks pooled.
`scripts/compare_batches.py BASE VARIANT --split DATE` compares two batches (say,
without and with a filter) before and after a date, including the R of the
trades the variant removed. `scripts/batch_equity.py BATCH` adds a batch's
per-stock accounts into one equity curve, with its metrics and an equal-weight
buy-and-hold of the same stocks. `scripts/run_portfolio.py CONFIG` is the real
portfolio: every cohort stock trading out of ONE account with a fixed number of
equal positions (`tp_zone_portfolio`), against the Nifty 50 (BENCHMARK.md §14).
`scripts/portfolio_chart.py RUN` draws that run's money curve and drawdowns
beside the Nifty 50 as one offline page in `charts/`, and writes the data file
of the claude.ai dashboard "tp_zone_long portfolio vs Nifty 50": replace the
file attached in its Sources to show a new run. Both use the same page,
`btinfra/viz/static/portfolio.html`.

To write one: subclass `Strategy`, register it by name, and run it from a
`RunConfig`:

```python
import btinfra as bt
from btinfra.strategy import Strategy, register

@register("my_strategy")                 # makes it runnable by name
class MyStrategy(Strategy):
    def __init__(self, lookback: int = 20):
        self.lookback = lookback

    def prepare(self, panel):            # optional: vectorized, once, over the whole panel
        ...

    def on_bar(self, ctx):               # every bar; sees only data <= ctx.i
        ...                              # return {symbol: weight} (the full book) or None to hold

# Single name
res = bt.run(bt.RunConfig(
    name="reliance_demo", strategy="my_strategy", strategy_params={"lookback": 40},
    symbols=["RELIANCE"], interval="day", start="2018-01-01", end="2024-12-31",
    product="delivery", slippage_bps=1.0,
))
print(res.summary())                     # metrics + path to persisted artifacts

# A whole index universe
bt.run(bt.RunConfig(name="n50_demo", strategy="my_strategy", universe="nifty50",
                    interval="day", start="2018-01-01", end="2024-12-31"))

# The equal-weight NIFTY50 synthetic index as one instrument (API only)
bt.run(bt.RunConfig(name="n50_ew_demo", strategy="my_strategy", symbols=["NIFTY50"],
                    instrument_type="index", mode="equalwt",
                    interval="day", start="2020-01-01", end="2024-12-31"))
```

A strategy that manages its own trades (lots with their own stops and targets)
returns `None` from `on_bar` and hands the engine explicit fills instead
(`pop_fills` → `FillRequest(symbol, quantity, price, tag)`, filled on the
current bar at a price inside its range), and may return extra frames, such as
a trade log, from `finalize`, which the runner saves beside the run.

The return-value rules, the `BarContext` accessors, and same-bar close fills
(`pop_close_fills` / `pop_close_fill_prices`, for stops) are covered in
[ARCHITECTURE.md §7](ARCHITECTURE.md#7-writing-a-new-strategy) and
[`btinfra/strategy/base.py`](btinfra/strategy/base.py). `bt.sweep(...)` grids
over `strategy_params`.

## Layout

```
btinfra/
  config.py            paths, intervals, constants
  data/                DataSource seam + calendar + universe
    base.py            DataSource protocol, canonical frame
    api.py             ApiSource: liveohlc API (THE OHLCV source)
    local.py           LocalParquetSource (direct parquet; opt-in only)
    kite.py            KiteSource (live; future toggle)
    factory.py         make_source("api" | "local" | "kite")
    calendar.py        NSE trading-day calendar (via API /tradable-days)
    universe.py        index constituents (via API /constituents)
    cohorts.py         THE backtest universe: the point-in-time Nifty 50 (annual March cohorts)
    features.py        FeatureAPI: external as-of feature reads (ctx.feature)
    http.py            get_json: shared retrying GET for both services
  engine/              Panel + event-driven loop + result
  execution/           orders, Indian-equity costs, slippage
  portfolio/           positions, cash, equity curve
  strategy/            Strategy + BarContext + registry (no strategies)
  metrics/             equity-curve stats, trade-log stats in R, optional tearsheet
  runner/              RunConfig + run() + param sweep
  viz/                 self-contained HTML pages: trades (trades.py), portfolio vs Nifty 50 (portfolio.py)
strategies/            the strategies (imported by scripts, not installed)
  tp_zone_long/        turningpoint swing lows at daily/weekly DZs (README = spec)
configs/               JSON RunConfigs, one per backtest
scripts/
  sanity_checks.py     engine vs the market on the cohort universe (see SANITY_CHECKS.md)
  run_backtest.py      run a config, print and save the report
  run_batch.py         run a config across several stocks: per-stock table + pooled splits
  universe_gate.py     the point-in-time entry gate both runners share
  build_tune_batch.py  build every cohort stock's signal files, each from its own start
  compare_batches.py   baseline vs variant batch, split by date and stock group
  batch_equity.py      a batch's per-stock accounts as one equity curve + metrics
  run_portfolio.py     one shared account over the cohort universe, N equal positions
  portfolio_chart.py   a portfolio run's money curve beside the Nifty 50: page + dashboard data
  trade_viewer.py      draw a batch's trades, sampled by market regime, as chart pages
  nifty_by_outcome.py  how far the Nifty 50 moved over each trade, by its outcome
  build_turning_points.sh  build turningpoint's signal files for tp_zone_long, per stock
scripts/smoke/
  _fixtures.py         throwaway strategies + synthetic bars for the smoke tests
  smoke_engine.py      engine vs hand-computed numbers
  smoke_fills.py       explicit fills at named prices; same-bar re-mark
  smoke_tp_zone_long.py  each exit path, sizing/cap, P&L reconciliation, look-ahead cut
  smoke_tp_zone_portfolio.py  same trades as tp_zone_long; positions, ties, cash, own bars
  smoke_features.py    feature seam, in-process fake API
  smoke_data.py        parquet OHLCV integrity (+ API catalog)
  smoke_api.py         API source vs parquet; index + equal-weight index
```

Backtest artifacts land in `results/` (git-ignored; override with
`BTINFRA_RESULTS`).

## Canonical bar frame

Every `DataSource.get(symbol, interval, start, end)` returns a DataFrame:
- index `datetime` (naive IST, ascending, unique),
- columns `open, high, low, close` (float64), `volume` (int64),
- inclusive on both range bounds (but see the `ApiSource` end-bound note
  above); an empty range gives an empty (typed) frame.

## External features

A strategy can read a non-price input per bar with `ctx.feature(name)`, which
returns a Series over this bar's tradable names, fetched **as of the current
bar**:

```
GET {feature_base_url}/feature?name=<feat>&symbol=<sym>&as_of=<iso>  ->  {"value": <float>}
```

Point it at a service with `RunConfig(..., feature_base_url="http://127.0.0.1:8790")`.
`TopByFeature` in `scripts/smoke/_fixtures.py` is a minimal example.

> ⚠️ **No feature service exists yet, and the shape above is an assumption.** It
> has never been checked against a running server. `FeatureAPI` defaults to the
> liveohlc base URL, so an unconfigured `ctx.feature(...)` gets a 404 from the
> *price* API rather than an error saying the service is missing.

## Known caveats (deliberate, not bugs)

- OHLCV is **split/bonus adjusted at source**, since Kite returns adjusted
  historical candles. Dividends are *not* adjusted, so this is a price series,
  not total return. (`<kitedataloader>/SCHEMA.md` still says "no corporate-action
  adjustments"; that wording is stale.)
- Index constituents (`/constituents`) are a **current** snapshot, not
  point-in-time. Don't use them as a backtest universe: that is what
  `btinfra.data.cohorts` is for.
- A few symbols (e.g. COALINDIA, ONGC) carry stray intraday timestamps on some
  *day* bars; `ApiSource` and `LocalParquetSource` normalize day bars to
  midnight.
- Long/short is supported in the accounting, but there is no margin/borrow
  modelling: a 100% target is sized at the decision close and filled at the next
  open, so it arrives as `1 + the overnight gap` and cash funds the rest
  (on the cohort universe, 60-minute, tune phase: −₹1,790 on ₹10L at worst).
  Shorts are never closed out.
  [SANITY_CHECKS.md](SANITY_CHECKS.md) quantifies both.
- `KiteSource` is stubbed and needs wiring to the keychain token before use.

## liveohlc API: desired upgrades

Roughly by impact: batch multi-symbol OHLCV · server-side midnight stamps on day
bars · a coverage endpoint (first/last date without a full fetch) · a compact
bulk transport (Arrow/Parquet/gzip) · point-in-time constituents · server-side
chunking for long intraday pulls. Details are in btinfra's README.
