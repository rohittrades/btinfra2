"""Order and Fill — the atoms that move between strategy intent and portfolio
state. v1 is market-only; limit/stop order types are a later addition."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Order:
    """An intent to trade `quantity` shares of `symbol` at the next bar's open.
    Signed: quantity > 0 is a buy, quantity < 0 is a sell/short."""

    symbol: str
    quantity: int

    @property
    def side(self) -> str:
        return "buy" if self.quantity > 0 else "sell"


@dataclass(frozen=True)
class Fill:
    """A realised trade: `quantity` shares of `symbol` filled at `price`,
    incurring `cost` (all transaction charges, in rupees) at time `t`."""

    t: Any  # pd.Timestamp
    symbol: str
    quantity: int
    price: float
    cost: float

    @property
    def side(self) -> str:
        return "buy" if self.quantity > 0 else "sell"

    @property
    def value(self) -> float:
        """Signed cash impact of the trade leg itself (excl. costs)."""
        return self.quantity * self.price
