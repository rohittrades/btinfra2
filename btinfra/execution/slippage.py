"""
Slippage models — the gap between the reference price (next-bar open) and the
price you actually get. Kept separate from transaction costs: costs are
brokerage/taxes (unavoidable), slippage is market-impact/spread (a modelling
choice).

Default is 0 bps so the baseline is honest and friction is added knowingly.
`BpsSlippage(bps=2)` moves fills 2 bps against you (buys up, sells down).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@runtime_checkable
class SlippageModel(Protocol):
    def fill_price(self, side: str, ref_price: float) -> float:
        ...


@dataclass(frozen=True)
class BpsSlippage:
    bps: float = 0.0

    def fill_price(self, side: str, ref_price: float) -> float:
        adj = self.bps / 1e4
        return ref_price * (1 + adj) if side == "buy" else ref_price * (1 - adj)
