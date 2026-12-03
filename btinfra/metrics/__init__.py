"""Metrics layer — scores the EQUITY CURVE (CAGR, Sharpe, Sortino, drawdown,
Calmar) via `compute_metrics`, the TRADES of a strategy's own trade log in R via
`trade_metrics` / `trade_breakdown`, and a plain price series (e.g. buy-and-hold)
via `price_curve_stats`; plus an optional quantstats HTML tearsheet.
"""

from __future__ import annotations

from .metrics import PerformanceMetrics, compute_metrics, price_curve_stats
from .report import html_tearsheet
from .trades import trade_breakdown, trade_metrics

__all__ = [
    "PerformanceMetrics", "compute_metrics", "price_curve_stats", "html_tearsheet",
    "trade_metrics", "trade_breakdown",
]
