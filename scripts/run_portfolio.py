"""
Run `tp_zone_portfolio` as ONE account over the point-in-time Nifty 50 for a
phase, and report it as a portfolio: money curve, positions in use, skipped
signals, trades, calendar years, drawdowns, and the Nifty 50 over the same dates.

    ./venv/bin/python scripts/run_portfolio.py configs/tp_zone_portfolio_60l.json
    ./venv/bin/python scripts/run_portfolio.py CONFIG --set strategy_params.seed=1

The config names a `phase` (default `tune`), never dates: the run spans
`phase_window(phase)`, so it cannot reach into the holdout by a typo. Its
stocks are every backtestable cohort member of the phase (`btinfra.data.cohorts`),
each entered only while it was in the index (`scripts/universe_gate.py`). Open
trades are not cut at a cohort boundary: they run to their own stop, target or
time stop. The run's last bar closes whatever is still open (`end`).

Each stock's signal file is found as `run_batch.py` finds it
(`unified_<symbol>_<interval>_*.parquet` in `signals_dir`, exactly one).

Needs liveohlc on :8765. Writes results/<name>_<timestamp>/: the usual run
artifacts (config, metrics, equity, cash, trades, lots, signals), plus
report.txt, portfolio_daily.csv, open_positions.parquet, portfolio_metrics.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import btinfra as bt  # noqa: E402
import strategies  # noqa: E402,F401  (registers the repo's strategies)
import universe_gate as ug  # noqa: E402
from batch_equity import _drawdowns, _yearly  # noqa: E402
from btinfra.config import phase_window  # noqa: E402
from btinfra.data import cohorts  # noqa: E402
from btinfra.data.api import ApiSource  # noqa: E402
from btinfra.metrics import price_curve_stats, trade_breakdown, trade_metrics  # noqa: E402
from run_backtest import _num, _parse_set, _pct, _table  # noqa: E402
from run_batch import _signals_for  # noqa: E402

RUN_KEYS = ("name", "strategy", "strategy_params", "interval", "initial_capital",
            "product", "slippage_bps", "source", "base_url")


def open_positions(lots: pd.DataFrame, n_bars: int) -> np.ndarray:
    """Trades open at each bar's close: entered on or before it, exited after it."""
    d = np.zeros(n_bars + 1, dtype=int)
    np.add.at(d, lots["entry_i"].to_numpy(dtype=int), 1)
    np.add.at(d, lots["exit_i"].to_numpy(dtype=int), -1)
    return np.cumsum(d)[:n_bars]


def nifty_daily(start: str, end: str) -> pd.Series:
    """Nifty 50 (price index, no dividends) daily closes."""
    c = ApiSource(type="index").get("NIFTY50", "day", pd.Timestamp(start).to_pydatetime(),
                                    pd.Timestamp(end).to_pydatetime())["close"]
    c.index = pd.DatetimeIndex(c.index).normalize()
    return c


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("config", type=Path)
    p.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    p.add_argument("--name", help="run name (default: the config's)")
    p.add_argument("--no-persist", action="store_true")
    p.add_argument("--no-benchmark", action="store_true", help="skip the Nifty 50 comparison")
    a = p.parse_args(argv)

    base = _parse_set(a.set, json.loads(a.config.read_text()))
    if a.name:
        base["name"] = a.name
    phase = base.get("phase", "tune")
    start, end = phase_window(phase)
    end = f"{end}T15:30:00"
    sp = dict(base["strategy_params"])
    n_pos, capital = int(sp["n_positions"]), float(base["initial_capital"])

    # The universe: every backtestable member of the phase, entered only while
    # a member. Report the members with no price data every time.
    symbols = cohorts.symbols(as_of=end, since=start)
    _, excluded = cohorts.backtestable(as_of=end, since=start)
    windows, off = ug.plan(symbols, start, end)
    symbols = [s for s in symbols if s in windows]
    signals = {s: str(_signals_for(base, None, s)) for s in symbols}
    print(f"{phase}: {start} -> {end[:10]}, {len(symbols)} stocks, "
          f"{len(excluded)} members without price data, {len(off)} off-universe")

    cfg = {k: base[k] for k in RUN_KEYS if k in base}
    cfg["strategy_params"] = {**sp, "signals": signals,
                              "entry_windows": {s: [list(w) for w in windows[s]] for s in symbols}}
    cfg.update(symbols=symbols, start=start, end=end, persist=not a.no_persist)
    res = bt.run(bt.RunConfig(**cfg))

    lots, sig = res.extras["lots"], res.extras["signals"]
    m = res.metrics
    eq, cash = res.result.equity.astype(float), res.result.cash.astype(float)
    invested = (eq - cash) / eq
    n_open = open_positions(lots, len(eq))
    tm = trade_metrics(lots)
    skips = sig["skip_reason"].value_counts().to_dict()
    in_univ = int(sig["in_universe"].sum())

    daily = eq.resample("1D").last().dropna()
    frame = pd.DataFrame({"equity": daily, "drawdown": daily / daily.cummax() - 1.0})
    yearly = pd.DataFrame({"portfolio": _yearly(daily)})
    nifty_stats = None
    if not a.no_benchmark:
        nf = nifty_daily(start, end)
        nf = nf[nf.index >= daily.index[0]]
        frame["nifty50"] = (capital * nf / nf.iloc[0]).reindex(frame.index, method="ffill")
        nifty_stats = price_curve_stats(nf)
        yearly["nifty50"] = _yearly(frame["nifty50"].dropna())
    worst = _drawdowns(daily)

    yr = lots.assign(year=lots["entry_ts"].dt.year).groupby("year").agg(
        trades=("lot_id", "size"), win_rate=("r_net", lambda r: (r > 0).mean()),
        avg_r_net=("r_net", "mean"), avg_ret_net=("ret_net", "mean"),
        pnl_net=("pnl_net", "sum"))
    yearly = yearly.join(yr, how="outer")

    def money(x: float) -> str:
        return f"Rs {x / 1e5:,.2f}L"

    stats = {"total_return": m.total_return, "cagr": m.cagr, "ann_vol": m.ann_vol,
             "sharpe": m.sharpe, "sortino": m.sortino, "max_drawdown": m.max_drawdown,
             "calmar": m.calmar}
    lines = [
        f"=== {base['name']}: one account, {money(capital)}, {n_pos} equal positions "
        f"({money(capital / n_pos)} each at the start), {base['interval']}, "
        f"{phase} phase {start} -> {end[:10]} ===",
        f"strategy {base['strategy']}: maps {sp.get('maps')}, rrr {sp.get('rrr')}, stop "
        f"{sp.get('stop_depth_datr')} day-ATR, time stop {sp.get('time_stop_bars')} bars, "
        f"zone filters {sp.get('zone_filters') or 'none'}, {base.get('product', 'delivery')} "
        f"charges, slippage {base.get('slippage_bps', 0)} bps, tie seed {sp.get('seed', 0)}",
        f"universe: point-in-time Nifty 50, {len(symbols)} stocks, entries only while a member; "
        f"no price data for {', '.join(sorted(mm.symbol for mm, _ in excluded)) or 'none'}",
        "",
        f"{'':16s}{'portfolio':>12s}" + (f"{'Nifty 50':>12s}" if nifty_stats else ""),
    ]
    for label, key, fmt in [("total return", "total_return", _pct), ("CAGR", "cagr", _pct),
                            ("ann. vol", "ann_vol", _pct), ("Sharpe", "sharpe", _num),
                            ("Sortino", "sortino", _num), ("max drawdown", "max_drawdown", _pct),
                            ("Calmar", "calmar", _num)]:
        lines.append(f"{label:16s}{fmt(stats[key]):>12s}"
                     + (f"{fmt(nifty_stats[key]):>12s}" if nifty_stats else ""))
    lines += [
        f"{'final value':16s}{money(m.final):>12s}",
        f"{'charges paid':16s}{money(m.total_costs):>12s}  ({_pct(m.cost_drag)} of starting capital)",
        "(Nifty 50 is the price index: no dividends, no costs)" if nifty_stats else "",
        "\n--- positions ---",
        f"open at a close : mean {n_open.mean():.1f} of {n_pos}, median {np.median(n_open):.0f}; "
        f"all {n_pos} in use {_pct((n_open >= n_pos).mean())} of bars, none {_pct((n_open == 0).mean())}",
        f"invested        : mean {_pct(invested.mean())}, max {_pct(invested.max())}; "
        f"lowest cash {money(cash.min())}",
        f"trades cut for cash: {int(lots['capped'].sum()) if len(lots) else 0} "
        f"(a free position found less cash than its share)",
        "\n--- signals ---",
        f"qualifying signals  : {len(sig)}",
        f"in the universe     : {in_univ}",
        f"became trades       : {int(sig['lot_id'].notna().sum())} "
        f"({_pct(sig['lot_id'].notna().sum() / in_univ if in_univ else float('nan'))} of in-universe)",
        f"skipped             : {skips or 0}",
        "\n--- trades (R = P&L / amount at risk at entry; return = P&L / position) ---",
        f"trades        : {tm['n_trades']}",
        f"win rate      : {_pct(tm.get('win_rate'))}",
        f"avg R         : {_num(tm.get('avg_r_net'), 3)} net   ({_num(tm.get('avg_r_gross'), 3)} gross)",
        f"avg return    : {_pct(lots['ret_net'].mean() if len(lots) else None)} net per trade",
        f"profit factor : {_num(tm.get('profit_factor'))}",
        f"net P&L       : {money(tm.get('pnl_net', 0.0))}",
        f"losing streak : {tm.get('max_losing_streak')}",
        f"exit reasons  : {tm.get('exit_reasons')}",
        "\n--- calendar years (trades by entry year) ---",
        yearly.assign(**{c: yearly[c].map(_pct) for c in ("portfolio", "nifty50", "win_rate",
                                                          "avg_ret_net") if c in yearly},
                      avg_r_net=yearly["avg_r_net"].map(lambda v: _num(v, 3)),
                      pnl_net=yearly["pnl_net"].map(money)).to_string(),
        "\n--- deepest drawdowns (end of day) ---",
        *(f"{_pct(w['depth']):>8s}  peak {w['peak']}  trough {w['trough']}  "
          f"recovered {w['recovered'] or 'not yet'}" for w in worst),
    ]
    if len(lots):
        lines += ["\n--- by exit reason ---", _table(trade_breakdown(lots, "exit_reason"))]
    report = "\n".join(lines)
    print("\n" + report)

    if res.out_dir:
        out = res.out_dir
        (out / "report.txt").write_text(report + "\n")
        frame.to_csv(out / "portfolio_daily.csv")
        pd.DataFrame({"open": n_open, "invested": invested.to_numpy()},
                     index=eq.index).to_parquet(out / "open_positions.parquet")
        (out / "portfolio_metrics.json").write_text(json.dumps(
            {"portfolio": stats, "nifty50": nifty_stats, "trades": tm,
             "final": m.final, "total_costs": m.total_costs,
             "open_positions": {"mean": float(n_open.mean()),
                                "share_all_in_use": float((n_open >= n_pos).mean())},
             "signals": {"qualifying": len(sig), "in_universe": in_univ, "skipped": skips},
             "excluded": [mm.symbol for mm, _ in excluded],
             "yearly": yearly.reset_index().to_dict(orient="records"),
             "drawdowns": worst}, indent=2, default=str))
        print(f"\nwritten: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
