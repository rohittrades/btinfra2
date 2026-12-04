"""Data layer: the `DataSource` seam and its implementations, plus calendar
and universe helpers."""

from __future__ import annotations

from .base import DataNotFound, DataSource, empty_bars
from .api import ApiSource, clear_cache
from .local import LocalParquetSource
from .kite import KiteSource
from .factory import make_source
from .features import FeatureAPI
from . import calendar, cohorts, sample50, universe

__all__ = [
    "DataSource",
    "DataNotFound",
    "empty_bars",
    "ApiSource",
    "clear_cache",
    "LocalParquetSource",
    "KiteSource",
    "make_source",
    "FeatureAPI",
    "calendar",
    "cohorts",
    "sample50",
    "universe",
]
