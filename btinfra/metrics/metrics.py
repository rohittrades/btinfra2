"""
Performance metrics from a `BacktestResult`.

Risk stats (vol / Sharpe / Sortino) are computed on **daily** returns — the
bar-level equity curve is resampled to one point per calendar day first — so a
5-minute backtest and a daily backtest annualise on the same, correct footing
(252 trading days/year). CAGR uses actual elapsed calendar time; drawdown is
measured on the full bar-level curve (captures intra-period pain).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from ..config import TRADING_DAYS_PER_YEAR
from ..engine.result import BacktestResult


@dataclass
class PerformanceMetrics:
    start: str
    end: str
    n_bars: int
    initial: float
    final: float
    total_return: float
    cagr: float
    ann_vol: float
    sharpe: float
    sortino: float
    max_drawdown: float
    calmar: float
    avg_exposure: float
    n_fills: int
    n_round_trips: int
    win_rate: float
    total_costs: float
    cost_drag: float
    ann_turnover: float

    def as_dict(self) -> dict:
        return asdict(self)

    def summary(self) -> str:
        pct = lambda x: "n/a" if x is None or np.isnan(x) else f"{x * 100:,.2f}%"
        num = lambda x: "n/a" if x is None or np.isnan(x) else f"{x:,.2f}"
        return "\n".join([
            f"period        : {self.start} -> {self.end}  ({self.n_bars:,} bars)",
            f"total return  : {pct(self.total_return)}",
            f"CAGR          : {pct(self.cagr)}",
            f"ann vol       : {pct(self.ann_vol)}",
            f"Sharpe        : {num(self.sharpe)}",
            f"Sortino       : {num(self.sortino)}",
            f"max drawdown  : {pct(self.max_drawdown)}",
            f"Calmar        : {num(self.calmar)}",
            f"avg exposure  : {pct(self.avg_exposure)}",
            f"fills         : {self.n_fills:,}   round-trips: {self.n_round_trips:,}   "
            f"win-rate: {pct(self.win_rate)}",
            f"total costs   : {num(self.total_costs)}  (drag {pct(self.cost_drag)})",
            f"ann turnover  : {num(self.ann_turnover)}x",
        ])


def _safe_div(a: float, b: float) -> float:
    return a / b if b not in (0, 0.0) and np.isfinite(b) else float("nan")


def _curve_stats(
    eq: pd.Series,
    rf_annual: float = 0.0,
    periods_per_year: int = TRADING_DAYS_PER_YEAR,
) -> dict:
    """Return and risk stats of any value curve (equity, or a price series):
    total return and CAGR on elapsed calendar time, vol/Sharpe/Sortino on daily
    returns, drawdown on the full bar-level curve."""
    eq = eq.astype(float)
    initial = float(eq.iloc[0])
    final = float(eq.iloc[-1])
    total_return = final / initial - 1.0

    days = max((eq.index[-1] - eq.index[0]).days, 1)
    years = days / 365.25
    cagr = (final / initial) ** (1 / years) - 1.0 if final > 0 else float("nan")

    # Daily returns for risk stats (resample bar-level equity to 1/day).
    daily = eq.resample("1D").last().dropna()
    dr = daily.pct_change().dropna()
    if len(dr) > 1:
        ann_vol = float(dr.std(ddof=1) * np.sqrt(periods_per_year))
        ann_mean = float(dr.mean() * periods_per_year)
        sharpe = _safe_div(ann_mean - rf_annual, ann_vol)
        downside = dr[dr < 0]
        dd_dev = float(np.sqrt((downside**2).mean()) * np.sqrt(periods_per_year)) \
            if len(downside) else float("nan")
        sortino = _safe_div(ann_mean - rf_annual, dd_dev)
    else:
        ann_vol = sharpe = sortino = float("nan")

    # Drawdown on the full curve.
    running_max = eq.cummax()
    drawdown = eq / running_max - 1.0
    max_drawdown = float(drawdown.min())
    calmar = _safe_div(cagr, abs(max_drawdown))
    return {
        "initial": initial, "final": final, "years": years,
        "total_return": total_return, "cagr": cagr, "ann_vol": ann_vol,
        "sharpe": sharpe, "sortino": sortino, "max_drawdown": max_drawdown,
        "calmar": calmar,
    }


def price_curve_stats(
    prices: pd.Series,
    rf_annual: float = 0.0,
    periods_per_year: int = TRADING_DAYS_PER_YEAR,
) -> dict:
    """`_curve_stats` of a plain price series — e.g. frictionless buy-and-hold of
    the traded symbol over the same bars, as a benchmark. NaNs are dropped."""
    s = prices.dropna()
    if len(s) < 2:
        raise ValueError("need at least two prices")
    return _curve_stats(s, rf_annual, periods_per_year)


def compute_metrics(
    result: BacktestResult,
    rf_annual: float = 0.0,
    periods_per_year: int = TRADING_DAYS_PER_YEAR,
) -> PerformanceMetrics:
    eq = result.equity.astype(float)
    c = _curve_stats(eq, rf_annual, periods_per_year)
    initial, final, years = c["initial"], c["final"], c["years"]

    # Exposure from the cash curve: invested fraction of equity, averaged.
    invested = (eq - result.cash.astype(float)) / eq
    avg_exposure = float(invested.mean())

    # Trade/cost stats.
    trades = result.trades
    n_fills = len(trades)
    total_costs = result.total_costs
    cost_drag = total_costs / initial
    if not trades.empty:
        traded_notional = float(trades["value"].abs().sum())
        ann_turnover = _safe_div(traded_notional, float(eq.mean())) / years
        rp = trades.get("realized_pnl")
        closing = rp[rp != 0.0] if rp is not None else pd.Series(dtype=float)
        n_round_trips = int(len(closing))
        win_rate = float((closing > 0).mean()) if n_round_trips else float("nan")
    else:
        ann_turnover = 0.0
        n_round_trips = 0
        win_rate = float("nan")

    return PerformanceMetrics(
        start=str(eq.index[0]), end=str(eq.index[-1]), n_bars=len(eq),
        initial=initial, final=final, total_return=c["total_return"],
        cagr=c["cagr"], ann_vol=c["ann_vol"], sharpe=c["sharpe"], sortino=c["sortino"],
        max_drawdown=c["max_drawdown"], calmar=c["calmar"], avg_exposure=avg_exposure,
        n_fills=n_fills, n_round_trips=n_round_trips, win_rate=win_rate,
        total_costs=total_costs, cost_drag=cost_drag, ann_turnover=ann_turnover,
    )
