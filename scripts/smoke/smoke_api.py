"""
API data-source smoke test. Requires the liveohlc API running at
LIVEOHLC_BASE_URL (default http://127.0.0.1:8765).

Run:  ./venv/bin/python scripts/smoke/smoke_api.py

Checks:
  1. ApiSource returns the SAME bars as reading parquet directly (so switching
     the source to the API changed the plumbing, not the numbers).
  2. ApiSource normalizes the COALINDIA day-stamp quirk to midnight.
  3. A full backtest via source="api" matches source="local".
  4. The API's unique powers: fetch an index, and an equal-weight synthetic index.
"""

from __future__ import annotations

from datetime import datetime

import btinfra as bt
from btinfra.data import ApiSource, LocalParquetSource
from btinfra.strategy import register

from _fixtures import BuyAndHold  # scripts/smoke/_fixtures.py

# bt.run() builds strategies by registry name; register the fixture for this test only.
SMOKE_BH = "_smoke_buy_and_hold"
register(SMOKE_BH)(BuyAndHold)

START, END = datetime(2023, 1, 1), datetime(2023, 12, 31, 23, 59)


def hr(t):
    print(f"\n{'=' * 4} {t} {'=' * 4}")


def same_frame(a, b, tol=1e-6):
    assert list(a.index) == list(b.index), "index mismatch"
    assert list(a.columns) == list(b.columns), "column mismatch"
    diff = (a[["open", "high", "low", "close"]] - b[["open", "high", "low", "close"]]).abs().to_numpy().max()
    vol_ok = (a["volume"] == b["volume"]).all()
    return diff <= tol and vol_ok, diff


def main() -> None:
    api = ApiSource(type="stock")
    loc = LocalParquetSource()

    hr("1. API bars == parquet bars (RELIANCE)")
    # 60minute, not 5minute: the 2026-12-04 store rebuild refetched at maximal
    # range and no longer holds 5minute at all (see nse_universe/TODO).
    for interval in ("day", "60minute"):
        a = api.get("RELIANCE", interval, START, END)
        b = loc.get("RELIANCE", interval, START, END)
        ok, diff = same_frame(a, b)
        print(f"  {interval:8s} api rows={len(a):>6,}  parquet rows={len(b):>6,}  "
              f"max|Δprice|={diff:.2e}  match={ok}")
        assert ok, f"{interval} mismatch"

    hr("2. COALINDIA day stamps normalized via API")
    c = api.get("COALINDIA", "day", datetime(2018, 1, 1), datetime(2024, 12, 31))
    times = {t.strftime("%H:%M:%S") for t in c.index.time}
    print(f"  distinct times in index: {times}")
    assert times == {"00:00:00"}, times
    print("  ✓ all midnight")

    hr("3. Full backtest: source='api' == source='local'")
    common = dict(strategy=SMOKE_BH, symbols=["RELIANCE"], interval="day",
                  start="2020-01-01", end="2024-12-31", persist=False)
    r_api = bt.run(bt.RunConfig(name="api", source="api", **common))
    r_loc = bt.run(bt.RunConfig(name="loc", source="local", **common))
    print(f"  final equity  api={r_api.result.final_equity:,.2f}  "
          f"local={r_loc.result.final_equity:,.2f}")
    assert abs(r_api.result.final_equity - r_loc.result.final_equity) < 1e-4
    print("  ✓ identical")

    hr("4. API-only powers: index + equal-weight synthetic index")
    idx_ew = ApiSource(type="index", mode="equalwt").get("NIFTY50", "day", START, END)
    print(f"  NIFTY50 equal-weight index: {len(idx_ew):,} daily bars")
    print(idx_ew.head(2).to_string())
    # And run a backtest treating that synthetic index as one instrument:
    r_idx = bt.run(bt.RunConfig(
        name="nifty50_ew_index", strategy=SMOKE_BH,
        symbols=["NIFTY50"], source="api", instrument_type="index", mode="equalwt",
        interval="day", start="2020-01-01", end="2024-12-31", persist=False,
    ))
    print(f"  buy&hold the EW index: total return {r_idx.metrics.total_return*100:,.1f}%")

    hr("5. Catalog via API (/constituents, /tradable-days)")
    from btinfra.data import calendar, universe
    idxs = universe.available_indices()
    n50 = universe.constituents("nifty50")  # friendly name normalizes to NIFTY50
    print(f"  indices available     : {len(idxs)}  e.g. {idxs[:4]}")
    print(f"  nifty50 constituents  : {len(n50)}  (e.g. {', '.join(n50[:4])} ...)")
    days_2024 = calendar.trading_days("2024-01-01", "2024-12-31")
    lo, hi = calendar.calendar_bounds()
    print(f"  trading days 2024     : {len(days_2024)}   calendar span: {lo.date()} -> {hi.date()}")
    assert len(n50) == 50, len(n50)
    assert not calendar.is_trading_day("2024-01-26"), "Republic Day should be a holiday"
    print("  ✓ constituents + calendar served by the API")

    print("\nAPI SMOKE OK ✅")


if __name__ == "__main__":
    main()
