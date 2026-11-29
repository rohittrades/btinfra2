"""Metrics layer — scores the EQUITY CURVE (CAGR, Sharpe, Sortino, drawdown,
Calmar) via `compute_metrics`, plus an optional quantstats HTML tearsheet.
"""

from __future__ import annotations

from .metrics import PerformanceMetrics, compute_metrics
from .report import html_tearsheet

__all__ = ["PerformanceMetrics", "compute_metrics", "html_tearsheet"]
