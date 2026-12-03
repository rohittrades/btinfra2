"""
Strategy base + the `BarContext` a strategy receives each bar.

Contract (look-ahead safety): at bar index `i` a strategy may read data up to
and INCLUDING `i` (that bar's close is known). Whatever it returns is executed
at the NEXT bar's open. The context's helpers only ever expose data ≤ `i`, so a
correctly-written strategy cannot peek at the future.

`on_bar` returns **target weights** — a full target book `{symbol: weight}` as a
fraction of current equity. Semantics:
  - a returned dict is the COMPLETE desired book: any held symbol *not* in it is
    treated as target weight 0 (liquidated);
  - return `None` to hold everything unchanged (emit no orders);
  - weights need not sum to 1 (leftover stays in cash; >1 implies leverage).

`prepare()` is an optional hook to precompute indicators over the whole panel
once (vectorized), so the per-bar loop stays fast while remaining honest.

Target weights cover allocation and cross-sectional rebalancing. A strategy that
manages its own trades (lots with their own stops and targets) instead hands the
engine explicit fills from `pop_fills()`, and returns `None` from `on_bar`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from ..data.features import FeatureAPI

if TYPE_CHECKING:
    from ..engine.panel import Panel
    from ..engine.result import BacktestResult
    from ..execution.orders import FillRequest


@dataclass
class BarContext:
    i: int  # position in the master timeline
    t: pd.Timestamp
    panel: "Panel"
    close_row: np.ndarray  # ffilled closes at bar i (mark prices), by column
    sym_col: dict[str, int]  # symbol -> column index
    equity: float
    positions: dict[str, int]  # current non-zero share counts
    feature_api: FeatureAPI  # external as-of feature API (see data.features)

    # -- look-ahead-safe accessors -----------------------------------------
    def price(self, symbol: str) -> float:
        """Mark price (this bar's close) for `symbol`."""
        return float(self.close_row[self.sym_col[symbol]])

    def tradable(self) -> list[str]:
        """Symbols that actually printed a bar at `t` (finite close)."""
        return [s for s, j in self.sym_col.items() if np.isfinite(self.close_row[j])]

    def history_close(self, symbol: str) -> pd.Series:
        """Closes for `symbol` from the start up to and including bar `i`."""
        return self.panel.closes.iloc[: self.i + 1][symbol]

    def feature(self, name: str, symbols: list[str] | None = None) -> pd.Series:
        """External feature `name` for `symbols` (default: this bar's tradable
        names), fetched from the feature API **as of this bar**. Returns a Series
        indexed by symbol. Always as-of `t`, so it can't peek at the future."""
        syms = symbols if symbols is not None else self.tradable()
        return self.feature_api.cross_section(name, syms, self.t)


class Strategy(ABC):
    """Base class. Subclass and implement `on_bar`; optionally `prepare`."""

    def prepare(self, panel: "Panel") -> None:
        """Optional one-time vectorized precompute over the full panel."""
        return None

    @abstractmethod
    def on_bar(self, ctx: BarContext) -> dict[str, float] | None:
        """Return target weights (full book) or None to hold."""
        raise NotImplementedError

    def pop_close_fills(self) -> dict[str, float] | None:
        """Target weights to fill at THIS bar's CLOSE instead of next-bar open.

        The engine calls this right after `on_bar` and, if non-empty, fills those
        positions at the current bar's close (same slippage/cost path) — used for a
        same-candle close-based exit (e.g. a stop). Look-ahead-safe: the decision and
        the fill both use `close[i]`. Default: no close fills (next-open only). A
        strategy stashes the intent during `on_bar` and returns-and-clears it here.
        """
        return None

    def pop_close_fill_prices(self) -> dict[str, float] | None:
        """Optional per-symbol price override for this bar's close fills.

        Returning None (the default) prices close fills at the bar's CLOSE, which
        is what a close-based rule wants. A rule with **intrabar** levels needs
        something else: a resting stop is filled at the stop itself, not wherever
        the bar happened to close, so the fill price is a level the strategy
        computed rather than a column of the panel.

        Look-ahead safety is unchanged — the override must be a level known at or
        before bar `i` (a stop set at entry, or that bar's own open on a gap), and
        the engine never lets it reach across bars. Slippage and costs still apply
        on top, through the same path every other fill uses.

        Only symbols present in `pop_close_fills()` are consulted; any symbol
        missing from this dict falls back to the close.
        """
        return None

    def pop_fills(self) -> list["FillRequest"] | None:
        """Explicit fills for THIS bar, each at a price the strategy names.

        The imperative counterpart to the target book: a strategy that keeps its
        own trades (lots with their own stops and targets) can't express "sell
        lot A at its stop, buy lot B at the close" as one weight per symbol. It
        stashes `FillRequest`s during `on_bar` and returns-and-clears them here;
        the engine calls this right after the close fills (step 3c).

        Look-ahead safety: each price must lie within bar `i`'s low–high range
        (the engine raises otherwise), and must be a level known at or before
        bar `i` — a stop or target set at entry, the bar's own open on a gap, or
        its close. Slippage and costs apply as for every other fill. Default: no
        explicit fills.
        """
        return None

    def finalize(self, result: "BacktestResult") -> dict[str, pd.DataFrame]:
        """Strategy-specific outputs, built once the run is over.

        The runner attaches what this returns to `RunResult.extras` and saves
        each frame as `<key>.parquet` beside the run's other artifacts — e.g. a
        lot-level trade log joined to the costs in `result.trades`. Default:
        nothing.
        """
        return {}
