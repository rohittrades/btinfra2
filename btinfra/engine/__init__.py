"""Engine layer: the aligned panel, the event-driven loop, and its result."""

from __future__ import annotations

from .panel import Panel
from .engine import BacktestEngine
from .result import BacktestResult

__all__ = ["Panel", "BacktestEngine", "BacktestResult"]
