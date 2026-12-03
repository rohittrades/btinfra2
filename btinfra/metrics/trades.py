"""
Trade-level metrics from a strategy's own trade log (one row per trade/lot).

`compute_metrics` scores the equity curve; this scores the trades, in units of
R (P&L divided by the amount put at risk at entry). It needs a log with at least
these columns, which `Strategy.finalize` produces for strategies that keep one
(e.g. `tp_zone_long`'s `lots`):

    entry_ts, exit_ts, exit_reason, bars_held, pnl_net, r_gross, r_net

`r_gross` is before charges (slippage included), `r_net` after them.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

REQUIRED = ("entry_ts", "exit_ts", "exit_reason", "bars_held", "pnl_net", "r_gross", "r_net")


def _check(log: pd.DataFrame) -> None:
    missing = [c for c in REQUIRED if c not in log.columns]
    if missing:
        raise ValueError(f"trade log is missing {missing}")


def _longest_run(flags: np.ndarray) -> int:
    best = run = 0
    for f in flags:
        run = run + 1 if f else 0
        best = max(best, run)
    return best


def trade_metrics(log: pd.DataFrame) -> dict:
    """Headline trade stats. Losing streaks follow exit order."""
    _check(log)
    n = len(log)
    if n == 0:
        return {"n_trades": 0}
    r = log["r_net"].astype(float)
    wins, losses = r[r > 0], r[r <= 0]
    gains = log.loc[log["pnl_net"] > 0, "pnl_net"].sum()
    pains = -log.loc[log["pnl_net"] < 0, "pnl_net"].sum()
    by_exit = log.sort_values("exit_ts")
    return {
        "n_trades": n,
        "win_rate": float((r > 0).mean()),
        "avg_r_gross": float(log["r_gross"].mean()),
        "avg_r_net": float(r.mean()),            # = expectancy per trade, in R
        "total_r_net": float(r.sum()),
        "avg_win_r": float(wins.mean()) if len(wins) else float("nan"),
        "avg_loss_r": float(losses.mean()) if len(losses) else float("nan"),
        "profit_factor": float(gains / pains) if pains > 0 else float("nan"),
        "pnl_net": float(log["pnl_net"].sum()),
        "max_losing_streak": _longest_run((by_exit["r_net"] <= 0).to_numpy()),
        "median_bars_held": float(log["bars_held"].median()),
        "exit_reasons": {k: int(v) for k, v in log["exit_reason"].value_counts().items()},
    }


def trade_breakdown(log: pd.DataFrame, by: str | pd.Series) -> pd.DataFrame:
    """Count, win rate and average/total R per group of `by` (a column name or a
    Series aligned to the log). Missing group values show as "-"."""
    _check(log)
    key = log[by] if isinstance(by, str) else by
    key = key.astype("object").where(key.notna(), "-")
    g = log.assign(_k=key.to_numpy(), _win=log["r_net"] > 0).groupby("_k", sort=True)
    out = pd.DataFrame({
        "n": g.size(),
        "win_rate": g["_win"].mean(),
        "avg_r_gross": g["r_gross"].mean(),
        "avg_r_net": g["r_net"].mean(),
        "total_r_net": g["r_net"].sum(),
    })
    out.index.name = by if isinstance(by, str) else (by.name or "group")
    return out
