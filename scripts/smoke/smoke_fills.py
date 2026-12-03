"""
Smoke test for the explicit-fill hook (engine step 3c) and the same-bar re-mark.

Run:  ./venv/bin/python scripts/smoke/smoke_fills.py

Checks, on synthetic bars (fully offline):
  1. A buy and a sell at prices the strategy names fill on the bar they were
     requested, at those prices: cash, position and equity match by hand.
  2. The bar's recorded equity/cash reflect its own fills (re-mark), and the
     fill's tag reaches the trade blotter.
  3. With delivery costs and slippage, each fill's cost is exactly the cost
     model's charge at the slipped price.
  4. A price outside the bar's low–high range raises; so does a zero quantity.
"""

from __future__ import annotations

from btinfra.engine import BacktestEngine
from btinfra.execution import BpsSlippage, FillRequest, IndianEquityCostModel, ZeroCostModel

from _fixtures import ScriptedFills, synthetic_panel

CAPITAL = 100_000.0
BARS = [  # open, high, low, close
    (100.0, 101.0, 99.0, 100.5),
    (100.5, 104.0, 100.0, 103.0),   # buy 100 @ 101.25 (intrabar)
    (103.0, 106.0, 102.0, 105.0),
    (105.0, 105.5, 97.0, 98.0),     # sell 100 @ 99.0 (a stop inside the bar)
    (98.0, 99.0, 96.0, 97.0),
]


def hr(title: str) -> None:
    print(f"\n{'=' * 4} {title} {'=' * 4}")


def approx(a: float, b: float, tol: float = 1e-9) -> bool:
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def main() -> None:
    panel = synthetic_panel(BARS)
    script = {1: [FillRequest("X", 100, 101.25, tag="lot1")],
              3: [FillRequest("X", -100, 99.0, tag="lot1")]}

    hr("1. Fills at the named prices, on the requested bars (frictionless)")
    eng = BacktestEngine(cost_model=ZeroCostModel(), slippage=BpsSlippage(0.0))
    res = eng.run(ScriptedFills(script), panel, CAPITAL)
    tr = res.trades
    print(tr[["t", "symbol", "quantity", "price", "cost", "tag"]].to_string(index=False))
    assert list(tr["t"]) == [panel.timeline[1], panel.timeline[3]], list(tr["t"])
    assert list(tr["price"]) == [101.25, 99.0]
    final_cash = CAPITAL - 100 * 101.25 + 100 * 99.0
    assert approx(res.cash.iloc[-1], final_cash) and approx(res.final_equity, final_cash)
    print(f"  ✓ fills on bars 1 and 3 at 101.25 / 99.00; final = {final_cash:,.2f}")

    hr("2. Same-bar re-mark and tags")
    eq1 = CAPITAL - 100 * 101.25 + 100 * 103.0     # bar 1: after its buy, at its close
    eq3 = final_cash                                # bar 3: after its sell, flat
    assert approx(res.equity.iloc[1], eq1), (res.equity.iloc[1], eq1)
    assert approx(res.cash.iloc[1], CAPITAL - 100 * 101.25)
    assert approx(res.equity.iloc[3], eq3), (res.equity.iloc[3], eq3)
    assert list(tr["tag"]) == ["lot1", "lot1"]
    print(f"  ✓ bar 1 equity {eq1:,.2f} and bar 3 equity {eq3:,.2f} include their own fills")

    hr("3. Delivery costs + 5 bps slippage on explicit fills")
    cm = IndianEquityCostModel.delivery()
    slip = BpsSlippage(5.0)
    res_c = BacktestEngine(cost_model=cm, slippage=slip).run(ScriptedFills(script), panel, CAPITAL)
    buy_px, sell_px = slip.fill_price("buy", 101.25), slip.fill_price("sell", 99.0)
    exp_costs = [cm.charge("buy", 100, buy_px), cm.charge("sell", -100, sell_px)]
    got = res_c.trades
    assert all(approx(a, b) for a, b in zip(got["price"], [buy_px, sell_px])), list(got["price"])
    assert all(approx(a, b) for a, b in zip(got["cost"], exp_costs)), (list(got["cost"]), exp_costs)
    exp_final = CAPITAL - 100 * buy_px - exp_costs[0] + 100 * sell_px - exp_costs[1]
    assert approx(res_c.final_equity, exp_final), (res_c.final_equity, exp_final)
    print(f"  ✓ slipped prices {buy_px:.4f} / {sell_px:.4f}; costs {exp_costs[0]:.2f} + {exp_costs[1]:.2f}")

    hr("4. Bad requests raise")
    for bad, why in ((FillRequest("X", 100, 106.5), "above the bar's high"),
                     (FillRequest("X", 100, 98.9), "below the bar's low"),
                     (FillRequest("X", 0, 101.0), "zero quantity"),
                     (FillRequest("Y", 10, 101.0), "unknown symbol")):
        try:
            eng.run(ScriptedFills({1: [bad]}), panel, CAPITAL)
        except ValueError as e:
            print(f"  ✓ {why}: {e}")
        else:
            raise AssertionError(f"expected a ValueError for {why}")

    print("\nFILLS SMOKE OK ✅")


if __name__ == "__main__":
    main()
