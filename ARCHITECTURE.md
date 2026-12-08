# btinfra — logical flow of the code

This document explains **how a backtest actually flows through the code**, so you
can read any module and know where it sits. It's written to be read top to
bottom once, then used as a map.

- [1. The mental model](#1-the-mental-model)
- [2. The pipeline (one run, end to end)](#2-the-pipeline-one-run-end-to-end)
- [3. The heart: the per-bar loop](#3-the-heart-the-per-bar-loop)
- [4. Why it can't look ahead](#4-why-it-cant-look-ahead)
- [5. The data model](#5-the-data-model)
- [6. Module-by-module](#6-module-by-module)
- [7. Writing a new strategy](#7-writing-a-new-strategy)
- [8. Adding a new data source](#8-adding-a-new-data-source)
- [9. Costs & slippage](#9-costs--slippage)
- [10. Reproducibility & artifacts](#10-reproducibility--artifacts)
- [11. Limitations & roadmap](#11-limitations--roadmap)

---

## 1. The mental model

A backtest here is a **loop over a shared clock**. Every symbol's bars are
aligned onto one timeline; at each bar the engine (a) settles trades decided on
the previous bar, (b) marks the portfolio to market, and (c) asks the strategy
what it wants. The strategy answers with a **target book** (weights per symbol);
the engine turns the difference from the current book into orders that fill on
the **next** bar. That "decide now, fill next" ordering is the whole trick that
keeps the simulation honest.

Four ideas carry the entire design:

| Idea | Where it lives | Why it matters |
|---|---|---|
| **One `DataSource` seam** | `data/` | price data from the liveohlc API (stocks/indices/modes); same frame out, so nothing downstream changes |
| **Aligned wide `Panel`** | `engine/panel.py` | single-name (N=1) and cross-sectional (N=50) are literally the same code |
| **Target-book strategies** | `strategy/` | a strategy just says *what to hold*; the engine handles orders/costs/cash |
| **Fill-next-bar loop** | `engine/engine.py` | look-ahead safety by construction |

---

## 2. The pipeline (one run, end to end)

`btinfra.run(config)` is the single entry point. It wires this chain:

```mermaid
flowchart TD
    A["RunConfig<br/>(what to test)"] --> B["resolve symbols<br/>explicit list OR index constituents"]
    B --> C["make_source('api')<br/>ApiSource → liveohlc API"]
    C --> D["Panel.build(...)<br/>align every symbol on one timeline"]
    A --> E["build strategy from registry<br/>strategy/registry.py"]
    D --> F["BacktestEngine.run(strategy, panel, capital)"]
    E --> F
    A --> G["IndianEquityCostModel + BpsSlippage"]
    G --> F
    F --> H["BacktestResult<br/>equity · cash · trades"]
    H --> I["compute_metrics(...)<br/>CAGR, Sharpe, drawdown, turnover"]
    H --> J["persist artifacts<br/>results/&lt;name&gt;_&lt;ts&gt;/"]
    I --> K["RunResult.summary()"]
```

In code (`runner/runner.py`) that's ~10 lines: resolve symbols → `make_source`
→ `Panel.build` → `build_strategy` → `BacktestEngine.run` → `compute_metrics` →
`_persist`. Everything else is the pieces those calls stand on.

---

## 3. The heart: the per-bar loop

`BacktestEngine.run` iterates the master timeline. **The order of the four steps
inside each bar is the most important thing in the codebase:**

```mermaid
flowchart LR
    subgraph bar["for each bar i (time t)"]
      direction TB
      S1["1 · FILL<br/>orders decided at i−1<br/>fill at bar i's OPEN<br/>+ slippage + costs"]
      S2["2 · MARK<br/>value the book at bar i's CLOSE<br/>record equity"]
      S3["3 · DECIDE<br/>strategy.on_bar(ctx)<br/>sees data ≤ i → target book"]
      S4["4 · DIFF<br/>target − current → orders<br/>queued for bar i+1"]
      S1 --> S2 --> S3 --> S4
    end
    S4 -. "pending" .-> S1
```

Walking it:

1. **Fill** — orders the strategy produced on the *previous* bar are executed at
   *this* bar's open. Slippage nudges the price adversely; the cost model charges
   brokerage/taxes. The portfolio's cash and positions update.
2. **Mark-to-market** — value every held position at this bar's close (using a
   forward-filled close so a held name that didn't print a bar still has a
   price). Append `(t, equity, cash)` to the equity curve.
3. **Decide** — hand the strategy a `BarContext` that only exposes data up to and
   including bar `i`. It returns a target book `{symbol: weight}` or `None`
   (hold).
4. **Diff** — convert the target book into share-delta orders vs. the current
   positions. These become the *pending* orders for the next bar's step 1.

Because fills happen at the **top** of the next bar (before that bar's strategy
call), a decision made on bar `i`'s close cannot execute before bar `i+1`'s open.

**Same-bar fills** are the two deliberate exceptions, both between DECIDE and DIFF:

- **3b · close fills.** `pop_close_fills()` returns weights to fill at bar `i`'s
  close, or at a level named by `pop_close_fill_prices()`. This is for a
  close-based exit.
- **3c · explicit fills.** `pop_fills()` returns `FillRequest(symbol, quantity,
  price, tag)`s, each filled at its own price, which must lie within bar `i`'s
  low–high range or the engine raises. This is for a strategy that keeps its own
  lots, each with a resting stop and target (see `strategies/tp_zone_long`).

Both go through the same slippage, cost and accounting path. When either filled
anything, bar `i`'s equity/cash row is **re-marked** at the same close, so the
curve shows the bar's own fills rather than catching up a bar later.

---

## 4. Why it can't look ahead

Look-ahead bias — using information you couldn't have had yet — is the most
common way a backtest lies. Two guarantees prevent it:

- **The `BarContext` only exposes `≤ i`.** `history_close(sym)` slices
  `panel.closes.iloc[:i+1]`; `price(sym)` is bar `i`'s close. A strategy
  physically cannot read bar `i+1`.
- **Fills are one bar late.** Even the bar you decided on is untradeable at its
  own close — you fill at the *next* open. Vectorized indicators computed in
  `prepare()` (e.g. `rolling(50).mean()`, `pct_change(126)`) are only ever
  *read* at row `i`, so they inherit the same safety.

The default fill timing is **next-bar-open**. (Configurable later to
same-bar-close + slippage for lower-frequency systems.)

---

## 5. The data model

### Canonical bar frame (what a `DataSource` returns)

`DataSource.get(symbol, interval, start, end)` → a DataFrame with:
- index `datetime` — naive IST, ascending, unique;
- columns `open, high, low, close` (float64), `volume` (int64);
- inclusive on both bounds; an empty range yields an empty *typed* frame.

This is the same contract as `<kitedataloader>/SCHEMA.md`, so `LocalParquetSource`
and `KiteSource` are interchangeable.

### The aligned `Panel` (what the engine iterates)

`Panel.build` loads each symbol and pivots to **wide** frames — rows are the
sorted union of all timestamps (the *master timeline*), columns are symbols:

```
Panel.opens / highs / lows / closes / volumes   →  T × N DataFrames
```

A cell is `NaN` where a symbol had no bar at that time (not yet listed, a gap).
This one structure serves everything:

- the **event loop** reads row `i` across all symbols;
- **mark-to-market** uses `closes_ffilled()` so held names always have a price;
- **cross-sectional strategies** treat a whole row as the universe snapshot.

This is why single-name and portfolio backtests are the same engine: a
single-name run is just `N = 1` columns.

---

## 6. Module-by-module

Read in dependency order (each layer only knows about the ones above it):

| Layer | Files | Responsibility | Key types |
|---|---|---|---|
| **config** | `config.py` | paths to the shared store, intervals, constants | — |
| **data** | `data/base.py` | the `DataSource` protocol + **the** canonical-frame normaliser | `DataSource`, `canonical_frame`, `DataNotFound` |
| | `data/http.py` | shared GET-json-with-retries for both local services (liveohlc, feature) | `get_json` |
| | `data/api.py` | **the OHLCV source** — liveohlc API (stocks/indices/modes, caching) | `ApiSource` |
| | `data/local.py` | direct parquet read (opt-in only; no auto-fallback) | `LocalParquetSource` |
| | `data/kite.py` | live Kite fetch (future; lazy deps) | `KiteSource` |
| | `data/factory.py` | `"api"`(default)/`"local"`/`"kite"` → a source | `make_source` |
| | `data/calendar.py` | NSE trading-day calendar (API `/tradable-days`) | `trading_days`, `is_trading_day` |
| | `data/universe.py` | index → constituents (API `/constituents`) | `constituents` |
| | `data/features.py` | external as-of feature API (`ctx.feature` reads it per bar) | `FeatureAPI` |
| **execution** | `execution/orders.py` | trade intent, explicit same-bar fill, realised trade | `Order`, `FillRequest`, `Fill` |
| | `execution/costs.py` | Zerodha Indian-equity charges | `IndianEquityCostModel`, `ZeroCostModel` |
| | `execution/slippage.py` | adverse fill adjustment | `BpsSlippage` |
| **portfolio** | `portfolio/portfolio.py` | cash, positions, equity curve, realised P&L | `Portfolio`, `Position` |
| **engine** | `engine/panel.py` | align symbols into wide frames | `Panel` |
| | `engine/engine.py` | the per-bar loop + order building | `BacktestEngine` |
| | `engine/result.py` | equity/cash/trades bundle | `BacktestResult` |
| **strategy** | `strategy/base.py` | base class + look-ahead-safe context | `Strategy`, `BarContext` |
| | `strategy/registry.py` | name → class (for config-driven runs) | `register`, `build` |
| **metrics** | `metrics/metrics.py` | scores the **equity curve** (Sharpe, drawdown, CAGR) | `compute_metrics`, `PerformanceMetrics` |
| | `metrics/report.py` | optional quantstats tearsheet | `html_tearsheet` |
| | `metrics/trades.py` | scores a strategy's own trade log, in R | `trade_metrics`, `trade_breakdown` |
| **runner** | `runner/config.py` | the serializable run description | `RunConfig` |
| | `runner/runner.py` | wire the pipeline + persist | `run`, `RunResult` |
| | `runner/sweep.py` | grid over `strategy_params` | `sweep` |

---

## 7. Writing a new strategy

A strategy answers one question each bar: *what do I want to hold?* Subclass
`Strategy`, optionally precompute in `prepare()`, and return a **target book**
from `on_bar()`:

```python
from btinfra.strategy import Strategy, register

@register("my_strategy")                 # makes it usable from RunConfig
class MyStrategy(Strategy):
    def __init__(self, lookback: int = 20):
        self.lookback = lookback

    def prepare(self, panel):            # vectorized, once, over the whole panel
        self.signal = panel.closes.pct_change(self.lookback)   # T × N, look-ahead-safe

    def on_bar(self, ctx):               # called every bar; sees only data ≤ ctx.i
        row = self.signal.iloc[ctx.i].dropna()
        row = row[[s for s in row.index if s in set(ctx.tradable())]]
        if row.empty:
            return None                  # None = hold current book unchanged
        winners = row.nlargest(5).index
        return {s: 1.0 / len(winners) for s in winners}   # full target book
```

Rules of the return value:
- a **dict** is the *complete* desired book — any held symbol **absent** from it
  is liquidated (targeted to 0);
- **`None`** means hold everything unchanged (emit no orders) — use it to avoid
  churn between rebalances;
- weights need not sum to 1 (leftover stays in cash; `>1` implies leverage).

Then run it: `bt.run(bt.RunConfig(name="x", strategy="my_strategy",
strategy_params={"lookback": 40}, universe="nifty50", ...))`.

> **Two tiers.** The above is the *declarative* target-weight tier (great for
> allocation and cross-sectional rebalancing). The *imperative* tier is the
> same class, used the other way: `on_bar` returns `None` and the strategy hands
> the engine explicit fills from `pop_fills()` (entries, stops, targets, each at
> its own price, tagged with a lot id), then returns its own trade log from
> `finalize(result)`. `strategies/tp_zone_long` is the worked example, and
> `btinfra.metrics.trade_metrics` scores such a log in R.

> **External features.** If a strategy needs a non-price input, read it per bar
> with `ctx.feature(name)` — a Series over this bar's tradable names, fetched from
> the feature API (`data/features.py`) *as of the current bar*, so it's
> look-ahead-safe by construction. Set `feature_base_url` on the `RunConfig`; see
> `TopByFeature` in `scripts/smoke/_fixtures.py` for a minimal worked example.
> **No such service exists yet** (checked 2026-09-06 — every running SuperTrader
> API 404s on `/feature`), and the endpoint shape in `data/features.py` is still
> an assumption, so an unconfigured `ctx.feature(...)` 404s against liveohlc.

---

## 8. Data source — the liveohlc API (and the seam)

btinfra fetches **all** OHLCV from the **liveohlc API** via `ApiSource`
(`data/api.py`). It's the sole source — **no parquet fallback** — so if the API
is down, a run fails loudly rather than silently reading files. It addresses:

- **stocks** — `instrument_type="stock"`, symbol = a tradingsymbol (RELIANCE);
- **indices** — `instrument_type="index"`, symbol = a registry name (NIFTY50),
  with `mode="default"` (official) or `mode="equalwt"` (equal-weight synthetic,
  optional `exclude=[…]`).

It caches responses process-wide (keyed by the full request) so a parameter
sweep over the same universe/dates reuses one fetch, and it normalizes stray
day-bar timestamps to midnight (an upstream bug — see §11).

Adding *any* source is still a one-class change: implement two methods returning
the [canonical frame](#5-the-data-model) and register it in the factory:

```python
class MySource:                          # structurally a DataSource
    def has(self, symbol, interval) -> bool: ...
    def get(self, symbol, interval, start, end) -> pd.DataFrame: ...
```

Nothing else changes — `Panel.build`, the engine, strategies, and metrics all
work through the seam. `LocalParquetSource` (direct parquet) and `KiteSource`
(future live) already sit behind it for explicit opt-in.

---

## 9. Costs & slippage

Kept separate on purpose: **costs** are unavoidable (brokerage + taxes),
**slippage** is a modelling choice (market impact / spread).

`IndianEquityCostModel` charges per fill leg, with delivery (CNC) and intraday
(MIS) variants:

| Component | Delivery | Intraday |
|---|---|---|
| Brokerage | ₹0 | min(0.03%, ₹20)/order |
| STT | 0.1% both sides | 0.025% sell only |
| Exchange txn (NSE) | 0.00297% | 0.00297% |
| SEBI | ₹10/crore | ₹10/crore |
| GST | 18% of (brokerage+txn+SEBI) | same |
| Stamp duty | 0.015% buy | 0.003% buy |

`.breakdown(side, qty, price)` returns the itemised charges (used in the engine
smoke test to verify to the paisa). `BpsSlippage(bps)` moves the fill `bps`
against you; default `0`, so the baseline is honest and friction is opt-in.

Watch the **cost drag** line in the metrics: a high-turnover system can look
great gross and mediocre net — that gap is the whole reason this layer exists.

---

## 10. Reproducibility & artifacts

A run is fully described by its `RunConfig` (universe, interval, dates,
strategy + params, cost product, slippage, capital). `run()` writes, under
`results/<name>_<timestamp>/`:

```
config.json     the exact RunConfig (re-run from this alone)
metrics.json    all headline stats
equity.parquet  the equity curve (T rows)
cash.parquet    the cash curve
trades.parquet  every fill: t, symbol, qty, side, price, cost, value, realized_pnl, tag
<key>.parquet   each frame the strategy's finalize() returned (e.g. lots, signals)
```

`scripts/run_backtest.py CONFIG` runs a JSON config and adds `report.txt` and
`trade_metrics.json` beside these.

`sweep(base, {"lookback": [...], "top_k": [...]})` reuses `run()` per grid point
and returns a tidy DataFrame of params × headline metrics — each point is a
full, honest backtest, not a shortcut.

---

## 11. Limitations & roadmap

Deliberate v1 simplifications (documented, not bugs):

- **Hard dependency on the liveohlc API** — no parquet fallback (by design); a
  run needs the server up. Per-symbol HTTP round-trips also make big
  cross-sectional/intraday pulls slower than direct file reads (mitigated by the
  response cache).
- **Strategies live outside the engine** — `btinfra/strategy/` is the base class
  and registry only; the repo's strategies are in the top-level `strategies/`
  package (one so far, `tp_zone_long`). The accounting supports shorts, but the
  smoke tests only exercise long books.
- **No margin/borrow** — cash goes negative to fund a gap-up fill. Shares are
  sized at the decision close and bought at the next open, so the target weight
  arrives multiplied by the overnight gap (on the cohort universe, 60-minute,
  tune phase: 7 of 67 buy-and-holds went over 100% invested, worst cash −₹1,790
  on ₹10L). A short has no margin call either: 23 of 67 shorts end below zero
  equity and keep trading. See [SANITY_CHECKS.md](SANITY_CHECKS.md).
- **Point-in-time universe lives in `data/cohorts.py`, not the API** — the API's
  constituent lists are a current snapshot; backtests take their universe from
  the cohorts file and gate entries to membership (`scripts/universe_gate.py`).
- **Round-trip stats are per-closing-fill**, not FIFO trade pairing. A strategy
  that keeps its own trade log (via `finalize`) gets exact per-trade stats from
  `trade_metrics` instead.

**Wishlist for the liveohlc API itself** (batch multi-symbol fetch, server-side
day-stamp normalization, a coverage endpoint, a compact bulk transport,
point-in-time constituents, range chunking) is tracked in
[README.md](README.md#liveohlc-api--desired-upgrades-for-btinfra).

Roadmap: Kite live wiring (the `KiteSource` stub + a token) · point-in-time
constituents · richer position sizing. (Intra-bar stop fills and lot-level
trades now exist, through explicit fills.)
```
