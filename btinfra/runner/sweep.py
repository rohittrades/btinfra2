"""
Parameter sweep (P5-lite) — run a strategy across a grid of `strategy_params`
and collect the metrics into a tidy DataFrame for comparison. Reuses `run()`, so
each grid point is a full, honest backtest (not a shortcut).
"""

from __future__ import annotations

import itertools
from dataclasses import replace

import pandas as pd

from ..metrics.metrics import PerformanceMetrics
from .config import RunConfig
from .runner import run


def sweep(
    base: RunConfig,
    grid: dict[str, list],
    *,
    persist_each: bool = False,
    sort_by: str = "sharpe",
) -> pd.DataFrame:
    """Cartesian-product `grid` over `base.strategy_params`. Returns one row per
    combination with the params plus headline metrics, sorted by `sort_by`."""
    keys = list(grid)
    rows = []
    for combo in itertools.product(*(grid[k] for k in keys)):
        params = {**base.strategy_params, **dict(zip(keys, combo))}
        cfg = replace(
            base,
            strategy_params=params,
            name=f"{base.name}_" + "_".join(f"{k}{v}" for k, v in zip(keys, combo)),
            persist=persist_each,
        )
        m: PerformanceMetrics = run(cfg).metrics
        rows.append({
            **dict(zip(keys, combo)),
            "cagr": m.cagr, "ann_vol": m.ann_vol, "sharpe": m.sharpe,
            "max_drawdown": m.max_drawdown, "calmar": m.calmar,
            "total_return": m.total_return, "n_fills": m.n_fills,
        })
    df = pd.DataFrame(rows)
    if sort_by in df.columns:
        df = df.sort_values(sort_by, ascending=False).reset_index(drop=True)
    return df
