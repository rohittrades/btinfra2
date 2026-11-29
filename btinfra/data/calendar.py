"""
Trading calendar — the NSE equity session dates, via the **liveohlc API**
(`/tradable-days`). No local parquet reads: the API is the single catalog
authority.

The full calendar is fetched once and cached; range queries filter in memory.
The API derives these dates from a liquid reference symbol's day bars (every
date with a day bar is a trading day).
"""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache

import pandas as pd

from .api import fetch_tradable_days


@lru_cache(maxsize=1)
def _all_trading_days() -> pd.DatetimeIndex:
    days = fetch_tradable_days()  # full calendar, ISO date strings ascending
    idx = pd.DatetimeIndex(pd.to_datetime(days)).normalize().sort_values()
    return pd.DatetimeIndex(idx.unique(), name="date")


def trading_days(
    start: datetime | str | None = None,
    end: datetime | str | None = None,
) -> pd.DatetimeIndex:
    """Trading days within [start, end] inclusive (both optional, date-only)."""
    days = _all_trading_days()
    if start is not None:
        days = days[days >= pd.Timestamp(start).normalize()]
    if end is not None:
        days = days[days <= pd.Timestamp(end).normalize()]
    return days


def is_trading_day(day: datetime | str) -> bool:
    return pd.Timestamp(day).normalize() in _all_trading_days()


def calendar_bounds() -> tuple[pd.Timestamp, pd.Timestamp]:
    """(first, last) trading day known to the calendar."""
    days = _all_trading_days()
    return days[0], days[-1]
