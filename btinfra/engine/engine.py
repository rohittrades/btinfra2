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
      3c. EXPLICIT FILLS: any `pop_fills()` requests fill NOW, each at the price
          it names, which must lie within bar i's low–high range
      (re-mark) if 3b/3c filled anything, bar i's equity/cash row is restated at
          the same close so it reflects those fills
      4. DIFF target vs current positions -> orders queued for bar i+1

A decision made on bar i's close therefore cannot execute before bar i+1's
open, and never at a price the strategy couldn't have known. The exceptions are
same-bar fills (3b, 3c): a close-based exit that fills at the very close it
reacted to, or a resting level (stop/target) the bar traded through — still
look-ahead-safe, since the level was known before the bar and the bar reached
it. Orders whose symbol has no bar at the fill time are dropped and counted
(`fills_skipped`); an explicit fill on such a bar raises instead.
"""

from __future__ import annotations

import numpy as np

from ..data.features import FeatureAPI
from ..execution.costs import CostModel, IndianEquityCostModel
from ..execution.orders import Fill, FillRequest, Order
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
        highs = panel.highs.to_numpy()
        lows = panel.lows.to_numpy()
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
            equity = _mark(portfolio, close_row, sym_col)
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

            # 3c. EXPLICIT FILLS — each at the price the strategy names, on this bar.
            requests = strategy.pop_fills()
            if requests:
                self._execute_requests(requests, highs[i], lows[i], sym_col, portfolio, t)

            # Re-mark: same-bar fills changed cash/positions after step 2, so the
            # row recorded for this bar is restated at the same close.
            if close_target or requests:
                portfolio.restate(t, _mark(portfolio, close_row, sym_col))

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


    def _execute_requests(
        self,
        requests: list[FillRequest],
        highs: np.ndarray,
        lows: np.ndarray,
        sym_col: dict[str, int],
        portfolio: Portfolio,
        t,
    ) -> None:
        """Fill explicit `requests` on this bar, each at its own price.

        Same slippage/cost/accounting treatment as `_execute`. Raises rather than
        skipping: a request for a symbol with no bar now, or at a price this bar
        never traded, is a strategy bug (or look-ahead), not a market event.
        """
        for req in requests:
            j = sym_col.get(req.symbol)
            if j is None:
                raise ValueError(f"fill request for unknown symbol {req.symbol!r} at {t}")
            if not isinstance(req.quantity, (int, np.integer)) or req.quantity == 0:
                raise ValueError(f"fill request needs a non-zero whole quantity, got {req!r}")
            lo, hi, px = float(lows[j]), float(highs[j]), float(req.price)
            if not (np.isfinite(lo) and np.isfinite(hi)):
                raise ValueError(f"fill request for {req.symbol} at {t}: no bar to fill on")
            tol = 1e-9 * max(1.0, abs(px))
            if not (np.isfinite(px) and lo - tol <= px <= hi + tol):
                raise ValueError(
                    f"fill request for {req.symbol} at {t}: price {px} is outside "
                    f"the bar's range [{lo}, {hi}]"
                )
            fill_price = self.slippage.fill_price(req.side, px)
            cost = self.cost_model.charge(req.side, int(req.quantity), fill_price)
            portfolio.apply_fill(Fill(
                t, req.symbol, int(req.quantity), float(fill_price), float(cost), req.tag,
            ))


def _mark(portfolio: Portfolio, close_row: np.ndarray, sym_col: dict[str, int]) -> float:
    """Equity = cash + every position valued at this bar's (ffilled) close."""
    equity = portfolio.cash
    for s, p in portfolio.positions.items():
        if p.quantity:
            equity += p.quantity * float(close_row[sym_col[s]])
    return equity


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
