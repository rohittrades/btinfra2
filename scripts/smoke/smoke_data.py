"""
Parquet-store integrity check — the ONLY test that reads the on-disk store
directly, via the opt-in `LocalParquetSource`. Backtests do not use this path
(they go through the liveohlc API); this exists to verify the store itself.

Run:  ./venv/bin/python scripts/smoke/smoke_data.py

Validates:
  - LocalParquetSource reads day + intraday bars in the canonical shape,
  - every stock the cohort universe can trade has day AND 60minute data on disk.

Coverage is checked against `cohorts`, not `universe.constituents("nifty50")`:
the latter returns *current* membership, which is the wrong question for a
point-in-time backtest — a 2015 cohort name that has since left the index still
needs its bars. Nothing here mutates any file.

The store holds `day` + `60minute` only; `5minute` was dropped in the 2026-12-04
rebuild because the study needs hourly and daily. It is reported as absent
rather than asserted, so this check comes back on its own if it is refetched.
"""

from __future__ import annotations

from datetime import datetime

from btinfra.data import DataNotFound, LocalParquetSource, cohorts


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
    check_frame("day", src.get("RELIANCE", "day", datetime(2000, 1, 1), end))
    check_frame("60minute", src.get("RELIANCE", "60minute", start, end))
    try:
        check_frame("5minute", src.get("RELIANCE", "5minute", start, end))
    except DataNotFound:
        print("  5minute                      absent (dropped in the 2026-12-04 "
              "rebuild; expected)")
    print(f"  has(RELIANCE, day)      = {src.has('RELIANCE', 'day')}")
    print(f"  has(NOSUCHSYM, day)     = {src.has('NOSUCHSYM', 'day')}")

    section("Store coverage: every tradable cohort stock, day + 60minute")
    tradable, excluded = cohorts.backtestable()
    syms = [str(m.tradingsymbol) for m in tradable]
    for interval in ("day", "60minute"):
        missing = [s for s in syms if not src.has(s, interval)]
        print(f"  with {interval:9} data        = {len(syms) - len(missing)}/{len(syms)}")
        assert not missing, f"{interval} missing for {missing}"
    print(f"  known exclusions         = {len(excluded)} "
          f"({', '.join(m.symbol for m, _ in excluded)}) — no price data, by design")

    print("\nSMOKE OK ✅")


if __name__ == "__main__":
    main()
