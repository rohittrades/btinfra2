"""
`BacktestEngine` — the event-driven core.

Per-bar loop (this ordering is what makes next-bar-open fills look-ahead-safe):

    for each bar i on the master timeline:
      1. FILL orders decided at bar i-1, at bar i's OPEN (+ slippage, + costs)
      2. MARK-TO-MARKET at bar i's close; record equity
      3. STRATEGY sees data ≤ i, returns a target book (or None to hold)
      3b. CLOSE FILLS: any `pop_close_fills()` liquidations fill NOW at bar i's close,
          or at a level the strategy names via `pop_close_fill_prices()` (an
          intrabar stop fills where it sits, not where the bar closed)
      4. DIFF target vs current positions -> orders queued for bar i+1

A decision made on bar i's close therefore cannot execute before bar i+1's
open, and never at a price the strategy couldn't have known. The one exception is
an explicit close-fill (3b): a close-based exit that fills at the very close it
reacted to — still look-ahead-safe (decision and fill both use `close[i]`). Orders whose symbol
has no bar at the fill time are dropped and counted (`fills_skipped`).
"""

from __future__ import annotations

import numpy as np

from ..data.features import FeatureAPI
from ..execution.costs import CostModel, IndianEquityCostModel
from ..execution.orders import Fill, Order
from ..execution.slippage import BpsSlippage, SlippageModel
from ..portfolio.portfolio import Portfolio
from ..strategy.base import BarContext, Strategy
from .panel import Panel
from .result import BacktestResult


class BacktestEngine:
    def __init__(
        self,
        cost_model: CostModel | None = None,
        slippage: SlippageModel | None = None,
    ) -> None:
        self.cost_model: CostModel = cost_model or IndianEquityCostModel.delivery()
        self.slippage: SlippageModel = slippage or BpsSlippage(0.0)

    def run(
        self,
        strategy: Strategy,
        panel: Panel,
        initial_capital: float,
        feature_api: FeatureAPI | None = None,
    ) -> BacktestResult:
        feature_api = feature_api or FeatureAPI()
        strategy.prepare(panel)
        portfolio = Portfolio(initial_capital)

        sym_col = {s: j for j, s in enumerate(panel.symbols)}
        opens = panel.opens.to_numpy()
        closes_ff = panel.closes_ffilled().to_numpy()
        timeline = panel.timeline

        pending: list[Order] = []
        fills_skipped = 0

        for i in range(len(timeline)):
            t = timeline[i]

            # 1. FILL pending orders at this bar's open.
            fills_skipped += self._execute(pending, opens[i], sym_col, portfolio, t)
            pending = []

            # 2. MARK-TO-MARKET at close; record equity.
            close_row = closes_ff[i]
            equity = portfolio.cash
            for s, p in portfolio.positions.items():
                if p.quantity:
                    equity += p.quantity * float(close_row[sym_col[s]])
            portfolio.record(t, equity)

            # 3. STRATEGY decides using data ≤ i.
            ctx = BarContext(
                i=i, t=t, panel=panel, close_row=close_row, sym_col=sym_col,
                equity=equity, positions=portfolio.qty_map(), feature_api=feature_api,
            )
            target = strategy.on_bar(ctx)

            # 3b. CLOSE FILLS — same-bar liquidations that execute at THIS close.
            close_target = strategy.pop_close_fills()
            if close_target:
                # A rule with intrabar levels fills at the level, not at the close
                # (a resting stop is hit where it sits). The strategy may therefore
                # override the price for its own symbols; anything it does not
                # name still prices at the close. See Strategy.pop_close_fill_prices.
                fill_row = close_row
                overrides = strategy.pop_close_fill_prices()
                if overrides:
                    fill_row = close_row.copy()
                    for sym, px in overrides.items():
                        if sym in sym_col and np.isfinite(px):
                            fill_row[sym_col[sym]] = px
                close_orders = _build_orders(
                    close_target, fill_row, sym_col, portfolio.qty_map(), equity
                )
                fills_skipped += self._execute(
                    close_orders, fill_row, sym_col, portfolio, t
                )

            # 4. DIFF target book -> orders for the next bar.
            if target is not None:
                pending = _build_orders(target, close_row, sym_col, portfolio.qty_map(), equity)

        return BacktestResult.from_portfolio(portfolio, fills_skipped=fills_skipped)

    def _execute(
        self,
        orders: list[Order],
        prices: np.ndarray,
        sym_col: dict[str, int],
        portfolio: Portfolio,
        t,
    ) -> int:
        """Fill `orders` against `prices` (one row of the panel, by column) and
        book them. Returns how many were skipped for want of a price.

        The single place a fill is priced and charged. Both fill sites go through
        it — step 1 passes the bar's OPEN row, step 3b passes its CLOSE row — so
        the two differ ONLY in which price row they hand over, never in the
        slippage/cost/accounting treatment.
        """
        skipped = 0
        for order in orders:
            px = prices[sym_col[order.symbol]]
            if not np.isfinite(px):
                skipped += 1
                continue
            fill_price = self.slippage.fill_price(order.side, float(px))
            cost = self.cost_model.charge(order.side, order.quantity, fill_price)
            portfolio.apply_fill(
                Fill(t, order.symbol, order.quantity, float(fill_price), float(cost))
            )
        return skipped


def _build_orders(
    target_weights: dict[str, float],
    close_row: np.ndarray,
    sym_col: dict[str, int],
    positions: dict[str, int],
    equity: float,
) -> list[Order]:
    """Turn a target book into share-delta orders. Target shares are floored to
    whole shares; any held symbol absent from the book targets zero (liquidate).
    Symbols without a valid mark price this bar are ignored (can't size them)."""
    target_shares: dict[str, int] = {}
    for sym, w in target_weights.items():
        j = sym_col.get(sym)
        if j is None:
            continue
        px = close_row[j]
        if not np.isfinite(px) or px <= 0:
            continue
        target_shares[sym] = int((w * equity) // px)

    orders: list[Order] = []
    for sym in set(target_shares) | set(positions):
        diff = target_shares.get(sym, 0) - positions.get(sym, 0)
        if diff != 0:
            orders.append(Order(sym, diff))
    return orders
