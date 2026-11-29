"""
P2 smoke test — validate the event-driven engine, portfolio accounting, and the
Indian cost model against hand-computed expectations.

Run:  ./venv/bin/python scripts/smoke/smoke_engine.py

Checks:
  1. Buy-and-hold RELIANCE, frictionless: engine equity == manual replication,
     exactly one fill, entry fills at the *next* bar's open (look-ahead-safe).
  2. Same with Zerodha delivery costs: final == frictionless minus the single
     buy charge; reported costs == cost model's charge for that buy.
  3. Equal-weight basket of 5 names: N-position path produces N fills and equity
     equal to the sum of legs.
Nothing here mutates any file.
"""

from __future__ import annotations

from datetime import datetime

from btinfra.data import LocalParquetSource
from btinfra.engine import BacktestEngine, Panel
from btinfra.execution import BpsSlippage, IndianEquityCostModel, ZeroCostModel

from _fixtures import BuyAndHold, EqualWeightHold  # scripts/smoke/_fixtures.py

START, END = datetime(2020, 1, 1), datetime(2024, 12, 31, 23, 59)
CAPITAL = 1_000_000.0
TOL = 1e-6


def hr(title: str) -> None:
    print(f"\n{'=' * 4} {title} {'=' * 4}")


def approx(a: float, b: float, tol: float = TOL) -> bool:
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def main() -> None:
    src = LocalParquetSource()

    # ---- 1. Frictionless buy-and-hold, hand-checked ----------------------
    hr("1. Buy-and-hold RELIANCE (frictionless)")
    panel = Panel.build(src, ["RELIANCE"], "day", START, END)
    eng = BacktestEngine(cost_model=ZeroCostModel(), slippage=BpsSlippage(0.0))
    res = eng.run(BuyAndHold("RELIANCE"), panel, CAPITAL)

    close0 = float(panel.closes.iloc[0]["RELIANCE"])   # decision price (bar 0 close)
    open1 = float(panel.opens.iloc[1]["RELIANCE"])     # fill price (bar 1 open)
    close_final = float(panel.closes.iloc[-1]["RELIANCE"])
    shares = int(CAPITAL // close0)
    cash_after = CAPITAL - shares * open1
    manual_final = cash_after + shares * close_final

    print(res.summary())
    print(f"  manual: shares={shares} @ open1={open1:.2f}, final={manual_final:,.2f}")
    assert res.n_trades == 1, res.n_trades
    assert res.trades.iloc[0]["side"] == "buy"
    # entry fills on the SECOND bar, not the first:
    assert res.trades.iloc[0]["t"] == panel.timeline[1], "fill not at next-bar open"
    assert approx(res.final_equity, manual_final), (res.final_equity, manual_final)
    print("  ✓ frictionless equity matches manual; single next-bar-open fill")

    # ---- 2. With Zerodha delivery costs ----------------------------------
    hr("2. Buy-and-hold RELIANCE (Zerodha delivery)")
    cm = IndianEquityCostModel.delivery()
    res_c = BacktestEngine(cost_model=cm, slippage=BpsSlippage(0.0)).run(
        BuyAndHold("RELIANCE"), panel, CAPITAL
    )
    buy_cost = cm.charge("buy", shares, open1)
    bd = cm.breakdown("buy", shares, open1)
    print(res_c.summary())
    print("  buy-cost breakdown:", {k: round(v, 2) for k, v in bd.items()})
    assert approx(res_c.total_costs, buy_cost), (res_c.total_costs, buy_cost)
    assert approx(res_c.final_equity, manual_final - buy_cost)
    print(f"  ✓ costs applied exactly once (₹{buy_cost:,.2f}); final = frictionless − cost")

    # ---- 3. Equal-weight basket (N positions) ----------------------------
    hr("3. Equal-weight basket of 5 (N-position path)")
    names = ["RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK"]
    p5 = Panel.build(src, names, "day", START, END)
    res5 = BacktestEngine(cost_model=cm, slippage=BpsSlippage(0.0)).run(
        EqualWeightHold(names, gross=1.0), p5, CAPITAL
    )
    print(res5.summary())
    # equity at the final bar should equal cash + Σ shares_i * close_final_i
    last_close = p5.closes_ffilled().iloc[-1]
    legs = res5.cash.iloc[-1]
    per_name = {}
    for _, tr in res5.trades.iterrows():
        legs += tr["quantity"] * float(last_close[tr["symbol"]])
        per_name[tr["symbol"]] = tr["quantity"]
    print(f"  fills: {per_name}")
    assert res5.n_trades == len(names), res5.n_trades
    assert approx(res5.final_equity, legs), (res5.final_equity, legs)
    print("  ✓ N fills; equity == sum of legs (single-name and portfolio are one engine)")

    print("\nENGINE SMOKE OK ✅")


if __name__ == "__main__":
    main()
