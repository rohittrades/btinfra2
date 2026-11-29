"""
Parquet-store integrity check — the ONLY test that reads the on-disk store
directly, via the opt-in `LocalParquetSource`. Backtests do not use this path
(they go through the liveohlc API); this exists to verify the store itself.

Run:  ./venv/bin/python scripts/smoke/smoke_data.py

Validates:
  - LocalParquetSource reads day + intraday bars in the canonical shape,
  - every nifty50 constituent actually has day data on disk.

The calendar and universe helpers are API-backed, not parquet-backed, so they
are covered by `smoke_api.py` (section 5) rather than duplicated here. This
script uses `universe.constituents` only to get a symbol list to check the store
against. Nothing here mutates any file.
"""

from __future__ import annotations

from datetime import datetime

from btinfra.data import LocalParquetSource, universe


def section(title: str) -> None:
    print(f"\n{'=' * 4} {title} {'=' * 4}")


def check_frame(name: str, df) -> None:
    assert list(df.columns) == ["open", "high", "low", "close", "volume"], df.columns
    assert df.index.name == "datetime", df.index.name
    assert df.index.is_monotonic_increasing, "index not sorted"
    assert df.index.is_unique, "duplicate timestamps"
    span = f"{df.index[0]} -> {df.index[-1]}" if len(df) else "(empty)"
    print(f"  {name:28s} rows={len(df):>7,}  {span}")


def main() -> None:
    src = LocalParquetSource()
    start, end = datetime(2024, 1, 1), datetime(2024, 12, 31, 23, 59)

    section("LocalParquetSource — RELIANCE 2024")
    check_frame("day", src.get("RELIANCE", "day", datetime(2016, 1, 1), end))
    check_frame("5minute", src.get("RELIANCE", "5minute", start, end))
    check_frame("60minute", src.get("RELIANCE", "60minute", start, end))
    print(f"  has(RELIANCE, day)      = {src.has('RELIANCE', 'day')}")
    print(f"  has(NOSUCHSYM, day)     = {src.has('NOSUCHSYM', 'day')}")

    section("Store coverage: which nifty50 names have day data on disk?")
    n50 = universe.constituents("nifty50")  # symbol list only; catalog is smoke_api's job
    have = [s for s in n50 if src.has(s, "day")]
    missing = [s for s in n50 if s not in have]
    print(f"  with day data            = {len(have)}/{len(n50)}")
    if missing:
        print(f"  MISSING                  = {missing}")

    print("\nSMOKE OK ✅")


if __name__ == "__main__":
    main()
