"""
The `DataSource` abstraction — btinfra's single seam between "where bars come
from" and everything downstream (engine, strategies, metrics).

Two concrete implementations live alongside this module:
  - `LocalParquetSource`  reads the on-disk parquet store (use this now).
  - `KiteSource`          fetches live from Kite Connect (future toggle).

Both return the SAME canonical shape, so swapping them is a one-line config
change and the rest of the system never knows the difference.

Canonical bar frame (what every `DataSource.get(...)` returns)
--------------------------------------------------------------
  - index   : DatetimeIndex named "datetime", naive IST wall-clock, ascending,
              unique.
  - columns : open, high, low, close (float64), volume (int64).
  - Empty result is a zero-row frame WITH these columns/index (never None).
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable

import pandas as pd

from ..config import INTERVAL_DAY, OHLCV_COLS


class DataNotFound(Exception):
    """No data exists at all for the requested symbol+interval (vs. an empty
    range, which returns an empty frame)."""


def empty_bars() -> pd.DataFrame:
    """A correctly-typed, zero-row canonical bar frame."""
    idx = pd.DatetimeIndex([], name="datetime")
    df = pd.DataFrame(
        {
            "open": pd.Series(dtype="float64"),
            "high": pd.Series(dtype="float64"),
            "low": pd.Series(dtype="float64"),
            "close": pd.Series(dtype="float64"),
            "volume": pd.Series(dtype="int64"),
        },
        index=idx,
    )
    return df[OHLCV_COLS]


def canonical_frame(df: pd.DataFrame, interval: str) -> pd.DataFrame:
    """Normalise a raw bar frame (any source) into the canonical shape.

    Every `DataSource` funnels its rows through here, so "canonical" has exactly
    one definition rather than one per source. Expects a `datetime` COLUMN plus
    the five OHLCV columns; returns the frame indexed by `datetime`.

    Day bars are normalised to midnight first: the shared store carries stray
    intraday stamps on some symbols' day bars (e.g. COALINDIA/ONGC), and left
    as-is each mis-stamped bar lands on its own slot in the master timeline and
    fragments cross-sectional alignment. The sort+dedup then keeps the earliest
    (true midnight) row per date.

    **Bars with a non-positive price are dropped here**, which is the one place
    that guarantees nothing downstream can ever trade one. Kite's intraday
    history serves runs of `0.00` for sessions it has no data for, and a lot can
    then "exit" at ₹0.00, because `entry_candidates()` and the engine's
    `np.isfinite` tests both read `0.00` as a tradeable price (it is finite).
    The store itself is corrected by livedf (`livedf/DEFECTS.md`), so in normal
    operation this drops nothing; it is here so that a fabricated fill is
    unrepresentable rather than merely unlikely. A dropped bar is absent, so `Panel.build`'s
    `concat` turns it into NaN and the engine reads it as "did not trade" —
    which is the truth.
    """
    if df.empty:
        return empty_bars()
    df = df.copy()
    df["datetime"] = pd.to_datetime(df["datetime"])
    if interval == INTERVAL_DAY:
        df["datetime"] = df["datetime"].dt.normalize()
    price_cols = [c for c in ("open", "high", "low", "close") if c in df.columns]
    if price_cols:
        df = df[(df[price_cols] > 0).all(axis=1)]
        if df.empty:
            return empty_bars()
    df = (
        df.sort_values("datetime")
        .drop_duplicates(subset=["datetime"], keep="first")
        .set_index("datetime")
    )
    df.index.name = "datetime"
    df["volume"] = df["volume"].astype("int64")
    return df[OHLCV_COLS]


@runtime_checkable
class DataSource(Protocol):
    """Anything that can serve OHLCV bars for a symbol+interval over a range."""

    def has(self, symbol: str, interval: str) -> bool:
        """Cheap existence check: is *any* data present for this symbol+interval?"""
        ...

    def get(
        self,
        symbol: str,
        interval: str,
        start: datetime,
        end: datetime,
    ) -> pd.DataFrame:
        """Return the canonical bar frame for `symbol`/`interval` where each
        bar's own timestamp satisfies `start <= datetime <= end` (inclusive).

        Raises `DataNotFound` if nothing exists for the symbol+interval.
        Returns an empty (but correctly-typed) frame if data exists but no bar
        falls in the range.
        """
        ...
