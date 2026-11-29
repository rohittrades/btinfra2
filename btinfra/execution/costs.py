"""
Transaction-cost models. This is where backtest realism lives: get costs wrong
and an intraday strategy looks profitable when it isn't.

`IndianEquityCostModel` encodes the Zerodha discount-broker schedule for NSE
equity, with delivery (CNC) and intraday (MIS) variants. Rates are the
as-of-2024 published schedule and are all overridable via the dataclass fields.

Charged per fill *leg* (one buy or one sell). Components:
  brokerage  delivery ₹0 · intraday min(0.03%, ₹20) per order
  STT        delivery 0.1% both sides · intraday 0.025% sell side only
  exch txn   NSE 0.00297% both sides
  SEBI       ₹10 per crore (0.0001%) both sides
  GST        18% on (brokerage + exch txn + SEBI)
  stamp duty delivery 0.015% buy side · intraday 0.003% buy side
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@runtime_checkable
class CostModel(Protocol):
    def charge(self, side: str, quantity: int, price: float) -> float:
        """Total transaction cost (rupees) for one fill leg."""
        ...


@dataclass(frozen=True)
class IndianEquityCostModel:
    product: str = "delivery"  # "delivery" (CNC) or "intraday" (MIS)
    brokerage_pct: float = 0.0003  # 0.03% (intraday only)
    brokerage_cap: float = 20.0  # ₹ per order (intraday only)
    exch_txn_pct: float = 0.0000297  # NSE 0.00297%
    sebi_pct: float = 0.000001  # ₹10 per crore
    gst_pct: float = 0.18
    # product-specific rates (defaults filled in __post_init__ if left as -1)
    stt_delivery: float = 0.001  # 0.1% both sides
    stt_intraday_sell: float = 0.00025  # 0.025% sell only
    stamp_delivery_buy: float = 0.00015  # 0.015% buy only
    stamp_intraday_buy: float = 0.00003  # 0.003% buy only

    def __post_init__(self) -> None:
        if self.product not in ("delivery", "intraday"):
            raise ValueError(f"product must be 'delivery' or 'intraday', got {self.product!r}")

    # -- convenience constructors ------------------------------------------
    @classmethod
    def delivery(cls, **kw) -> "IndianEquityCostModel":
        return cls(product="delivery", **kw)

    @classmethod
    def intraday(cls, **kw) -> "IndianEquityCostModel":
        return cls(product="intraday", **kw)

    # -- cost calc ----------------------------------------------------------
    def breakdown(self, side: str, quantity: int, price: float) -> dict[str, float]:
        turnover = abs(quantity) * price
        if turnover <= 0:
            return {k: 0.0 for k in
                    ("brokerage", "stt", "exch_txn", "sebi", "gst", "stamp", "total")}
        is_buy = side == "buy"

        if self.product == "delivery":
            brokerage = 0.0
            stt = self.stt_delivery * turnover
            stamp = self.stamp_delivery_buy * turnover if is_buy else 0.0
        else:  # intraday
            brokerage = min(self.brokerage_pct * turnover, self.brokerage_cap)
            stt = 0.0 if is_buy else self.stt_intraday_sell * turnover
            stamp = self.stamp_intraday_buy * turnover if is_buy else 0.0

        exch_txn = self.exch_txn_pct * turnover
        sebi = self.sebi_pct * turnover
        gst = self.gst_pct * (brokerage + exch_txn + sebi)
        total = brokerage + stt + exch_txn + sebi + gst + stamp
        return {
            "brokerage": brokerage, "stt": stt, "exch_txn": exch_txn,
            "sebi": sebi, "gst": gst, "stamp": stamp, "total": total,
        }

    def charge(self, side: str, quantity: int, price: float) -> float:
        return self.breakdown(side, quantity, price)["total"]


@dataclass(frozen=True)
class ZeroCostModel:
    """Frictionless model — useful for isolating engine logic in tests."""

    def charge(self, side: str, quantity: int, price: float) -> float:
        return 0.0
