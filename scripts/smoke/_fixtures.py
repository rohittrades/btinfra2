"""
Throwaway strategies for the smoke tests — test fixtures, not strategies.

The package ships no strategies, but the engine can only be checked by running
something through it. These are the smallest rules whose results can be worked
out by hand, so a smoke test can assert the engine's numbers exactly. They are
NOT registered: tests hand instances straight to `BacktestEngine.run`, and a
test that needs `bt.run(...)` by name registers one under its own key.
"""

from __future__ import annotations

import numpy as np

from btinfra.strategy import BarContext, Strategy


class BuyAndHold(Strategy):
    """Put `weight` of equity into one symbol on the first bar it trades, then
    hold. Returns the book once and `None` thereafter — exactly one fill."""

    def __init__(self, symbol: str | None = None, weight: float = 1.0) -> None:
        self.symbol = symbol
        self.weight = weight
        self._entered = False

    def prepare(self, panel) -> None:
        if self.symbol is None:
            self.symbol = panel.symbols[0]

    def on_bar(self, ctx: BarContext) -> dict[str, float] | None:
        if self._entered or self.symbol not in ctx.tradable():
            return None
        self._entered = True
        return {self.symbol: self.weight}


class EqualWeightHold(Strategy):
    """Equal-weight the names tradable on the first bar, then hold — one fill
    per name, so equity must equal the sum of the legs."""

    def __init__(self, symbols: list[str] | None = None, gross: float = 1.0) -> None:
        self.symbols = list(symbols) if symbols else None
        self.gross = gross
        self._entered = False

    def prepare(self, panel) -> None:
        if self.symbols is None:
            self.symbols = list(panel.symbols)

    def on_bar(self, ctx: BarContext) -> dict[str, float] | None:
        if self._entered:
            return None
        tradable = set(ctx.tradable())
        subset = [s for s in self.symbols if s in tradable]
        if not subset:
            return None
        self._entered = True
        w = self.gross / len(subset)
        return {s: w for s in subset}


class TopByFeature(Strategy):
    """On the first bar of each month, hold the top-`top_k` names by an external
    feature read through `ctx.feature(...)` — exercises the feature seam."""

    def __init__(self, feature: str = "score", top_k: int = 2) -> None:
        self.feature = feature
        self.top_k = top_k
        self._rebal: np.ndarray | None = None

    def prepare(self, panel) -> None:
        month = panel.timeline.to_series().dt.to_period("M")
        mask = month.ne(month.shift(1))
        mask.iloc[0] = True
        self._rebal = mask.to_numpy()

    def on_bar(self, ctx: BarContext) -> dict[str, float] | None:
        if not self._rebal[ctx.i]:
            return None
        row = ctx.feature(self.feature).dropna()
        if row.empty:
            return None
        picks = row.nlargest(self.top_k)
        return {s: 1.0 / len(picks) for s in picks.index}


# --------------------------------------------------------------------------
# Synthetic bars and explicit fills (no data source needed)
# --------------------------------------------------------------------------

import pandas as pd  # noqa: E402

from btinfra.engine import Panel  # noqa: E402
from btinfra.execution import FillRequest  # noqa: E402


def synthetic_panel(
    bars: list[tuple[float, float, float, float]],
    symbol: str = "X",
    start: str = "2024-01-01 09:15",
    freq: str = "h",
) -> Panel:
    """A one-symbol Panel from (open, high, low, close) tuples, one bar each."""
    idx = pd.DatetimeIndex(pd.date_range(start, periods=len(bars), freq=freq),
                           name="datetime")
    o, h, lo, c = (pd.DataFrame({symbol: [b[k] for b in bars]}, index=idx)
                   for k in range(4))
    for name, frame in (("open", o), ("high", h), ("low", lo), ("close", c)):
        bad = frame[symbol][(frame[symbol] > h[symbol]) | (frame[symbol] < lo[symbol])]
        assert bad.empty, f"synthetic {name} outside high/low on {list(bad.index)}"
    v = pd.DataFrame({symbol: [1_000] * len(bars)}, index=idx)
    return Panel(symbols=[symbol], timeline=idx, opens=o, highs=h, lows=lo,
                 closes=c, volumes=v)


class ScriptedFills(Strategy):
    """Hands the engine a fixed list of FillRequests per bar index — exercises
    the explicit-fill hook (step 3c) without any strategy logic."""

    def __init__(self, script: dict[int, list[FillRequest]]) -> None:
        self.script = script
        self._now: list[FillRequest] = []

    def on_bar(self, ctx: BarContext) -> None:
        self._now = list(self.script.get(ctx.i, []))
        return None

    def pop_fills(self) -> list[FillRequest] | None:
        out, self._now = self._now, []
        return out or None
