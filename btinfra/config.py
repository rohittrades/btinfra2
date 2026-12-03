"""
Central configuration for btinfra (backtesting infrastructure).

Paths point at the shared SuperTrader `databases/` root. The on-disk OHLCV
store is written by `kitedataloader` and its contract is documented in
`<kitedataloader>/SCHEMA.md`. btinfra only ever *reads* that store; it never
writes into it.

Everything here is overridable via environment variables so a run can point at
a different data root (e.g. a fixture dir in tests) without code changes.
"""

from __future__ import annotations

import os
from pathlib import Path

# --------------------------------------------------------------------------
# Roots
# --------------------------------------------------------------------------
REPO_ROOT: Path = Path(__file__).resolve().parent.parent

DATABASES_ROOT: Path = Path(
    os.environ.get(
        "SUPERTRADER_DB_ROOT",
        "/Users/rohitchaudhary/SuperTrader/databases",
    )
)
# The partitioned parquet OHLCV store (kitedataloader contract).
DATA_ROOT: Path = Path(os.environ.get("DATA_ROOT", str(DATABASES_ROOT / "kite_ohlcv")))
INDEX_CONSTITUENTS_DIR: Path = DATABASES_ROOT / "index_constituents"
# The locked, bias-controlled backtest sample (see data/sample50.py). Every
# backtest in this repo draws its universe from here, not from an index list.
NSE_UNIVERSE_DIR: Path = DATABASES_ROOT / "nse_universe"
SAMPLE50_CSV: Path = Path(
    os.environ.get(
        "BTINFRA_SAMPLE50",
        str(NSE_UNIVERSE_DIR / "sample50" / "sample50_seed2010.csv"),
    )
)
TRADING_DAYS_PATH: Path = DATABASES_ROOT / "trading_calendar" / "trading_days.parquet"

# Where backtest artifacts (equity curves, trade logs, tearsheets) are written.
RESULTS_ROOT: Path = Path(os.environ.get("BTINFRA_RESULTS", str(REPO_ROOT / "results")))

# --------------------------------------------------------------------------
# Intervals (mirrors the kitedataloader SCHEMA.md contract)
# --------------------------------------------------------------------------
INTERVAL_DAY: str = "day"
INTRADAY_INTERVALS: list[str] = [
    "minute",
    "3minute",
    "5minute",
    "10minute",
    "15minute",
    "30minute",
    "60minute",
]
# Intervals the loader reads directly from parquet.
ON_DISK_INTERVALS: list[str] = [*INTRADAY_INTERVALS, INTERVAL_DAY]

# Number of regular NSE equity sessions' worth of bars, used for annualisation
# in the metrics layer. 252 trading days/year is the Indian-market convention.
TRADING_DAYS_PER_YEAR: int = 252
# Regular NSE session length: 09:15–15:30 = 375 minutes.
SESSION_MINUTES: int = 375

# Canonical OHLCV columns (order matters; matches SCHEMA.md).
OHLCV_COLS: list[str] = ["open", "high", "low", "close", "volume"]
