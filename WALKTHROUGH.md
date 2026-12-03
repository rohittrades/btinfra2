# btinfra — a guided code walkthrough

A **learn-it-from-scratch tour** of the codebase, in elementary steps. Where
[ARCHITECTURE.md](ARCHITECTURE.md) is the flat reference map, this is the
*guided tour*: read it top to bottom, run the little example in each step, and
the whole system assembles in your head one piece at a time.

Every step has a **runnable example** — paste it into
`./venv/bin/python` (the liveohlc API must be up, since that's where data comes
from). The numbers shown are real output.

> **Progress:** Steps 1–9 are written below. Steps 10–11 (Runner, full trace)
> are still to come — see the map.

## The journey

1. [The big picture](#step-1--what-a-backtest-is) — what a backtest *is* ✅
2. [Price data](#step-2--what-price-data-looks-like) — one stock's bars ✅
3. [The `DataSource`](#step-3--the-datasource) — where data comes from ✅
4. [The `Panel`](#step-4--the-panel) — many stocks on one clock ✅
5. [Orders, Fills, Costs, Slippage](#step-5--the-trading-atoms) — the trading atoms ✅
6. [The `Portfolio`](#step-6--the-portfolio) — cash, positions, account value ✅
7. [The `Strategy`](#step-7--the-strategy) — how a decision is made ✅
8. [The `Engine`](#step-8--the-engine) — the loop that ties it together ✅
9. [Metrics](#step-9--the-metrics) — equity curve → CAGR, Sharpe, drawdown ✅
10. **The Runner** — config → a full run *(to come)*
11. **Full trace** — one run through every layer *(to come)*

The one habit that makes the codebase click: every layer has **one job** and
talks to its neighbours through a small, fixed "shape." Keep asking *"what's
this layer's one job, and what shape goes in and out?"*

---

## Step 1 — What a backtest *is*

A backtest is a **flight simulator for a trading strategy**. You have a
recording of history (past prices); you replay it one bar at a time; at each
moment the strategy may only see what it *would have known then*; it trades with
pretend money; you subtract realistic costs and track the account.

> **Replay history bar by bar; let the strategy trade with fake money using only
> past-and-present data; track the account; measure the result.**

From the outside, one run is **input → output**:

```python
import btinfra as bt
from btinfra.strategy import Strategy, register

@register("buy_and_hold")       # this repo ships no strategies, so define one
class BuyAndHold(Strategy):     # buy RELIANCE on the first bar, then hold
    def __init__(self): self.done = False
    def on_bar(self, ctx):
        if self.done or "RELIANCE" not in ctx.tradable(): return None
        self.done = True
        return {"RELIANCE": 1.0}

cfg = bt.RunConfig(name="lesson1", strategy="buy_and_hold",
                   symbols=["RELIANCE"], interval="day",
                   start="2020-01-01", end="2024-12-31", persist=False)
res = bt.run(cfg); print(res.summary())
```
```
total return  : 67.96%      ← ₹10L grew to ~₹16.8L
max drawdown  : -44.17%     ← worst peak-to-trough dip (the COVID crash)
fills         : 1           ← bought once, held
total costs   : 1,187.31    ← charges on that one buy
```

> The run ends on **2024-12-30**, not the 31st: since liveohlc's 2026-08-26
> change, `ApiSource` treats `end` as exclusive, so `end="2024-12-31"` drops that
> day (README, *Known failure*). Read from parquet with `source="local"`, the same
> run includes the 31st and returns 68.62%.

The **`RunConfig`** is just a form describing an experiment (no logic). The
metrics are the report card. Between them, `bt.run()` reads data → aligns it →
replays it bar by bar → tallies the account → measures it. Those arrows are
Steps 2–9.

---

## Step 2 — What price data looks like

Everything starts with price data, and it's always the same shape — the
**canonical bar frame**:

```
               open    high      low    close   volume
datetime
2024-01-01  1290.30  1303.4  1286.60  1295.10  4030540
2024-01-02  1292.50  1307.5  1286.50  1305.85  7448800
2024-01-03  1305.00  1317.0  1288.60  1291.65  9037536
```

- **One row = one bar** (here, one day): open/high/low/close/volume summarise all
  trading in that period. `close` is the number most strategies key off.
- **The index *is* the time** (`datetime`, naive IST) — that's what makes it a
  time series and lets us align stocks later.
- Only **trading days** appear (weekends/holidays are simply absent).
- Rows are **sorted, unique**; `interval` sets the bar size (`day`, `5minute`, …).

This exact shape — `datetime` index + `[open,high,low,close,volume]`, sorted,
unique, those dtypes — is what you get for **any** symbol from **any** source.
That consistency is why everything downstream is swappable. Defined in
[data/base.py](btinfra/data/base.py).

*Data-hygiene reflex:* when a number looks odd, interrogate it three ways —
zoom in (is the bar complete?), zoom out (do peers agree?), contrast (does a
known holiday come back empty?). That reflex caught a real bug (stray `09:15`
day-stamps on COALINDIA/ONGC) and cleared a false alarm (Jan 1 *is* an NSE
trading day).

---

## Step 3 — The `DataSource`

On disk, data isn't a tidy table — it's a folder of files. The `DataSource` is a
**waiter**: you order `(symbol, interval, start, end)`, it brings back the
canonical frame. You never touch the "kitchen."

It splits into two ideas:

- **The contract** ([data/base.py](btinfra/data/base.py)) — a `Protocol`
  declaring what *any* source must offer: `has()` and `get()`. A job description
  with nobody hired yet.
- **The workers** — concrete classes that fulfil it. btinfra's is
  **`ApiSource`** ([data/api.py](btinfra/data/api.py)), which fetches from the
  **liveohlc API** (`http://127.0.0.1:8765`). It's the *sole* OHLCV source —
  **no parquet fallback**; if the API is down, a run fails loudly.

Why the API? It's the one data path shared across the SuperTrader repos, and it
serves things a raw reader can't: whole **indices** (`type=index`),
**equal-weight synthetic indices** (`mode=equalwt`), and **weekly** bars. Same
canonical frame out, so nothing downstream changes.

One wrinkle worth knowing early: since 2026-08-26 the server treats `to_date` as
a **point-in-time cutoff** — a bar comes back only once it has closed. So a day
request ending at midnight stops *before* that day, and a cutoff inside a bar
returns a still-forming **partial** bar (`"partial": true`), which `ApiSource`
drops unless you pass `include_partial=True`. `LocalParquetSource` has not
changed, so the two sources can differ on the final bar of a day window — see
`btinfra/data/api.py` for where that is still unresolved.

```python
from btinfra.data import make_source
src = make_source("api")                       # ApiSource → liveohlc
df  = src.get("RELIANCE", "day", start, end)   # the canonical frame
```

Two kinds of "nothing", handled differently: **no data at all** for a symbol →
raises `DataNotFound` (a mistake you want to hear); **file exists but empty in
range** → returns an empty (typed) frame (normal). Catalog helpers
[universe.py](btinfra/data/universe.py) (`/constituents`) and
[calendar.py](btinfra/data/calendar.py) (`/tradable-days`) go through the API
too. `LocalParquetSource`/`KiteSource` sit behind the same contract for explicit
opt-in.

---

## Step 4 — The `Panel`

One `get()` gives one stock. A cross-sectional strategy ("rank all 50 stocks
today") needs the *whole market at each instant*. The `Panel` pivots the tall
per-stock tables into **wide grids**: rows = a shared timeline, columns =
symbols, one grid per field.

```
panel.closes:
            RELIANCE     TCS    INFY
2024-01-01    1295.1  3811.1  1551.4   ← one row = the whole market that day
2024-01-02    1305.8  3783.2  1534.4
```

- **Master timeline** = the sorted union of every symbol's timestamps — the
  clock the backtest ticks on (still only real trading days).
- **`NaN` = no bar here** (not listed yet / a gap). JIOFIN listed 2023-08-21, so
  its column is blank before then — correctly *un-tradable*.
- **Two views of price:** `panel.closes` (raw, with NaNs) answers *"what can I
  trade now?"*; `panel.closes_ffilled()` (last price carried forward) answers
  *"what is my portfolio worth now?"* — raw for decisions, forward-filled for
  valuation.

Because a Panel is "N columns," a single-name run is just `N=1` and a portfolio
is `N=50` — the engine loop reads a row either way. *That's* why single-name and
cross-sectional are the same engine. See [engine/panel.py](btinfra/engine/panel.py).

---

## Step 5 — The trading atoms

Four tiny pieces turn a *wish to trade* into a *realistic transaction*.

- **`Order`** = intent — a symbol + signed quantity (`+100` buy, `−100` sell).
  Nothing has happened. ([execution/orders.py](btinfra/execution/orders.py))
- **`Fill`** = reality — the same trade with the **price you actually got**, the
  **charges paid**, and a timestamp.

The gap between them is where realism lives:

- **Slippage** ([slippage.py](btinfra/execution/slippage.py)) — the price slips
  against you. `BpsSlippage(5)`: a buy fills ~5 bps higher, a sell lower. A
  *modelling choice*, so it defaults to 0 (opt-in).
- **Costs** ([costs.py](btinfra/execution/costs.py)) — exact Zerodha charges.
  A delivery buy of ₹129,030 breaks down as STT ₹129.03 (0.1%, the big one) +
  stamp ₹19.35 + exch ₹3.83 + GST ₹0.71 + SEBI ₹0.13 = **₹153.06**.

**Delivery vs intraday matters a lot** — the *same* round-trip costs ₹286.76
delivery vs ₹92.68 intraday (delivery STT is 0.1% *both* sides; intraday is
0.025% sell-only + ₹20 brokerage). So `product` must match your holding period.

Kept apart on purpose: **costs = unavoidable law; slippage = a tunable guess.**
This layer is *where backtests stop lying* — a busy strategy pays it every trade
(that's the "cost drag" in the metrics).

---

## Step 6 — The `Portfolio`

The **account ledger**: cash, positions, and the equity curve.
([portfolio/portfolio.py](btinfra/portfolio/portfolio.py))

- **`apply_fill`** moves cash by one rule: `cash -= quantity×price + cost` (buy
  down, sell up, cost always down), then updates the position's shares,
  weighted-average cost, and realised P&L.
- **The key equation:** `equity = cash + Σ(shares × current price)`. Your net
  worth = cash plus marked holdings, re-valued **every bar**.

A worked trade (buy 100 @1290, price rises to 1400, sell):

| Moment | cash | holdings | equity | realised |
|---|--:|--:|--:|--:|
| after buy | 870,847 | 100×1290 | 999,847 | 0 |
| price → 1400 (holding) | 870,847 | 100×1400 | **1,010,847** | 0 |
| after sell @1400 | 1,010,702 | 0 | 1,010,702 | **11,000** |

Two subtleties: (1) equity rose ₹11,000 while **just holding** — that's
mark-to-market (*unrealized* gain); (2) **selling barely moved equity** — the
gain was already there from marking; the sale only converts paper→cash and books
realised P&L. *Realizing a profit ≠ making one.* Net gain (₹10,702) = realised
(₹11,000) − costs (₹298). The equity recorded each bar (`portfolio.record`) *is*
the curve Step 9 measures.

---

## Step 7 — The `Strategy`

The **brain**, with a narrow job: each bar, answer *"what do I want to hold?"* as
a **target book** of weights.

- `{"RELIANCE": 0.5, "TCS": 0.5}` → hold half in each.
- `{}` → hold nothing (go flat).
- `None` → **don't change anything** (hold what I've got).

A non-empty dict is the **complete** book — any symbol you omit gets liquidated.
Weights needn't sum to 1 (leftover = cash; >1 = leverage).

What it may see: a **`BarContext`** exposing only data **≤ the current bar**
(`price`, `tradable`, `history_close`, `equity`, `positions`, `i`, `t`) — the
look-ahead guarantee. ([strategy/base.py](btinfra/strategy/base.py))

Two hooks (an SMA crossover — written out in full in Step 9, since this repo ships no strategies):

```python
def prepare(self, panel):                     # ONCE, vectorized
    fast = panel.closes[self.symbol].rolling(self.fast).mean()
    slow = panel.closes[self.symbol].rolling(self.slow).mean()
    self._long = (fast > slow).to_numpy()

def on_bar(self, ctx):                         # every bar — a cheap lookup
    want = bool(self._long[ctx.i])
    if want == self._prev: return None         # unchanged → hold, emit nothing
    self._prev = want
    return {self.symbol: self.weight} if want else {}
```

`prepare()` vectorizes the indicators once; `on_bar()` just looks up row `i`.
Returning `None` between signal flips is why the system trades ~32 times, not
1243 — **only act on changes** to avoid drowning in costs. The engine turns the
book into orders by simple arithmetic: `target_shares = int(weight × equity ÷
price)`, `order = target − held`. The brain declares *what*; the machinery
handles *how*.

---

## Step 8 — The `Engine`

The heart. One loop walks the timeline; the **order of four steps per bar** is
the most important decision in the codebase. ([engine/engine.py](btinfra/engine/engine.py))

| # | Step | What happens |
|---|---|---|
| 1 | **FILL** | Execute orders decided on bar `i−1`, at bar `i`'s **open** (+slippage, +costs) |
| 2 | **MARK** | Value holdings at bar `i`'s **close**; record equity |
| 3 | **DECIDE** | Strategy sees data **≤ i**, returns a target book |
| 3b | **CLOSE-FILL** | Anything the strategy asks to fill *now*, at bar `i`'s **close** |
| 3c | **EXPLICIT FILL** | Fills the strategy names itself (`pop_fills`), each at its own price within bar `i`'s range; then bar `i` is re-marked |
| 4 | **QUEUE** | Diff target vs holdings → orders held as `pending` for bar `i+1` |

```python
for i in range(len(timeline)):
    self._execute(pending, opens[i], ...)                  # 1 FILL yesterday's
    pending = []
    portfolio.record(t, cash + marked_holdings)            # 2 MARK
    target = strategy.on_bar(ctx)                          # 3 DECIDE (<= i only)
    if strategy.pop_close_fills():                         # 3b same-bar close fill
        self._execute(_build_orders(...), close_row, ...)
    if target is not None: pending = _build_orders(...)    # 4 QUEUE for tomorrow
```

**Step 3b is the one exception to the one-bar delay**, and it is still honest.
A close-based stop ("if this bar closes below X, I'm out") decides *from*
`close[i]`; making it wait for the next open would model a trade nobody would
place. Both the decision and the fill read `close[i]`, so nothing from the
future leaks in. A strategy opts in by stashing intent during `on_bar` and
returning it from `pop_close_fills()`; the base class returns `None`, so
strategies that don't care are unaffected. Both fill sites call the same
`_execute` — they differ only in *which price row* they hand it (opens vs
closes), never in slippage, cost, or accounting.

A real trace (buy-and-hold): **bar 0** decides `{RELIANCE:1.0}` and queues
`buy 772`; **bar 1** fills `+772 @ open`. The `pending` queue is a **one-bar
delay** — the decision cannot touch the market on the bar it was made.

**Why FILL-first is the anti-cheating device:** by filling at the *top* of the
next bar — before that bar's DECIDE — a decision on bar `i`'s close can only
execute at bar `i+1`'s open. Look-ahead is **structurally impossible**, not a
rule to remember. The engine itself is a tiny **conductor**: it computes
nothing, just calls the strategy, cost/slippage models, and portfolio in the
right order. That's why one ~40-line loop handles 1 stock or 50, any strategy,
with no special cases.

---

## Step 9 — The `Metrics`

The **report card**. One job: turn the *shape* the engine recorded (an equity
curve, one point per bar) into a *handful of numbers* you can compare across
strategies. ([metrics/metrics.py](btinfra/metrics/metrics.py))

Shape in: `pd.Series` indexed by time. Shape out: a `PerformanceMetrics`
dataclass. That's the whole layer.

```python
from datetime import datetime
from btinfra.data.api import ApiSource
from btinfra.engine import BacktestEngine, Panel
from btinfra.metrics import compute_metrics
from btinfra.strategy import Strategy

class SMACrossover(Strategy):   # the Step 7 strategy: long while fast SMA > slow SMA
    def __init__(self, symbol="RELIANCE", fast=20, slow=50):
        self.symbol, self.fast, self.slow, self._prev = symbol, fast, slow, False
    def prepare(self, panel):
        close = panel.closes[self.symbol]
        self._long = (close.rolling(self.fast).mean()
                      > close.rolling(self.slow).mean()).to_numpy()
    def on_bar(self, ctx):
        want = bool(self._long[ctx.i])
        if want == self._prev: return None
        self._prev = want
        return {self.symbol: 1.0} if want else {}

panel = Panel.build(ApiSource(), ["RELIANCE"], "day",
                    datetime(2020, 1, 1), datetime(2024, 12, 31))
res = BacktestEngine().run(SMACrossover(fast=20, slow=50), panel, 1_000_000.0)
print(compute_metrics(res).summary())
```

```
period        : 2020-01-01 -> 2024-12-31  (1,243 bars)
total return  : 15.14%      CAGR          : 2.86%
ann vol       : 17.95%      Sharpe        : 0.25       Sortino : 0.19
max drawdown  : -44.89%     Calmar        : 0.06
avg exposure  : 50.02%      ann turnover  : 6.48x
fills         : 32   round-trips: 16   win-rate: 31.25%
total costs   : 39,952.41  (drag 4.00%)
```

The numbers answer four questions:

| Question | Numbers |
|---|---|
| Where did I finish? | total return, CAGR |
| How rough was the ride? | ann vol, max drawdown |
| Was the return worth the risk? | Sharpe, Sortino, Calmar |
| How did I get there? | exposure, turnover, win-rate, cost drag |

**None of it is magic.** Each is a one-liner over the curve:

```
total return  = final/initial - 1        = 1,151,354/1,000,000 - 1 = 15.14%
CAGR          = (final/initial)^(1/yrs) - 1  = 1.1514^(1/5.00) - 1 =  2.86%
max drawdown  = min(equity/equity.cummax() - 1)                    = -44.89%
                 (worst on 2022-12-23: peak 1,602,145 -> 882,955)
```

**The one design decision worth remembering:** risk stats are computed on
**daily** returns, not per-bar. `compute_metrics` resamples the curve with
`eq.resample("1D").last()` before touching std/mean.

Why: annualising multiplies by `sqrt(periods_per_year)`. On day bars that's
`sqrt(252)`. On 60-minute bars there are ~7 bars a day, so per-bar maths would
need `sqrt(252*7)` — use `sqrt(252)` by mistake and Sharpe is wrong by ~2.6x.
Resampling to one point per day first means **the same `sqrt(252)` is correct on
every timeframe**, so an hourly and a daily backtest are directly comparable.
(Drawdown deliberately skips the resample — it's measured on the full bar-level
curve, so it captures intraday pain a daily snapshot would miss.)

**Read the example honestly:** Sharpe 0.25 with a −45% drawdown is a *poor*
result, and 4% cost drag on 15% gross return means friction ate a quarter of it.
That is the layer doing its job — it exists to tell you when something does not
work.


---

## Where we are

Steps 1–9 cover data in, decisions, execution, the loop, and scoring. Still to come:

- **Step 10 — The Runner:** how `RunConfig` wires the whole pipeline and
  persists artifacts ([runner/runner.py](btinfra/runner/runner.py)).
- **Step 11 — Full trace:** one `bt.run(...)` followed through every layer end
  to end.
