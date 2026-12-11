"""
Smoke test for `tp_zone_portfolio` on synthetic bars (offline).

Run:  ./venv/bin/python scripts/smoke/smoke_tp_zone_portfolio.py

Checks:
  1. One stock, positions never binding: every trade enters and exits exactly
     as `tp_zone_long` does (bar, price, reason), on a random walk.
  2. Sizing: a trade gets floor(equity / N / close) shares.
  3. N positions: three stocks signal on one bar with two free -> two trades
     and one `no_slot`; the same seed always picks the same two, other seeds
     pick others.
  4. An exit frees its position for an entry on the same bar.
  5. Cash: after a big gain, a free position finds less cash than 1/N of the
     account -> the trade is cut to fit (`capped`), and cash stays >= 0.
  6. Bars are the stock's own: a time stop skips the bars it did not print; a
     stock whose data ends early closes its trades at its last bar (`end`) and
     takes no entry there (`last_bar`).
  7. The universe gate: entries only inside a stock's windows; a trade open at
     the window's end runs on.
  8. Many stocks, with charges: cash never below zero, and the trades' net P&L
     adds up to the account's change.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from btinfra.engine import BacktestEngine, Panel  # noqa: E402
from btinfra.execution import BpsSlippage, IndianEquityCostModel, ZeroCostModel  # noqa: E402
from strategies.tp_zone_long import TpZoneLong, TpZonePortfolio  # noqa: E402

CAPITAL = 1_000_000.0
QUIET = (100.0, 100.6, 99.6, 100.0)


def hr(title: str) -> None:
    print(f"\n{'=' * 4} {title} {'=' * 4}")


def panel_of(bars: dict[str, list[tuple | None]]) -> Panel:
    """A Panel from {symbol: [(o, h, l, c) or None, ...]}, all on one hourly
    timeline. None = the stock printed no bar there."""
    n = max(len(b) for b in bars.values())
    idx = pd.DatetimeIndex(pd.date_range("2024-01-01 09:15", periods=n, freq="h"), name="datetime")
    fields = []
    for k in range(4):
        fields.append(pd.DataFrame({
            s: [(b[i][k] if i < len(b) and b[i] is not None else np.nan) for i in range(n)]
            for s, b in bars.items()}, index=idx))
    vol = pd.DataFrame({s: 1_000 for s in bars}, index=idx)
    return Panel(symbols=list(bars), timeline=idx, opens=fields[0], highs=fields[1],
                 lows=fields[2], closes=fields[3], volumes=vol, interval="60minute")


def sig_table(panel: Panel, sym: str, spec: list[tuple[int, float, float]]) -> pd.DataFrame:
    """(bar, extreme price, day ATR) per signal, for one stock."""
    rows = [{"tp": n, "tp_type": "standard", "decision_ts": panel.timeline[b], "price": px,
             "decision_close": float(panel.closes[sym].iloc[b]), "day_atr_28": datr,
             "maps_hit": "day", "day_class": "in_band", "week_class": None,
             "day_atr_move_cat": "M", "week_atr_move_cat": None}
            for n, (b, px, datr) in enumerate(spec)]
    return pd.DataFrame(rows).set_index("tp")


def reasons(sig: pd.DataFrame) -> list:
    return [None if pd.isna(x) else x for x in sig["skip_reason"]]


def run(panel, signals, *, capital=CAPITAL, cost=None, **params):
    strat = TpZonePortfolio(signals=signals, **params)
    res = BacktestEngine(cost_model=cost or ZeroCostModel(), slippage=BpsSlippage(0)).run(
        strat, panel, capital)
    return res, strat.finalize(res)


def random_walk(rng, n: int, start: float = 100.0) -> list[tuple]:
    bars, c = [], start
    for _ in range(n):
        o = c * np.exp(rng.normal(0, 0.003))
        c = o * np.exp(rng.normal(0, 0.01))
        h = max(o, c) * (1 + rng.uniform(0, 0.006))
        lo = min(o, c) * (1 - rng.uniform(0, 0.006))
        bars.append((o, h, lo, c))
    return bars


def random_signals(rng, panel, sym, k: int) -> pd.DataFrame:
    bars = sorted(rng.choice(np.arange(1, panel.n_bars), size=k, replace=False))
    closes = panel.closes[sym]
    spec = []
    for b in bars:
        if not np.isfinite(closes.iloc[b]):
            continue
        # mostly below the close (a real risk), a few above it (no_risk); sized
        # to the price, so a trade lives a while at any price level
        c = float(closes.iloc[b])
        spec.append((int(b), c * (1 - rng.uniform(-0.01, 0.03)), c * rng.uniform(0.01, 0.03)))
    return sig_table(panel, sym, spec)


def main() -> None:
    rng = np.random.default_rng(7)

    hr("1. One stock: same trades as tp_zone_long")
    panel = panel_of({"X": random_walk(rng, 800)})
    sig = random_signals(rng, panel, "X", 60)
    single = TpZoneLong(signals=sig, symbol="X", max_gross=50.0, risk_per_trade=0.001,
                        time_stop_bars=20)
    res1 = BacktestEngine(cost_model=ZeroCostModel(), slippage=BpsSlippage(0)).run(
        single, panel, CAPITAL)
    a = single.finalize(res1)["lots"]
    _, out = run(panel, {"X": sig}, capital=CAPITAL * 1000, n_positions=1000,
                 time_stop_bars=20)
    b = out["lots"]
    cols = ["tp", "entry_i", "entry_px", "stop", "target", "exit_i", "exit_px", "exit_reason",
            "bars_held"]
    assert len(a) == len(b) and len(a) > 20, (len(a), len(b))
    pd.testing.assert_frame_equal(a[cols].reset_index(drop=True), b[cols].reset_index(drop=True),
                                  check_dtype=False)
    sa = single.finalize(res1)["signals"]["skip_reason"].value_counts().to_dict()
    sb = out["signals"]["skip_reason"].value_counts().to_dict()
    assert sa == sb and sb.get("no_risk"), (sa, sb)
    print(f"  ✓ {len(b)} trades identical (entry, stop, target, exit, reason); skips {sb}")

    hr("2. Sizing: 1/N of equity")
    panel = panel_of({"A": [QUIET] * 6})
    _, out = run(panel, {"A": sig_table(panel, "A", [(1, 98.0, 2.0)])}, n_positions=4)
    lot = out["lots"].iloc[0]
    assert lot.shares == 2500 and lot.slot_value == 250_000 and not lot.capped, dict(lot)
    print(f"  ✓ 4 positions of {CAPITAL:,.0f} -> {lot.shares} shares at 100")

    hr("3. N positions and the tie order")
    panel = panel_of({s: [QUIET] * 6 for s in "ABC"})
    sigs = {s: sig_table(panel, s, [(1, 98.0, 2.0)]) for s in "ABC"}
    picks = {}
    for seed in range(12):
        _, out = run(panel, sigs, n_positions=2, seed=seed)
        s = out["signals"]
        assert sorted(s["skip_reason"].dropna()) == ["no_slot"] and s["lot_id"].notna().sum() == 2
        picks[seed] = tuple(sorted(out["lots"]["symbol"]))
    _, again = run(panel, sigs, n_positions=2, seed=3)
    assert tuple(sorted(again["lots"]["symbol"])) == picks[3]
    assert len(set(picks.values())) > 1, picks
    print(f"  ✓ 2 of 3 taken, 1 no_slot; seed 3 repeats; seeds pick {sorted(set(picks.values()))}")

    hr("4. An exit frees its position on the same bar")
    stop_bar = (100.0, 100.5, 96.0, 97.0)  # A's stop (98 - 0.25*2 = 97.5) is hit
    panel = panel_of({"A": [QUIET, QUIET, stop_bar, QUIET], "B": [QUIET] * 4})
    _, out = run(panel, {"A": sig_table(panel, "A", [(1, 98.0, 2.0)]),
                         "B": sig_table(panel, "B", [(2, 98.0, 2.0)])}, n_positions=1)
    lots = out["lots"].set_index("symbol")
    assert lots.loc["A", "exit_i"] == 2 and lots.loc["A", "exit_reason"] == "stop"
    assert lots.loc["B", "entry_i"] == 2
    print("  ✓ A stopped out on bar 2, B entered on bar 2's close with the one position")

    hr("5. Cash after a gain")
    up = [(100 + 8 * k, 101 + 8 * k, 99 + 8 * k, 100 + 8 * k) for k in range(8)]
    panel = panel_of({"A": up, "B": [QUIET] * 8})
    # A: extreme 60, ATR 4 -> R 41 at 100, target 202.5 (never reached in 8 bars)
    res, out = run(panel, {"A": sig_table(panel, "A", [(0, 60.0, 4.0)]),
                           "B": sig_table(panel, "B", [(6, 98.0, 2.0)])}, n_positions=2)
    b = out["lots"].set_index("symbol").loc["B"]
    eq6 = 5000 * 148 + 500_000.0  # A's 5,000 shares at bar 6's close, plus the cash
    assert b.slot_value == eq6 / 2 and b.capped and b.shares == int(500_000 // (100 * 1.002))
    assert res.cash.min() >= 0, res.cash.min()
    print(f"  ✓ B wanted {b.wanted_shares} shares, got {b.shares} (cash 5L), lowest cash "
          f"{res.cash.min():,.0f}")

    hr("6. Each stock's own bars")
    y = [QUIET, QUIET, QUIET, None, QUIET, QUIET, QUIET, QUIET]
    panel = panel_of({"X": [QUIET] * 8, "Y": y})
    _, out = run(panel, {"Y": sig_table(panel, "Y", [(1, 98.0, 2.0)])}, n_positions=5,
                 time_stop_bars=3)
    lot = out["lots"].iloc[0]
    assert (lot.exit_i, lot.exit_reason, lot.bars_held) == (5, "time", 3), dict(lot)
    print("  ✓ time stop of 3 bars, entry bar 1, Y silent on bar 3 -> exit at bar 5")

    y = [QUIET] * 5 + [None] * 3  # Y's data ends at bar 4
    panel = panel_of({"X": [QUIET] * 8, "Y": y})
    _, out = run(panel, {"Y": sig_table(panel, "Y", [(1, 98.0, 2.0), (4, 98.0, 2.0)])},
                 n_positions=5)
    lots, s = out["lots"], out["signals"]
    assert len(lots) == 1 and (lots.exit_i.iloc[0], lots.exit_reason.iloc[0]) == (4, "end")
    assert reasons(s) == [None, "last_bar"]
    print("  ✓ Y ends at bar 4: open trade closed there (end), signal on bar 4 skipped (last_bar)")

    hr("7. Universe gate")
    panel = panel_of({"A": [QUIET] * 10})
    t = panel.timeline
    _, out = run(panel, {"A": sig_table(panel, "A", [(1, 98.0, 2.0), (6, 98.0, 2.0)])},
                 n_positions=5, time_stop_bars=4,
                 entry_windows={"A": [[str(t[0]), str(t[3])]]})
    lots, s = out["lots"], out["signals"]
    assert reasons(s) == [None, "not_in_universe"]
    assert (lots.exit_i.iloc[0], lots.exit_reason.iloc[0]) == (5, "time")
    print("  ✓ bar 6 signal refused (out of window); bar 1 trade ran past the window to its time stop")

    hr("8. Many stocks, with charges")
    syms = [f"S{k}" for k in range(8)]
    walks = {s: random_walk(rng, 900, start=float(rng.uniform(50, 3000))) for s in syms}
    walks["S3"] = [None] * 200 + walks["S3"][200:]   # lists late
    walks["S5"] = walks["S5"][:700]                   # data ends early
    panel = panel_of(walks)
    sigs = {s: random_signals(rng, panel, s, 70) for s in syms}
    res, out = run(panel, sigs, cost=IndianEquityCostModel.delivery(), n_positions=5,
                   time_stop_bars=30)
    lots = out["lots"]
    final = float(res.equity.iloc[-1])
    assert res.cash.min() >= 0, res.cash.min()
    assert abs(final - CAPITAL - lots["pnl_net"].sum()) < 1e-6 * CAPITAL
    assert out["signals"]["skip_reason"].eq("no_slot").any()
    print(f"  ✓ {len(lots)} trades on 8 stocks, lowest cash {res.cash.min():,.0f}, "
          f"P&L adds up ({final - CAPITAL:+,.0f}); skips "
          f"{out['signals']['skip_reason'].value_counts().to_dict()}")

    print("\nall tp_zone_portfolio checks passed")


if __name__ == "__main__":
    main()
