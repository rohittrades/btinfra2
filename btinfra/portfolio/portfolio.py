"""
Portfolio — cash + N positions + the running equity curve.

Accounting rules:
  - A buy fill:  cash -= qty*price + cost.  A sell fill: cash += |qty|*price - cost.
    (Both captured by `cash -= fill.quantity*fill.price + fill.cost`, since sells
    have negative quantity.)
  - Positions use weighted-average cost basis; realised P&L is booked when a
    position is reduced or flipped. Costs are tracked separately (not in avg
    price), so realised P&L is gross of charges.
  - Equity = cash + Σ qty * mark_price. Marks use the last known close.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..execution.orders import Fill


@dataclass
class Position:
    symbol: str
    quantity: int = 0
    avg_price: float = 0.0
    realized_pnl: float = 0.0


class Portfolio:
    def __init__(self, initial_cash: float) -> None:
        self.initial_cash = float(initial_cash)
        self.cash = float(initial_cash)
        self.positions: dict[str, Position] = {}
        self.fills: list[Fill] = []
        # realised P&L attributed to each fill (gross of costs); parallel to `fills`.
        self.fill_realized: list[float] = []
        # equity-curve rows: (t, equity, cash)
        self._rows: list[tuple[Any, float, float]] = []

    # -- queries ------------------------------------------------------------
    def qty_map(self) -> dict[str, int]:
        """Current non-zero share counts, {symbol: qty}."""
        return {s: p.quantity for s, p in self.positions.items() if p.quantity != 0}

    # NB no `equity()` here: the engine marks to market inline off the panel's
    # ffilled-close row (a numpy row + column index, not a {symbol: price} map),
    # and one mark-to-market implementation is the point. See engine.run step 2.
    # Likewise total costs live on `BacktestResult.total_costs`, off the blotter.

    # -- mutation -----------------------------------------------------------
    def apply_fill(self, fill: Fill) -> None:
        pos = self.positions.get(fill.symbol)
        if pos is None:
            pos = Position(fill.symbol)
            self.positions[fill.symbol] = pos

        q_old, q_fill = pos.quantity, fill.quantity
        q_new = q_old + q_fill

        # Realise P&L on the portion that reduces/closes an existing position.
        realized_this = 0.0
        if q_old != 0 and (q_old > 0) != (q_fill > 0):
            closed = min(abs(q_fill), abs(q_old))
            direction = 1 if q_old > 0 else -1
            realized_this = closed * (fill.price - pos.avg_price) * direction
            pos.realized_pnl += realized_this
        self.fill_realized.append(realized_this)

        # Update weighted-average cost basis.
        if q_new == 0:
            pos.avg_price = 0.0
        elif (q_old >= 0) == (q_fill >= 0):  # adding in same direction
            pos.avg_price = (
                pos.avg_price * abs(q_old) + fill.price * abs(q_fill)
            ) / abs(q_new)
        elif abs(q_fill) > abs(q_old):  # flipped through zero -> residual at fill price
            pos.avg_price = fill.price
        # else: pure reduction -> avg_price unchanged

        pos.quantity = q_new
        self.cash -= fill.quantity * fill.price + fill.cost
        self.fills.append(fill)

    def record(self, t: Any, equity: float) -> None:
        self._rows.append((t, equity, self.cash))

    def restate(self, t: Any, equity: float) -> None:
        """Replace the row just recorded for `t` — used when fills land on the
        same bar after it was marked, so the bar's row reflects them."""
        if not self._rows or self._rows[-1][0] != t:
            raise RuntimeError(f"restate({t}) without a row recorded for that bar")
        self._rows[-1] = (t, equity, self.cash)
