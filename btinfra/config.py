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

# --------------------------------------------------------------------------
# The backtest timeline, and the holdout
# --------------------------------------------------------------------------
# Kite intraday history starts 2015-02-02 (checked 2026-12-03: the first
# 60minute and 5minute bar of every sample50 stock). Day bars reach back to
# 2008, but intraday is the binding constraint, so the whole repo works on
# 2015 onwards and nothing claims a longer record.
#
# THE LAST THREE YEARS ARE A HOLDOUT. Tune on `tune`, and leave `holdout`
# untouched until a strategy is finished: every look at it spends it.
BACKTEST_START: str = "2015-01-01"  # first intraday bar is 2015-02-02
HOLDOUT_START: str = "2023-01-01"  # tuning ends the day before
BACKTEST_END: str = "2026-12-31"  # the store ends 2026-12-02

PHASES: dict[str, tuple[str, str]] = {
    # 2015-2022: eight complete calendar years, for fitting anything at all
    "tune": (BACKTEST_START, "2022-12-31"),
    # 2023-2025 complete plus 2026 so far: the golden test, run ONCE at the end
    "holdout": (HOLDOUT_START, BACKTEST_END),
    # both, for work that fits nothing — engine checks, data integrity, coverage
    "all": (BACKTEST_START, BACKTEST_END),
}


def phase_window(phase: str) -> tuple[str, str]:
    """(start, end) for "tune", "holdout" or "all". Raises on anything else, so
    a typo cannot silently widen a run into the holdout."""
    if phase not in PHASES:
        raise ValueError(f"unknown phase '{phase}' (expected one of {sorted(PHASES)})")
    return PHASES[phase]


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
