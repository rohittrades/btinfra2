"""
`BacktestResult` — the artifact a run produces: the equity curve, the cash
curve, and the trade blotter. Rich performance metrics (Sharpe, drawdown,
turnover, tearsheet) are the P3 metrics layer; this holds a couple of headline
numbers and a `summary()` for eyeballing.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from ..portfolio.portfolio import Portfolio


@dataclass
class BacktestResult:
    equity: pd.Series  # index=timeline, MTM equity at each bar's close
    cash: pd.Series
    trades: pd.DataFrame  # one row per fill
    initial_capital: float
    fills_skipped: int = 0

    @classmethod
    def from_portfolio(cls, portfolio: Portfolio, fills_skipped: int = 0) -> "BacktestResult":
        rows = portfolio._rows  # (t, equity, cash)
        idx = pd.DatetimeIndex([r[0] for r in rows], name="datetime")
        equity = pd.Series([r[1] for r in rows], index=idx, name="equity")
        cash = pd.Series([r[2] for r in rows], index=idx, name="cash")

        f = portfolio.fills
        trades = pd.DataFrame(
            {
                "t": [x.t for x in f],
                "symbol": [x.symbol for x in f],
                "quantity": [x.quantity for x in f],
                "side": [x.side for x in f],
                "price": [x.price for x in f],
                "cost": [x.cost for x in f],
                "value": [x.value for x in f],
                "realized_pnl": list(portfolio.fill_realized),
                "tag": [x.tag for x in f],
            }
        )
        return cls(
            equity=equity, cash=cash, trades=trades,
            initial_capital=portfolio.initial_cash,
            fills_skipped=fills_skipped,
        )

    # -- headline numbers ---------------------------------------------------
    @property
    def final_equity(self) -> float:
        return float(self.equity.iloc[-1])

    @property
    def total_return(self) -> float:
        return self.final_equity / self.initial_capital - 1.0

    @property
    def n_trades(self) -> int:
        return len(self.trades)

    @property
    def total_costs(self) -> float:
        return float(self.trades["cost"].sum()) if not self.trades.empty else 0.0

    def summary(self) -> str:
        s = [
            f"period        : {self.equity.index[0]} -> {self.equity.index[-1]}",
            f"bars          : {len(self.equity):,}",
            f"initial       : {self.initial_capital:,.2f}",
            f"final equity  : {self.final_equity:,.2f}",
            f"total return  : {self.total_return * 100:,.2f}%",
            f"trades        : {self.n_trades:,}",
            f"total costs   : {self.total_costs:,.2f}",
        ]
        if self.fills_skipped:
            s.append(f"fills skipped : {self.fills_skipped} (no bar at fill time)")
        return "\n".join(s)
