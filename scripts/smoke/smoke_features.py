"""
Feature-layer smoke test — validate the external feature API seam end-to-end
WITHOUT a live API (subclasses FeatureAPI to serve values in-process).

Run:  ./venv/bin/python scripts/smoke/smoke_features.py

Checks:
  1. A feature-reading strategy (`TopByFeature`, a fixture) reads
     `ctx.feature(name)` and holds the top names by the
     feature; every query is made AS OF the current bar (never the future), and
     only on rebalance bars.
  2. A strategy that never calls `ctx.feature(...)` makes zero API calls.
Nothing here touches the network or any file.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from btinfra.data.features import FeatureAPI
from btinfra.engine import BacktestEngine, Panel
from btinfra.execution import BpsSlippage, ZeroCostModel

from _fixtures import BuyAndHold, TopByFeature  # scripts/smoke/_fixtures.py

SYMS = ["A", "B", "C", "D"]
CAPITAL = 1_000_000.0
SCORES = {"A": 4.0, "B": 3.0, "C": 2.0, "D": 1.0}  # constant → top-2 = A, B


class FakeFeatureAPI(FeatureAPI):
    """In-process stand-in: records every (symbol, t) queried, no HTTP."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, pd.Timestamp]] = []

    def value(self, name: str, symbol: str, t: pd.Timestamp) -> float:
        self.calls.append((symbol, t))
        return SCORES[symbol]


def synthetic_panel(n_bars: int = 8) -> Panel:
    """A tiny daily panel with flat, distinct per-symbol prices."""
    timeline = pd.DatetimeIndex(pd.date_range("2021-01-04", periods=n_bars, freq="B"))
    prices = {"A": 100.0, "B": 200.0, "C": 300.0, "D": 400.0}
    closes = pd.DataFrame({s: np.full(n_bars, prices[s]) for s in SYMS}, index=timeline)
    return Panel(
        symbols=list(SYMS),
        timeline=timeline,
        opens=closes.copy(),
        highs=closes.copy(),
        lows=closes.copy(),
        closes=closes.copy(),
        volumes=pd.DataFrame({s: np.full(n_bars, 1000) for s in SYMS}, index=timeline),
    )


def hr(title: str) -> None:
    print(f"\n{'=' * 4} {title} {'=' * 4}")


def main() -> None:
    panel = synthetic_panel()
    eng = BacktestEngine(cost_model=ZeroCostModel(), slippage=BpsSlippage(0.0))
    bars = set(panel.timeline)

    # ---- 1. a feature-reading strategy queries the API per rebalance ----
    hr("1. TopByFeature picks top names by the feature")
    api = FakeFeatureAPI()
    res = eng.run(
        TopByFeature(feature="score", top_k=2),
        panel, CAPITAL, api,
    )
    print(res.summary())
    held = set(res.trades["symbol"])
    assert held == {"A", "B"}, held
    # Every query was as-of a real bar (never the future):
    assert all(t in bars for _, t in api.calls), "a query used a non-bar timestamp"
    # 8 daily bars in one month → ONE rebalance → 4 symbols queried, not 8×4:
    assert len(api.calls) == len(SYMS), f"expected {len(SYMS)} queries, got {len(api.calls)}"
    print(f"  ✓ held top-2 = {sorted(held)}; {len(api.calls)} queries, all as-of a bar")

    # ---- 2. a non-feature strategy makes zero API calls -----------------
    hr("2. strategy that ignores features never calls the API")
    api2 = FakeFeatureAPI()
    res_bh = eng.run(BuyAndHold("A"), panel, CAPITAL, api2)
    assert res_bh.n_trades == 1
    assert api2.calls == [], api2.calls
    print("  ✓ BuyAndHold ran; 0 feature API calls")

    print("\nFEATURES SMOKE OK ✅")


if __name__ == "__main__":
    main()
