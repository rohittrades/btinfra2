"""
A tiny strategy registry so a run can be described entirely by config
(`strategy="my_strategy"`, `strategy_params={...}`) and rebuilt from it —
which is what makes a `RunConfig` reproducible from JSON alone.
"""

from __future__ import annotations

from typing import Type

from .base import Strategy

STRATEGIES: dict[str, Type[Strategy]] = {}


def register(name: str):
    def deco(cls: Type[Strategy]) -> Type[Strategy]:
        if name in STRATEGIES:
            raise ValueError(f"strategy name '{name}' already registered")
        STRATEGIES[name] = cls
        return cls

    return deco


def build(name: str, **params) -> Strategy:
    if name not in STRATEGIES:
        raise KeyError(f"unknown strategy '{name}'. Registered: {sorted(STRATEGIES)}")
    return STRATEGIES[name](**params)


def available() -> list[str]:
    return sorted(STRATEGIES)
