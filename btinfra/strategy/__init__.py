"""Strategy layer: the base class, the bar context a strategy sees, and the
registry that lets a `RunConfig` name a strategy.

No strategies ship with this repo. Subclass `Strategy`, decorate it with
`@register("<name>")`, and it becomes runnable as `RunConfig(strategy="<name>")`.
"""

from __future__ import annotations

from .base import BarContext, Strategy
from .registry import STRATEGIES, available, build, register

__all__ = [
    "Strategy", "BarContext",
    "register", "build", "available", "STRATEGIES",
]
