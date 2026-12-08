"""
Engine sanity checks on the point-in-time Nifty 50 cohort universe.

    ./venv/bin/python scripts/sanity_checks.py                  # all three
    ./venv/bin/python scripts/sanity_checks.py --checks 1,2
    ./venv/bin/python scripts/sanity_checks.py --source api     # needs liveohlc up

These are not smoke tests of a code path: they ask whether the engine's numbers
are *the market's numbers*, across every stock in the sample, and whether a
strategy's result can be read against anything. Three questions, and what a
failure would mean:

  1. BUY AND HOLD == BENCHMARK. Hold one stock for its whole eligible window.
     The equity curve must be, to the paisa, `leftover cash + shares × close`,
     and the account return must equal the stock's own return scaled by the
     invested fraction -- an exact identity, not a tolerance. Only three things
     may separate the engine from the benchmark, and each is asserted on its
     own: entry at the NEXT bar's open (never the decision close), whole
     shares (the uninvested remainder), and one buy leg of charges. Anything
     else means the engine is inventing or losing money.

  2. SELL AND HOLD == MINUS THE BENCHMARK. The mirror, short from bar 1. Same
     identity with the sign flipped. This is where an asymmetry in order sizing
     shows up: `int(w * equity // px)` floors toward minus infinity, so a -100%
     target overshoots 100% of equity by up to one share, where a +100% target
     undershoots. Reported per stock, not averaged away.

  3. RANDOM ENTRIES REPRODUCE THE POOL. Draw N random (stock, bar) pairs inside
     each stock's membership SPELLS -- the years it was actually in the Nifty
     50, which is a set of windows and not one -- hold a fixed number of bars,
     exit at the close. The null a strategy is read against has to come from the
     same universe the strategy could trade, or it is another market's null.
     Exits are not gated, matching the strategy: a lot opened on the last
     eligible bar runs its course. A random entry is a uniform sample from the pool of all forward
     returns of that length, so the trades' mean gross return must land on the
     pool's own mean within sampling error. An off-by-one bar, a look-ahead, or
     a fill at the wrong price would bias it. The same run also checks that
     money is conserved (sum of trade P&L == equity change), that a seed is
     reproducible, that cutting the run early changes nothing before the cut,
     and that no entry happens outside a stock's membership spells.

Check 3 doubles as the null a strategy must beat: random entries in a rising
market make money, so "positive" is not evidence of anything. The distribution
printed here is what an edge has to clear.

Source: the parquet store by default, so a sanity check never depends on a
server being up. `--source api` runs the same checks through liveohlc.

Timeline: `--phase tune` (2015-2022) / `holdout` (2023 on) / `all` (the
default), from `btinfra.config.PHASES`. These checks fit nothing, so running
them over the holdout spends none of it -- but the random-entry NULL is a
property of the period it was measured on, so compare a strategy against the
null of the same phase, never a tuning-period null against a holdout result.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "scripts" / "smoke"))

from btinfra.config import PHASES, phase_window  # noqa: E402
from btinfra.data import DataNotFound, cohorts, make_source  # noqa: E402
from btinfra.engine import BacktestEngine, Panel  # noqa: E402
from btinfra.execution import (  # noqa: E402
    BpsSlippage, FillRequest, IndianEquityCostModel, ZeroCostModel,
)
from btinfra.strategy import BarContext, Strategy  # noqa: E402

from _fixtures import BuyAndHold  # noqa: E402

#: One stock's membership as (first bar, last bar) index pairs on a panel.
Spells = tuple[tuple[int, int], ...]

CAPITAL = 1_000_000.0
PAISA = 0.01  # the unit an assertion on rupees is allowed to miss by
FAILURES: list[str] = []


def hr(title: str) -> None:
    print(f"\n{'=' * 4} {title} {'=' * 4}")


def ok(cond: bool, msg: str) -> bool:
    """Record and print one assertion. Never raises: every stock is checked, and
    the script exits non-zero at the end if anything failed."""
    print(f"  {'✓' if cond else '✗ FAIL'} {msg}")
    if not cond:
        FAILURES.append(msg)
    return cond


def rel(a: float, b: float) -> float:
    return abs(a - b) / max(1.0, abs(a), abs(b))


# ==========================================================================
# Checks 1 and 2 — hold one stock, compare with its own price series
# ==========================================================================

def hold_one(src, member, weight: float, interval: str, start, end) -> dict | None:
    """Run buy-and-hold (weight>0) or sell-and-hold (weight<0) on one stock over
    its eligible window and measure the engine against the price series.

    The window is the outer bound of membership, so for a stock that left the
    index and came back (VEDL) the hold spans the gap. That is deliberate: this
    check is an engine identity -- equity == cash + shares x close -- and needs
    one unbroken hold to test. The `spells` column says when a stock has more
    than one; the strategy's own universe gate is what honours them.
    """
    sym = member.tradingsymbol
    lo, hi = member.window(floor=start, ceil=end)
    if lo >= hi:
        return None  # eligible window falls outside this phase
    try:
        panel = Panel.build(src, [sym], interval, lo.to_pydatetime(), hi.to_pydatetime())
    except (ValueError, DataNotFound):
        return None  # no bars in this window (a stock eligible on its last day)
    if panel.n_bars < 3:
        return None

    closes = panel.closes_ffilled()[sym]
    opens = panel.opens[sym]
    close0, open1 = float(closes.iloc[0]), float(opens.iloc[1])
    last = float(closes.iloc[-1])

    eng = BacktestEngine(cost_model=ZeroCostModel(), slippage=BpsSlippage(0.0))
    res = eng.run(BuyAndHold(sym, weight), panel, CAPITAL)

    # What the engine should have done, worked out independently.
    shares = int((weight * CAPITAL) // close0)
    cash_after = CAPITAL - shares * open1
    replica = cash_after + shares * closes
    eq = res.equity

    bench_return = last / open1 - 1.0
    exposure = shares * open1 / CAPITAL  # signed; |exposure| is gross
    engine_return = float(eq.iloc[-1]) / CAPITAL - 1.0

    # Costed run: the only difference may be one leg of charges.
    cost_model = IndianEquityCostModel.delivery()
    res_c = BacktestEngine(cost_model=cost_model, slippage=BpsSlippage(0.0)).run(
        BuyAndHold(sym, weight), panel, CAPITAL
    )
    charge = cost_model.charge("buy" if weight > 0 else "sell", abs(shares), open1)
    gap = float(eq.iloc[-1]) - float(res_c.equity.iloc[-1])

    # Drawdown of the held position vs the stock's own, post-entry.
    eq1, px1 = eq.iloc[1:], closes.iloc[1:]
    dd_eng = float((eq1 / eq1.cummax() - 1.0).min())
    dd_px = float((px1 / px1.cummax() - 1.0).min())

    trades = res.trades
    return {
        "symbol": member.symbol,
        "tradingsymbol": sym,
        "cohorts": len(member.cohort_years),
        "spells": len(member.merged_spans),
        "from": str(lo.date()),
        "to": str(hi.date()),
        "n_bars": panel.n_bars,
        "shares": shares,
        "exposure": exposure,
        "bench_return": bench_return,
        "engine_return": engine_return,
        # the three exact identities
        "curve_err": float((eq.iloc[1:] - replica.iloc[1:]).abs().max()),
        "identity_err": abs(engine_return - exposure * bench_return),
        "cost_err": abs(gap - charge),
        "reported_cost_err": abs(float(res_c.trades["cost"].sum()) - charge),
        # one fill, at the next bar's open
        "n_fills": 0 if trades.empty else len(trades),
        "fill_px_err": 0.0 if trades.empty else abs(float(trades["price"].iloc[0]) - open1),
        "fill_qty_err": 0 if trades.empty else abs(int(trades["quantity"].iloc[0]) - shares),
        "fill_bar_1": bool(not trades.empty and trades["t"].iloc[0] == panel.timeline[1]),
        # human-readable
        # the benchmark measured from the DECISION close, which the engine
        # cannot trade at: the difference is the entry gap, not a modelling error
        "bench_return_c0": last / close0 - 1.0,
        "track_bps": (engine_return - (last / close0 - 1.0)) * 10_000,
        "gap_bps": (open1 / close0 - 1.0) * 10_000,
        "exposure_excess_bps": (abs(exposure) - 1.0) * 10_000,
        "cash_after": cash_after,
        "min_cash": float(res.cash.min()),
        "charge_bps": charge / CAPITAL * 10_000,
        "dd_engine": dd_eng,
        "dd_bench": dd_px,
    }


def check_hold(src, members, weight: float, interval: str, start, end) -> pd.DataFrame:
    rows = [hold_one(src, m, weight, interval, start, end) for m in members]
    df = pd.DataFrame([r for r in rows if r is not None])
    n = len(df)
    thin = len(members) - n
    print(f"  {n} stocks held {'long' if weight > 0 else 'short'}, "
          f"{int(df.n_bars.sum()):,} bars in all"
          + (f"  ({thin} skipped: under 3 bars inside this phase)" if thin else ""))

    ok(bool((df.n_fills == 1).all()), "exactly one fill per stock")
    ok(float(df.fill_px_err.max()) <= PAISA,
       f"every fill at the NEXT bar's open (worst miss ₹{df.fill_px_err.max():.4f})")
    ok(int(df.fill_qty_err.max()) == 0, "every fill size == floor(weight x capital / close[0])")
    ok(bool(df.fill_bar_1.all()), "no fill before bar 1 (nothing executes on the decision bar)")
    ok(float(df.curve_err.max()) <= PAISA,
       f"equity == cash + shares x close on every bar (worst ₹{df.curve_err.max():.4f})")
    ok(float(df.identity_err.max()) <= 1e-12,
       f"return == exposure x benchmark return, exactly (worst {df.identity_err.max():.2e})")
    ok(float(df.cost_err.max()) <= PAISA,
       f"costed run differs by exactly one leg of charges (worst ₹{df.cost_err.max():.4f})")
    ok(float(df.reported_cost_err.max()) <= PAISA,
       f"reported costs == cost model's charge (worst ₹{df.reported_cost_err.max():.4f})")

    # Exposure is decided by the ONE bar between the decision and the fill:
    # shares are sized at close[0] and filled at open[1], so a 100% target comes
    # out as (1 + the overnight gap). Whole-share rounding then moves it by less
    # than one share -- but in OPPOSITE directions by side, because
    # `int(w * equity // px)` floors toward minus infinity: a long undershoots,
    # a short overshoots. Asserted as a one-share band, with the sign.
    geared = 1.0 + df.gap_bps / 10_000  # what a frictionless whole-number fill would give
    share_frac = (df.exposure.abs() / df.shares.abs()).replace([np.inf, -np.inf], np.nan)
    excess = df.exposure.abs() - geared
    if weight > 0:
        ok(bool(((excess <= 1e-9) & (excess >= -share_frac - 1e-9)).all()),
           f"long exposure == the entry gap, shaved by under one share "
           f"(excess in [{excess.min():.2e}, {excess.max():.2e}])")
    else:
        ok(bool(((excess >= -1e-9) & (excess <= share_frac + 1e-9)).all()),
           f"short exposure == the entry gap, PADDED by under one share "
           f"(excess in [{excess.min():.2e}, {excess.max():.2e}])")

    if weight > 0:
        # Equity is affine and increasing in the price, so leftover cash decides
        # the drawdown's direction: cash cushions the fall, borrowed cash levers it.
        cushioned, levered = df[df.cash_after >= 0], df[df.cash_after < 0]
        if len(cushioned):
            ok(bool((cushioned.dd_engine >= cushioned.dd_bench - 1e-9).all()),
               f"with cash left over ({len(cushioned)} stocks), drawdown is never deeper "
               "than the stock's own")
        if len(levered):
            ok(bool((levered.dd_engine <= levered.dd_bench + 1e-9).all()),
               f"with cash borrowed to fill ({len(levered)} stocks), drawdown is never "
               "shallower than the stock's own")
        over = df[df.exposure > 1.0]
        print(f"    the fill is one bar late: entry gap median {df.gap_bps.median():+.1f} bps, "
              f"worst {df.gap_bps.max():+.1f} bps")
        modal = df["from"].value_counts()
        print(f"    -> {len(over)}/{n} stocks end up over 100% invested; worst cash "
              f"₹{df.min_cash.min():,.0f} (no margin model). {int(modal.iloc[0])} of the {n} "
              f"share one entry date ({modal.index[0]}), so the count is a handful of gaps "
              "rather than a tendency -- the mechanism is the point")
        print(f"    vs the benchmark measured from the decision close: median "
              f"{df.track_bps.median():+.1f} bps, worst {df.track_bps.abs().max():,.0f} bps "
              "-- the entry gap compounded, not a modelling error")
        print(f"    delivery charges on the single buy: median {df.charge_bps.median():.2f} bps")
    else:
        # A short's equity falls as the price rises, so there is nothing to
        # compare with the stock's own drawdown; the curve identity above
        # already pins it. What is worth reporting is ruin: no margin model
        # means a short held through a multi-bagger just goes on losing.
        ruined = df[df.engine_return <= -1.0]
        print(f"    short exposure: {len(df[df.exposure.abs() > 1.0])}/{n} stocks overshoot "
              f"100% of equity (max {df.exposure.abs().max():.6f}) -- the floor-toward-minus-"
              "infinity asymmetry, up to one share")
        print(f"    no margin model: {len(ruined)}/{n} shorts end below zero equity "
              f"(worst {df.engine_return.min() * 100:,.0f}%) and keep running; a real account "
              "would have been closed out")
    return df


def check_mirror(longs: pd.DataFrame, shorts: pd.DataFrame) -> None:
    """Long and short of the same stock must be exact mirrors once each is
    divided by its own exposure, which differs by the rounding above."""
    j = longs.merge(shorts, on="tradingsymbol", suffixes=("_l", "_s"))
    unit_l = j.engine_return_l / j.exposure_l
    unit_s = j.engine_return_s / j.exposure_s
    err = (unit_l - unit_s).abs().max()
    ok(float(err) <= 1e-9,
       f"per-unit-exposure return is identical long and short (worst {err:.2e})")
    raw = (j.engine_return_l + j.engine_return_s).abs().max()
    print(f"    long + short returns sum to {raw:.6f} at worst -- not zero, because "
          "the short side carries slightly more exposure")


# ==========================================================================
# Check 3 — random entries
# ==========================================================================

@dataclass
class _Lot:
    tag: str
    symbol: str
    entry_i: int
    exit_after: int
    shares: int
    entry_px: float
    entry_ts: pd.Timestamp
    exit_i: int | None = None
    exit_px: float | None = None
    exit_ts: pd.Timestamp | None = None


class RandomEntries(Strategy):
    """The null: fixed-notional long entries at random (stock, bar) pairs inside
    each stock's eligible window, each exited `hold_bars` traded bars later at
    that bar's close. No signal, no stop, no selection -- whatever this earns is
    what the market handed out for being in it.

    Entries and exits are explicit fills at a bar's own close, so they are
    look-ahead-safe by construction and go through the engine's normal
    slippage/cost path. `windows` maps symbol -> the (first bar, last bar) index
    pairs of its membership spells: a stock cannot be entered outside them,
    which is what keeps the point-in-time universe honest. An exit may land past
    a spell's end, as a strategy's lot may.
    """

    def __init__(
        self,
        windows: dict[str, Spells],
        seed: int = 0,
        n_entries: int = 200,
        hold_bars: int = 20,
        notional_frac: float = 0.05,
        max_concurrent: int = 10_000,
        schedule: dict[int, list[str]] | None = None,
    ) -> None:
        self.windows = windows
        # A pre-drawn schedule (bar index -> symbols). Given one, prepare() draws
        # nothing: the candidate pool depends on how long the panel is, so a run
        # on a TRUNCATED panel must be handed the full run's schedule or it is a
        # different experiment, not the same one cut short.
        self.schedule = schedule
        self.seed = seed
        self.n_entries = n_entries
        self.hold_bars = hold_bars
        self.notional_frac = notional_frac
        self.max_concurrent = max_concurrent
        self.skipped: list[tuple[str, int, str]] = []
        self.pool_size = 0
        self._lots: list[_Lot] = []
        self._open: list[_Lot] = []
        self._now: list[FillRequest] = []
        self._sched: dict[int, list[str]] = {}

    # -- setup -------------------------------------------------------------
    def prepare(self, panel) -> None:
        raw = panel.closes.to_numpy()
        self._raw = raw
        self._col = {s: j for j, s in enumerate(panel.symbols)}
        self._ts = panel.timeline
        self._n = len(panel.timeline)
        # Each symbol's last bar that actually traded: a lot on a stock that
        # stops trading must be closed there, not at the run's last bar.
        self._last_traded = {
            s: int(np.max(np.flatnonzero(np.isfinite(raw[:, j]))))
            for s, j in self._col.items() if np.isfinite(raw[:, j]).any()
        }

        if self.schedule is not None:
            self._sched = {i: list(v) for i, v in self.schedule.items()}
            return

        pool_sym: list[np.ndarray] = []
        pool_bar: list[np.ndarray] = []
        names: list[str] = []
        for s, spells in self.windows.items():
            j = self._col.get(s)
            if j is None:
                continue
            picks = entry_candidates(raw[:, j], spells, self.hold_bars)
            if picks.size:
                pool_sym.append(np.full(picks.size, len(names)))
                pool_bar.append(picks)
                names.append(s)
        if not pool_bar:
            raise ValueError("no eligible (stock, bar) pairs to draw from")
        sym_ix = np.concatenate(pool_sym)
        bar_ix = np.concatenate(pool_bar)
        self.pool_size = int(bar_ix.size)

        rng = np.random.default_rng(self.seed)
        take = min(self.n_entries, self.pool_size)
        chosen = rng.choice(self.pool_size, size=take, replace=False)
        for k in np.sort(chosen):
            self._sched.setdefault(int(bar_ix[k]), []).append(names[int(sym_ix[k])])

    # -- per bar -----------------------------------------------------------
    def on_bar(self, ctx: BarContext) -> None:
        self._now = []
        i = ctx.i

        # exits first, so a closing lot frees a slot on the same bar
        for lot in list(self._open):
            j = self._col[lot.symbol]
            if not np.isfinite(self._raw[i, j]):
                continue  # the stock didn't trade: nothing to fill against
            due = i >= lot.entry_i + lot.exit_after
            last_chance = i >= self._last_traded.get(lot.symbol, self._n - 1)
            if due or last_chance:
                px = float(self._raw[i, j])
                self._now.append(FillRequest(lot.symbol, -lot.shares, px, lot.tag))
                lot.exit_i, lot.exit_px, lot.exit_ts = i, px, ctx.t
                self._open.remove(lot)

        for sym in self._sched.get(i, []):
            if len(self._open) >= self.max_concurrent:
                self.skipped.append((sym, i, "concurrency cap"))
                continue
            px = float(self._raw[i, self._col[sym]])
            shares = int(self.notional_frac * ctx.equity // px)
            if shares < 1:
                self.skipped.append((sym, i, "under one share"))
                continue
            tag = f"r{len(self._lots)}"
            lot = _Lot(tag, sym, i, self.hold_bars, shares, px, ctx.t)
            self._lots.append(lot)
            self._open.append(lot)
            self._now.append(FillRequest(sym, shares, px, tag))

    def pop_fills(self) -> list[FillRequest] | None:
        out, self._now = self._now, []
        return out or None

    # -- output ------------------------------------------------------------
    def finalize(self, result) -> dict[str, pd.DataFrame]:
        if not self._lots:
            return {}
        log = pd.DataFrame([{
            "tag": l.tag, "symbol": l.symbol,
            "entry_i": l.entry_i, "entry_ts": l.entry_ts, "entry_px": l.entry_px,
            "exit_i": l.exit_i, "exit_ts": l.exit_ts, "exit_px": l.exit_px,
            "shares": l.shares, "bars_held": None if l.exit_i is None else l.exit_i - l.entry_i,
        } for l in self._lots])
        costs = (result.trades.groupby("tag")["cost"].sum()
                 if not result.trades.empty else pd.Series(dtype=float))
        log["costs"] = log["tag"].map(costs).fillna(0.0)
        log["notional"] = log.shares * log.entry_px
        log["pnl_gross"] = log.shares * (log.exit_px - log.entry_px)
        log["pnl_net"] = log.pnl_gross - log.costs
        log["ret_gross"] = log.pnl_gross / log.notional
        log["ret_net"] = log.pnl_net / log.notional
        return {"random_lots": log}


def entry_candidates(closes: np.ndarray, spells: Spells, hold: int) -> np.ndarray:
    """Bar indices a lot may be ENTERED on, for one stock's column of closes.

    Three conditions: inside a membership spell, the stock traded that bar, and
    a later bar exists to exit at `hold` bars on. The room to hold is measured
    on the panel, not on the spell, because membership gates entries only — a
    lot opened on the last eligible bar runs its course.

    Both the draw and the reference pool call this, so "the trades sample the
    pool" holds by construction rather than by two code paths agreeing.

    "Traded" means a **positive** close, not merely a finite one. Kite's
    intraday history serves runs of `0.00` for sessions it has no data for, and
    `np.isfinite(0.0)` is True, so this function used to offer those bars as
    entries: check 3 then printed `mean +nan%` for the forward-return pool and
    died with `ZeroDivisionError` sizing a lot against a ₹0.00 price. The store
    is repaired upstream (kitedataloader's `kdl/defects.py`) and btinfra's
    `canonical_frame()` drops such bars on load, so this is the third of three
    guards rather than the only one.
    """
    finite = np.flatnonzero(np.isfinite(closes) & (closes > 0))
    if not finite.size:
        return np.array([], dtype=int)
    inside = np.zeros(closes.size, dtype=bool)
    for lo, hi in spells:
        inside[lo:hi + 1] = True
    starts = finite[inside[finite]]
    # Exit at the next bar that traded at or after start+hold, exactly as a lot
    # does. `finite` is sorted, so searchsorted finds each one at once.
    pos = np.searchsorted(finite, starts + hold, side="left")
    return starts[pos < finite.size]


def pool_forward_returns(panel: Panel, windows: dict[str, Spells],
                         hold: int) -> np.ndarray:
    """Every close-to-close `hold`-bar return a random entry could have drawn —
    the population it samples from. Computed straight from the panel, with no
    engine involved, so it is an independent reference."""
    raw = panel.closes.to_numpy()
    col = {s: j for j, s in enumerate(panel.symbols)}
    out: list[np.ndarray] = []
    for s, spells in windows.items():
        j = col.get(s)
        if j is None:
            continue
        c = raw[:, j]
        starts = entry_candidates(c, spells, hold)
        if not starts.size:
            continue
        finite = np.flatnonzero(np.isfinite(c))
        b = finite[np.searchsorted(finite, starts + hold, side="left")]
        out.append(c[b] / c[starts] - 1.0)
    return np.concatenate(out) if out else np.array([])


def panel_windows(panel: Panel, members) -> dict[str, Spells]:
    """Each stock's membership spells as (first, last) index pairs on the panel.

    Spells, not one window. A stock that left the Nifty 50 but still trades has
    `last_trade_date` None — that field means delisted, not "left the index" —
    so a single window ran to the end of the panel and the null sampled years
    the strategy could never have entered. Ends are session-inclusive, so an
    intraday bar on the last eligible day counts.
    """
    tl = panel.timeline

    def last_bar_on(day: pd.Timestamp) -> int:
        """Index of the last bar on `day`. Searching for the NEXT midnight keeps
        this exact without naming an end-of-day instant: a timeline stored in
        microseconds cannot hold 23:59:59.999999999, and `searchsorted` refuses
        a lossy conversion rather than rounding it."""
        nxt = day.normalize() + pd.Timedelta(days=1)
        return int(tl.searchsorted(nxt, side="left")) - 1

    out: dict[str, Spells] = {}
    for m in members:
        if m.tradingsymbol not in panel.symbols:
            continue
        stop = (len(tl) - 1 if m.last_trade_date is None
                else last_bar_on(m.last_trade_date))
        spells: list[tuple[int, int]] = []
        for a, b in m.merged_spans:
            lo = int(tl.searchsorted(a.normalize(), side="left"))
            hi = min(last_bar_on(b), stop)
            if lo <= hi:
                spells.append((lo, hi))
        if spells:
            out[m.tradingsymbol] = tuple(spells)
    return out


def cut(panel: Panel, k: int) -> Panel:
    return Panel(symbols=panel.symbols, timeline=panel.timeline[:k],
                 opens=panel.opens.iloc[:k], highs=panel.highs.iloc[:k],
                 lows=panel.lows.iloc[:k], closes=panel.closes.iloc[:k],
                 volumes=panel.volumes.iloc[:k])


def check_random(src, members, interval: str, start, end,
                 trials: int, n_entries: int, hold: int) -> None:
    syms = [m.tradingsymbol for m in members]
    panel = Panel.build(src, syms, interval,
                        pd.Timestamp(start).to_pydatetime(),
                        pd.Timestamp(end).to_pydatetime())
    windows = panel_windows(panel, members)
    n_spells = sum(len(v) for v in windows.values())
    print(f"  panel {panel.n_bars:,} bars x {len(panel.symbols)} stocks; "
          f"{len(windows)} stocks in {n_spells} membership spells")

    cost_model = IndianEquityCostModel.delivery()
    eng = BacktestEngine(cost_model=cost_model, slippage=BpsSlippage(0.0))
    zero = BacktestEngine(cost_model=ZeroCostModel(), slippage=BpsSlippage(0.0))

    def run(seed: int, engine=eng):
        strat = RandomEntries(windows, seed=seed, n_entries=n_entries, hold_bars=hold)
        res = engine.run(strat, panel, CAPITAL)
        return strat, res, strat.finalize(res).get("random_lots")

    # -- money is conserved, and the trade log explains the account ---------
    strat, res, lots = run(0)
    print(f"  seed 0: {len(lots)} lots, {strat.pool_size:,} (stock, bar) pairs in the pool, "
          f"{len(strat.skipped)} entries skipped")
    eq_change = float(res.equity.iloc[-1]) - CAPITAL
    t = res.trades
    from_fills = float(-(t["quantity"] * t["price"]).sum() - t["cost"].sum())
    ok(rel(eq_change, from_fills) <= 1e-9,
       f"equity change == -(Σ qty x price) - Σ costs (₹{eq_change:,.2f})")
    ok(bool(lots.exit_i.notna().all()), "every lot closed before the run ended")
    ok(abs(float(lots.pnl_net.sum()) - eq_change) <= PAISA,
       f"Σ lot P&L net == equity change (miss ₹{abs(lots.pnl_net.sum() - eq_change):.4f})")
    ok(abs(float(lots.costs.sum()) - float(t['cost'].sum())) <= PAISA,
       "Σ lot costs == Σ blotter costs")

    # -- nothing is ENTERED outside its membership spells -------------------
    # Exits are not checked on purpose: a lot opened on the last eligible bar
    # runs its course, so an exit past a spell's end is the policy working.
    by_sym = {m.tradingsymbol: m for m in members}
    bad = []
    for r in lots.itertuples(index=False):
        m = by_sym[r.symbol]
        if not m.tradable_on(r.entry_ts):
            spells = ", ".join(f"{a.date()}..{b.date()}" for a, b in m.merged_spans)
            bad.append(f"{r.symbol} entered {r.entry_ts}, outside [{spells}]")
        if (m.last_trade_date is not None
                and r.exit_ts > cohorts.session_end(m.last_trade_date)):
            bad.append(f"{r.symbol} exited {r.exit_ts}, after it stopped trading on "
                       f"{m.last_trade_date.date()}")
    ok(not bad, "every entry inside its stock's membership spells, nothing after "
                f"delisting{'' if not bad else ': ' + bad[0]}")

    # -- a seed is reproducible -------------------------------------------
    _, res_b, lots_b = run(0)
    ok(res.equity.equals(res_b.equity) and lots.equals(lots_b),
       "same seed -> identical equity curve and trade log")
    _, _, lots_c = run(1)
    ok(not lots.equals(lots_c), "a different seed draws different entries")

    # -- cutting the run early changes nothing before the cut --------------
    for k in (int(panel.n_bars * 0.4), int(panel.n_bars * 0.7)):
        strat_k = RandomEntries(windows, seed=0, n_entries=n_entries, hold_bars=hold,
                                schedule=strat._sched)
        res_k = eng.run(strat_k, cut(panel, k), CAPITAL)
        lots_k = strat_k.finalize(res_k).get("random_lots")
        same_eq = np.allclose(res.equity.iloc[: k - 1], res_k.equity.iloc[: k - 1])
        closed = lots[lots.exit_i < k - 1][["tag", "entry_px", "exit_px", "shares"]]
        closed_k = lots_k[lots_k.exit_i < k - 1][["tag", "entry_px", "exit_px", "shares"]]
        ok(same_eq and closed.reset_index(drop=True).equals(closed_k.reset_index(drop=True)),
           f"cut at bar {k}: equity and lots closed before it are unchanged "
           f"({len(closed)} lots)")

    # -- the null: trades must look like the pool they were drawn from -----
    pool = pool_forward_returns(panel, windows, hold)
    mu, sd = float(pool.mean()), float(pool.std(ddof=1))
    print(f"  pool of {pool.size:,} {hold}-bar forward returns: "
          f"mean {mu * 100:+.3f}%, sd {sd * 100:.3f}%")

    means, nets, totals = [], [], []
    for seed in range(trials):
        s, r, lg = run(seed, zero)  # gross: the pool has no charges in it
        means.append(float(lg.ret_gross.mean()))
        nets.append(float(run(seed)[2].ret_net.mean()))
        totals.append(float(r.equity.iloc[-1]) / CAPITAL - 1.0)
    means_arr, nets_arr = np.array(means), np.array(nets)
    se = sd / np.sqrt(n_entries * trials)
    drift = float(means_arr.mean()) - mu
    ok(abs(drift) <= 4 * se,
       f"random entries' mean gross return {means_arr.mean() * 100:+.3f}% is the pool's "
       f"{mu * 100:+.3f}% within sampling error (off by {drift / se:+.2f} se)")

    print(f"\n  --- the null, {trials} trials x {n_entries} entries, {hold}-bar hold, "
          f"{str(panel.timeline[0])[:10]} -> {str(panel.timeline[-1])[:10]} ---")
    print(f"  per trade gross : {means_arr.mean() * 100:+.3f}%  "
          f"(trial sd {means_arr.std(ddof=1) * 100:.3f}%)")
    print(f"  per trade net   : {nets_arr.mean() * 100:+.3f}%  "
          f"(charges cost {(means_arr.mean() - nets_arr.mean()) * 100:.3f}% a trade)")
    print(f"  net per trade across trials: "
          f"p10 {np.percentile(nets_arr, 10) * 100:+.3f}%  "
          f"median {np.median(nets_arr) * 100:+.3f}%  "
          f"p90 {np.percentile(nets_arr, 90) * 100:+.3f}%")
    print(f"  trials with a positive mean net trade: "
          f"{int((nets_arr > 0).sum())}/{trials}")
    print("  Read a strategy against this, not against zero.")


# ==========================================================================

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--source", default="local", choices=["local", "api"])
    ap.add_argument("--interval", default="day")
    ap.add_argument("--phase", default="all", choices=sorted(PHASES),
                    help="tune (2015-2022), holdout (2023 on) or all; see config.PHASES")
    ap.add_argument("--start", default=None, help="overrides --phase")
    ap.add_argument("--end", default=None, help="overrides --phase")
    ap.add_argument("--checks", default="1,2,3")
    ap.add_argument("--trials", type=int, default=20)
    ap.add_argument("--entries", type=int, default=200)
    ap.add_argument("--hold", type=int, default=20)
    ap.add_argument("--csv", default=None, help="write the per-stock hold tables here")
    args = ap.parse_args()
    wanted = {c.strip() for c in args.checks.split(",")}
    ph_start, ph_end = phase_window(args.phase)
    start = args.start or ph_start
    end = args.end or ph_end
    print(f"phase {args.phase}: {start} -> {end}"
          + ("  (overridden)" if args.start or args.end else ""))
    if args.phase in ("all", "holdout"):
        print("  NOTE: this spans the holdout. Fine here -- these checks fit nothing,\n"
              "  so they spend none of it. A strategy result must not do the same.")

    src = make_source(args.source)
    usable, excluded = cohorts.backtestable(as_of=end, since=start)
    print(f"nifty50 cohorts: {len(usable)} stocks backtestable, "
          f"{len(excluded)} excluded")
    for m, why in excluded:
        print(f"  - {m.symbol:<12} {why}  [{m.status}]")
    if excluded:
        print("  ^ these are the universe's bias control. Every result below is "
              "missing them, so it is that much kinder than reality.")

    longs = shorts = None
    if "1" in wanted:
        hr("1. Buy and hold == benchmark")
        longs = check_hold(src, usable, 1.0, args.interval, start, end)
    if "2" in wanted:
        hr("2. Sell and hold == minus the benchmark")
        shorts = check_hold(src, usable, -1.0, args.interval, start, end)
        if longs is not None:
            check_mirror(longs, shorts)
    if "3" in wanted:
        hr("3. Random entries reproduce the pool")
        check_random(src, usable, args.interval, start, end,
                     args.trials, args.entries, args.hold)

    if args.csv and longs is not None:
        out = Path(args.csv)
        out.parent.mkdir(parents=True, exist_ok=True)
        frames = [longs.assign(side="long")]
        if shorts is not None:
            frames.append(shorts.assign(side="short"))
        pd.concat(frames).to_csv(out, index=False)
        print(f"\nper-stock table -> {out}")

    hr("verdict")
    if FAILURES:
        print(f"{len(FAILURES)} CHECK(S) FAILED:")
        for f in FAILURES:
            print(f"  - {f}")
        sys.exit(1)
    print("ALL SANITY CHECKS PASS ✅")


if __name__ == "__main__":
    main()
