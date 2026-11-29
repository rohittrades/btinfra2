"""
`LocalParquetSource` — reads the on-disk partitioned parquet OHLCV store laid
down by `kitedataloader`. This is the default data source (offline backtests).

The on-disk layout / schema is the authoritative contract in
`<kitedataloader>/SCHEMA.md`:

    DATA_ROOT/day/symbol=<S>/part.parquet                     # 1 file / symbol
    DATA_ROOT/<intraday>/symbol=<S>/year=<YYYY>/part.parquet  # 1 file / sym-year

Every file: columns [datetime (naive IST), open, high, low, close, volume],
sorted ascending, de-duplicated, zstd-compressed.

This is a deliberately slim reader (mirrors liveohlc/src/loader.py) so btinfra
stays self-contained; SCHEMA.md remains the shared source of truth.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
import pyarrow.dataset as ds

from ..config import DATA_ROOT, INTERVAL_DAY, ON_DISK_INTERVALS
from .base import DataNotFound, canonical_frame, empty_bars

_READ_COLS: list[str] = ["datetime", "open", "high", "low", "close", "volume"]


class LocalParquetSource:
    """Reads OHLCV bars from the local parquet store. Implements `DataSource`."""

    def __init__(self, data_root: Path | str | None = None) -> None:
        self.data_root: Path = Path(data_root) if data_root is not None else DATA_ROOT

    # -- path helpers -------------------------------------------------------
    def _day_path(self, symbol: str) -> Path:
        return self.data_root / INTERVAL_DAY / f"symbol={symbol}" / "part.parquet"

    def _intraday_year_path(self, symbol: str, interval: str, year: int) -> Path:
        return (
            self.data_root
            / interval
            / f"symbol={symbol}"
            / f"year={year}"
            / "part.parquet"
        )

    @staticmethod
    def _validate_interval(interval: str) -> None:
        if interval not in ON_DISK_INTERVALS:
            raise ValueError(
                f"Interval '{interval}' is not an on-disk interval. "
                f"Available: {ON_DISK_INTERVALS}."
            )

    # -- DataSource API -----------------------------------------------------
    def has(self, symbol: str, interval: str) -> bool:
        self._validate_interval(interval)
        if interval == INTERVAL_DAY:
            return self._day_path(symbol).exists()
        sym_dir = self.data_root / interval / f"symbol={symbol}"
        if not sym_dir.is_dir():
            return False
        return any(
            (child / "part.parquet").exists()
            for child in sym_dir.iterdir()
            if child.is_dir() and child.name.startswith("year=")
        )

    def get(
        self,
        symbol: str,
        interval: str,
        start: datetime,
        end: datetime,
    ) -> pd.DataFrame:
        self._validate_interval(interval)
        if start > end:
            raise ValueError(f"start {start.isoformat()} is after end {end.isoformat()}")

        if interval == INTERVAL_DAY:
            path = self._day_path(symbol)
            if not path.exists():
                raise DataNotFound(f"No daily data for symbol={symbol} at {path}")
            paths = [path]
        else:
            paths = [
                p
                for y in range(start.year, end.year + 1)
                if (p := self._intraday_year_path(symbol, interval, y)).exists()
            ]
            if not paths:
                sym_dir = self.data_root / interval / f"symbol={symbol}"
                if not sym_dir.is_dir():
                    raise DataNotFound(
                        f"No {interval} data for symbol={symbol} (no dir at {sym_dir})"
                    )
                # Dir exists but no year overlaps the request: legal empty result.
                return empty_bars()

        # Push the datetime bound into pyarrow so we only decode rows we need.
        dataset = ds.dataset([str(p) for p in paths], format="parquet")
        dt = ds.field("datetime")
        table = dataset.to_table(columns=_READ_COLS, filter=(dt >= start) & (dt <= end))
        df = table.to_pandas()

        return canonical_frame(df, interval)
