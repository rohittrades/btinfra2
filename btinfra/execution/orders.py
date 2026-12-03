"""Order, FillRequest and Fill — the atoms that move between strategy intent and
portfolio state.

An `Order` is market-only and fills at the next bar's open. A `FillRequest` is
the explicit alternative: a strategy that manages its own exit levels (resting
stops and targets) names the price, and the engine fills it on the current bar
(see `Strategy.pop_fills`)."""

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
class FillRequest:
    """An instruction to fill `quantity` shares of `symbol` at `price` on the
    CURRENT bar, returned from `Strategy.pop_fills()`. Signed like `Order`.

    The price must be one the bar actually traded, i.e. within its low–high
    range; the engine raises otherwise. Slippage and costs still apply on top.
    `tag` is free text carried through to the fill and the trade blotter (e.g.
    a lot id), so a strategy can join its own trade log to the costs paid.
    """

    symbol: str
    quantity: int
    price: float
    tag: str | None = None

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
    tag: str | None = None  # from the FillRequest, if any

    @property
    def side(self) -> str:
        return "buy" if self.quantity > 0 else "sell"

    @property
    def value(self) -> float:
        """Signed cash impact of the trade leg itself (excl. costs)."""
        return self.quantity * self.price
