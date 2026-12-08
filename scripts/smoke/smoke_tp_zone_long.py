"""
Smoke test for the `tp_zone_long` strategy on synthetic bars (offline), plus its
signal loader on the real turningpoint files when they are present.

Run:  ./venv/bin/python scripts/smoke/smoke_tp_zone_long.py

Checks:
  1. Each exit path, on hand-made bars: stop, target, both in one bar (stop
     wins), gap through the stop, gap through the target, time stop, end of data.
  2. Sizing: 1% of equity at risk; adds while a lot is open; the gross cap
     shrinks a lot, then skips one; a signal on the last bar is skipped.
  3. With costs and slippage, the lots' net P&L adds up to the equity change.
  4. Look-ahead: on a random walk, a run cut at bar k gives the same lots (and
     equity) as the full run for everything that closed before the cut.
  5. The universe gate, with a broken spell (VEDL's shape): entries only inside
     the spells, nothing in the gap, and a lot opened on the last eligible bar
     finishes inside the gap rather than being squared off at the boundary.
  6. Loader (if the files exist): counts, no forward_* columns, loud failures.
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
from strategies.tp_zone_long import TpZoneLong, load_signals  # noqa: E402

from _fixtures import synthetic_panel  # noqa: E402

CAPITAL = 1_000_000.0
# The benchmark's own RELIANCE file (see BENCHMARK.md). Its counts below are the
# benchmark's: 104 signals, matching RELIANCE's row in that run's per_stock.csv.
UNIFIED = Path("/Users/rohitchaudhary/SuperTrader/databases/turning_points/"
               "unified_RELIANCE_60minute_2015-04-01_2022-12-31.parquet")


def hr(title: str) -> None:
    print(f"\n{'=' * 4} {title} {'=' * 4}")


def approx(a: float, b: float, tol: float = 1e-9) -> bool:
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def signals_at(panel: Panel, spec: list[tuple[int, float, float]], tp_type="standard") -> pd.DataFrame:
    """A signal table by hand: (bar, extreme price, day ATR) per signal."""
    rows = [{
        "tp": n, "tp_type": tp_type, "decision_ts": panel.timeline[b], "price": price,
        "decision_close": float(panel.closes["X"].iloc[b]), "day_atr_28": datr,
        "maps_hit": "day", "day_class": "in_band", "week_class": None,
        "day_atr_move_cat": "M", "week_atr_move_cat": None,
    } for n, (b, price, datr) in enumerate(spec)]
    return pd.DataFrame(rows).set_index("tp")


def run(panel: Panel, signals: pd.DataFrame, *, cost=None, slip=0.0, **params):
    strat = TpZoneLong(signals=signals, symbol="X", **params)
    eng = BacktestEngine(cost_model=cost or ZeroCostModel(), slippage=BpsSlippage(slip))
    res = eng.run(strat, panel, CAPITAL)
    return res, strat.finalize(res)


def head(panel: Panel, k: int) -> Panel:
    return Panel(symbols=panel.symbols, timeline=panel.timeline[:k],
                 opens=panel.opens.iloc[:k], highs=panel.highs.iloc[:k],
                 lows=panel.lows.iloc[:k], closes=panel.closes.iloc[:k],
                 volumes=panel.volumes.iloc[:k])


# Entry on bar 1 at close 100; extreme 98, day ATR 4 -> stop 97, R 3, target 107.5.
B0 = (99.0, 100.5, 98.5, 99.5)
B1 = (99.5, 100.5, 98.0, 100.0)
FLAT = (100.0, 100.5, 99.5, 100.0)
EXIT_CASES = [  # name, bar 2, expected exit price, expected reason
    ("stop",        (100.0, 101.0, 96.5, 99.0),   97.0,  "stop"),
    ("target",      (101.0, 108.0, 100.5, 107.0), 107.5, "target"),
    ("both",        (100.0, 108.0, 96.0, 100.0),  97.0,  "stop"),
    ("gap stop",    (95.0, 96.0, 94.0, 95.5),     95.0,  "stop_gap"),
    ("gap target",  (110.0, 111.0, 109.0, 110.5), 110.0, "target_gap"),
]


def main() -> None:
    hr("1. Exit paths")
    for name, bar2, px, reason in EXIT_CASES:
        panel = synthetic_panel([B0, B1, bar2, FLAT])
        _, out = run(panel, signals_at(panel, [(1, 98.0, 4.0)]))
        lot = out["lots"].iloc[0]
        assert (lot.exit_i, lot.exit_px, lot.exit_reason) == (2, px, reason), (name, dict(lot))
        assert approx(lot.r_gross, (px - 100.0) / 3.0)
        assert lot.shares == 3333  # floor(1% of 1,000,000 / R 3)
        print(f"  ✓ {name:<10} exit {px:>6.2f} ({reason}), {lot.r_gross:+.2f}R")

    panel = synthetic_panel([B0, B1, (100, 101, 99, 100.5), (100.5, 101.5, 99.5, 101),
                             (101, 102, 100, 101.5), FLAT])
    _, out = run(panel, signals_at(panel, [(1, 98.0, 4.0)]), time_stop_bars=3)
    lot = out["lots"].iloc[0]
    assert (lot.exit_i, lot.exit_px, lot.exit_reason) == (4, 101.5, "time"), dict(lot)
    print(f"  ✓ time       exit at bar 1+3's close {lot.exit_px:.2f} ({lot.r_gross:+.2f}R)")

    panel = synthetic_panel([B0, B1, FLAT, FLAT])
    _, out = run(panel, signals_at(panel, [(1, 98.0, 4.0)]))
    lot = out["lots"].iloc[0]
    assert (lot.exit_i, lot.exit_reason) == (3, "end"), dict(lot)
    print("  ✓ end        still open on the last bar -> closed at its close")

    hr("2. Sizing, adds and the gross cap")
    # Extreme 99, day ATR 2 -> stop 98.5, R 1.5 at a 100 close: 6,666 shares = 66.7%.
    quiet = (100.0, 100.6, 99.6, 100.0)
    panel = synthetic_panel([B0, B1, quiet, quiet, quiet, quiet])
    sig = signals_at(panel, [(1, 99.0, 2.0), (2, 99.0, 2.0), (3, 99.0, 2.0), (5, 99.0, 2.0)])
    res, out = run(panel, sig)
    lots, s = out["lots"], out["signals"]
    assert list(lots["shares"]) == [6666, 3334], list(lots["shares"])
    assert list(lots["capped"]) == [False, True]
    assert s.loc[2, "skip_reason"] == "cap" and s.loc[3, "skip_reason"] == "last_bar"
    held_value = 10_000 * 100.0
    assert held_value <= CAPITAL * 1.0 + 1e-6
    print("  ✓ lot 1: 6,666 shares (1% risk); lot 2 added, capped to 3,334 (gross 100%)")
    print("  ✓ third signal skipped (cap), signal on the last bar skipped (last_bar)")

    hr("3. Net P&L of the lots == equity change (delivery costs, 5 bps slippage)")
    rw = random_walk(600, seed=7)
    rw_sig = random_signals(rw, every=37)
    res, out = run(rw, rw_sig, cost=IndianEquityCostModel.delivery(), slip=5.0, time_stop_bars=40)
    lots = out["lots"]
    assert approx(lots["pnl_net"].sum(), res.final_equity - CAPITAL, 1e-9), (
        lots["pnl_net"].sum(), res.final_equity - CAPITAL)
    assert approx(lots["costs"].sum(), res.total_costs)
    print(f"  ✓ {len(lots)} lots, Σ net P&L {lots['pnl_net'].sum():,.2f} == equity change; "
          f"reasons {lots['exit_reason'].value_counts().to_dict()}")

    hr("4. Look-ahead: cut the run at bar k")
    res_full, out_full = run(rw, rw_sig, time_stop_bars=40)
    full = out_full["lots"]
    key = ["entry_i", "shares", "stop", "target", "exit_i", "exit_px", "exit_reason"]
    for k in (150, 300, 451):
        res_k, out_k = run(head(rw, k), rw_sig[rw_sig["decision_ts"] <= rw.timeline[k - 1]],
                           time_stop_bars=40)
        cut = out_k["lots"]
        a = full[full["exit_i"] <= k - 1][key].reset_index(drop=True)
        b = cut[cut["exit_reason"] != "end"][key].reset_index(drop=True)
        pd.testing.assert_frame_equal(a, b)
        assert np.allclose(res_full.equity.iloc[: k - 1], res_k.equity.iloc[: k - 1])
        print(f"  ✓ k={k}: {len(a)} closed lots and the equity curve match the full run")

    hr("5. Universe gate across a broken spell")
    # VEDL's shape, in miniature: a member, two years out, a member again. Daily
    # bars so the windows read as dates, flat bars so only the time stop fires.
    panel = synthetic_panel([FLAT] * 14, start="2024-01-01", freq="D")
    spells = [["2024-01-01", "2024-01-04"], ["2024-01-10", "2024-01-14"]]
    #            bars 0-3 in              gap: bars 4-8              bars 9-13 in
    sig = signals_at(panel, [(3, 98.0, 4.0),    # last eligible bar of spell 1
                             (6, 98.0, 4.0),    # inside the gap
                             (9, 98.0, 4.0)])   # first bar of spell 2
    _, out = run(panel, sig, entry_windows=spells, time_stop_bars=3)
    lots, signals = out["lots"], out["signals"]

    assert list(signals["in_universe"]) == [True, False, True], signals
    assert (signals["skip_reason"].fillna("").tolist()
            == ["", "not_in_universe", ""]), signals
    assert len(lots) == 2, lots
    assert list(lots["entry_i"]) == [3, 9] and list(lots["exit_i"]) == [6, 12], lots
    assert set(lots["exit_reason"]) == {"time"}, lots
    print("  ✓ the gap signal never became a lot (not_in_universe); "
          "the other two did")

    boundary = lots.iloc[0]
    gap_lo, gap_hi = panel.timeline[4], panel.timeline[8]
    assert gap_lo <= boundary.exit_ts <= gap_hi, dict(boundary)
    print(f"  ✓ the lot opened on the last eligible bar ({boundary.entry_ts.date()}) "
          f"ran on to its time stop at {boundary.exit_ts.date()}, inside the gap "
          f"({gap_lo.date()}..{gap_hi.date()}) — entries are gated, exits are not")

    # The control: without the gate those same signals are all tradable, so it is
    # the gate doing this and not the bars.
    _, out_ungated = run(panel, sig, time_stop_bars=3)
    assert len(out_ungated["lots"]) == 3, out_ungated["lots"]
    assert out_ungated["signals"]["in_universe"].all()
    print("  ✓ ungated, the same signals give 3 lots — the gate is what refused one")

    hr("6. Loader on the real turningpoint files")
    if not UNIFIED.exists():
        print(f"  - skipped: {UNIFIED} not found")
    else:
        kw = dict(symbol="RELIANCE", start=pd.Timestamp("2015-04-01 09:15"),
                  end=pd.Timestamp("2022-12-30 15:15"))
        sig = load_signals(UNIFIED, **kw)
        assert not any(c.startswith("forward_") for c in sig.columns)
        assert sig["day_hit"].sum() == 93 and sig["week_hit"].sum() == 21 and len(sig) == 104, \
            sig.attrs["funnel"]
        filt = load_signals(UNIFIED, zone_filters={"day": {"atr_move_cat": ["M", "L", "XL"]}}, **kw)
        assert filt["day_hit"].sum() == 53 and not filt["day_atr_move_cat"][filt["day_hit"]].isin(
            ["XS", "S"]).any()
        print(f"  ✓ 104 signals (93 day, 21 week hits); filter M/L/XL on day -> "
              f"{int(filt['day_hit'].sum())} day hits")
        for bad, why in ((dict(zone_filters={"day": {"no_such": ["x"]}}), "unknown field"),
                         (dict(symbol="TCS"), "wrong symbol"),
                         (dict(end=pd.Timestamp("2023-06-30")), "range not covered")):
            try:
                load_signals(UNIFIED, **{**kw, **bad})
            except ValueError:
                print(f"  ✓ raises on {why}")
            else:
                raise AssertionError(f"expected a ValueError for {why}")

    print("\nTP_ZONE_LONG SMOKE OK ✅")


def random_walk(n: int, seed: int) -> Panel:
    rng = np.random.default_rng(seed)
    c = 100.0 * np.exp(np.cumsum(0.004 * rng.standard_normal(n)))
    o = np.r_[100.0, c[:-1]] * np.exp(0.001 * rng.standard_normal(n))
    h = np.maximum(o, c) * (1 + np.abs(0.003 * rng.standard_normal(n)))
    lo = np.minimum(o, c) * (1 - np.abs(0.003 * rng.standard_normal(n)))
    return synthetic_panel(list(zip(o, h, lo, c)))


def random_signals(panel: Panel, every: int) -> pd.DataFrame:
    """A signal every `every` bars (from bar 5), extreme = the low of the last 4
    bars, so entries overlap and some get capped."""
    lows = panel.lows["X"].to_numpy()
    spec = [(b, float(lows[b - 3: b + 1].min()), 2.0) for b in range(5, panel.n_bars, every)]
    return signals_at(panel, spec)


if __name__ == "__main__":
    main()
