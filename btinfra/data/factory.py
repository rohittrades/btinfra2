"""Data-source factory — turns a config into a `DataSource`.

btinfra's price data comes from the **liveohlc API only** (`"api"`, the default);
there is no parquet fallback. `LocalParquetSource` remains available for explicit
opt-in (`"local"`) — e.g. offline data-integrity checks — but nothing selects it
automatically. `"kite"` is the future direct-Kite path.
"""

from __future__ import annotations

from .base import DataSource
from .api import ApiSource
from .local import LocalParquetSource
from .kite import KiteSource


def make_source(
    name: str = "api",
    *,
    base_url: str | None = None,
    instrument_type: str = "stock",
    mode: str = "default",
    exclude: list[str] | None = None,
    data_root: str | None = None,
) -> DataSource:
    name = name.lower()
    if name == "api":
        return ApiSource(
            base_url=base_url, type=instrument_type, mode=mode, exclude=exclude,
        )
    if name == "local":
        return LocalParquetSource(data_root=data_root)
    if name == "kite":
        return KiteSource()
    raise ValueError(f"unknown data source '{name}' (expected 'api', 'local', or 'kite')")
