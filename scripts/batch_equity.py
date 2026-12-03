"""
One equity curve for a whole batch: the per-stock accounts of a run_batch.py
batch added together, as one portfolio with the same capital in every stock,
plus its metrics and an equal-weight buy-and-hold of the same stocks.

    ./venv/bin/python scripts/batch_equity.py results/<batch>

Each stock keeps its own account, as in the batch: it risks 1% of *its* equity
per trade, so one trade risks about 1% / N of the portfolio. Adding the curves
changes nothing about the trades; it only shows them as one book.

Writes into the batch folder: portfolio_equity.parquet (bar-level equity, cash,
invested fraction), portfolio_daily.csv (end-of-day equity, drawdown and the
benchmark), portfolio_metrics.json and portfolio_report.txt.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import pandas as pd  # noqa: E402

from btinfra.data import make_source  # noqa: E402
from btinfra.metrics import price_curve_stats, trade_metrics  # noqa: E402
from run_backtest import _num, _pct  # noqa: E402


def _stock_dir(batch: Path, sym: str) -> Path:
    pat = re.compile(rf"^{re.escape(sym)}_\d{{8}}_\d{{6}}$")
    found = sorted(p for p in batch.iterdir() if p.is_dir() and pat.match(p.name))
    if len(found) != 1:
        raise SystemExit(f"{sym}: expected one run folder in {batch}, found {len(found)}")
    return found[0]


def _combine(batch: Path, symbols: list[str], capital: float) -> pd.DataFrame:
    eq, cash = {}, {}
    for sym in symbols:
        d = _stock_dir(batch, sym)
        eq[sym] = pd.read_parquet(d / "equity.parquet")["equity"]
        cash[sym] = pd.read_parquet(d / "cash.parquet").iloc[:, 0]
    # Each account is flat at its capital until its first bar, and holds its last
    # value between its own bars.
    E = pd.DataFrame(eq).sort_index().ffill().fillna(capital)
    C = pd.DataFrame(cash).reindex(E.index).ffill().fillna(capital)
    out = pd.DataFrame({"equity": E.sum(axis=1), "cash": C.sum(axis=1)})
    out["invested"] = (out["equity"] - out["cash"]) / out["equity"]
    return out


def _benchmark(symbols: list[str], cfg: dict, capital: float) -> pd.Series:
    """Equal-weight buy-and-hold on daily closes: `capital` in each stock at the
    first close of the run, held to the end, no costs."""
    src = make_source(cfg.get("source", "api"), base_url=cfg.get("base_url"))
    start, end = pd.Timestamp(cfg["start"]), pd.Timestamp(cfg["end"])
    vals = {}
    for sym in symbols:
        c = src.get(sym, "day", start.to_pydatetime(), end.to_pydatetime())["close"]
        c.index = pd.DatetimeIndex(c.index).normalize()
        vals[sym] = capital * c / c.iloc[0]
    return pd.DataFrame(vals).sort_index().ffill().fillna(capital).sum(axis=1)


def _yearly(daily: pd.Series) -> pd.Series:
    """Calendar-year return, each year from the previous year's last value."""
    last = daily.groupby(daily.index.year.rename("year")).last()
    prev = last.shift(1)
    prev.iloc[0] = daily.iloc[0]
    return last / prev - 1.0


def _drawdowns(daily: pd.Series, k: int = 3) -> list[dict]:
    """The k deepest drawdowns: peak, trough, recovery (None if not recovered)."""
    peak = daily.cummax()
    dd = daily / peak - 1.0
    eps, i, n = [], 0, len(daily)
    while i < n:
        if dd.iloc[i] < 0:
            j = i
            while j < n and dd.iloc[j] < 0:
                j += 1
            seg = dd.iloc[i:j]
            eps.append({"peak": str(daily.index[i - 1].date()) if i else str(daily.index[0].date()),
                        "trough": str(seg.idxmin().date()), "depth": float(seg.min()),
                        "recovered": str(daily.index[j].date()) if j < n else None})
            i = j
        else:
            i += 1
    return sorted(eps, key=lambda e: e["depth"])[:k]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("batch", type=Path)
    p.add_argument("--no-benchmark", action="store_true")
    a = p.parse_args(argv)

    bm = json.loads((a.batch / "batch_metrics.json").read_text())
    cfg = bm["base_config"]
    symbols = [s for s in bm["symbols"] if s not in bm.get("failed", {})]
    capital = float(cfg.get("initial_capital", cfg.get("capital", 1_000_000)))
    port = _combine(a.batch, symbols, capital)
    stats = price_curve_stats(port["equity"])
    stats["avg_invested"] = float(port["invested"].mean())
    lots = pd.read_parquet(a.batch / "pooled_lots.parquet")
    tm = trade_metrics(lots)
    # The same book in R: closed trades' R summed in exit order, and its deepest
    # fall. Unlike the money curve this doesn't depend on how much a trade risks.
    cum_r = lots.sort_values("exit_ts")["r_net"].cumsum()
    r_dd = float((cum_r - cum_r.cummax().clip(lower=0)).min())

    daily = port["equity"].resample("1D").last().dropna()
    frame = pd.DataFrame({"equity": daily, "drawdown": daily / daily.cummax() - 1.0})
    bh_stats = None
    if not a.no_benchmark:
        bh = _benchmark(symbols, cfg, capital)
        frame["buy_and_hold"] = bh.reindex(frame.index, method="ffill")
        bh_stats = price_curve_stats(bh)
    yearly = pd.DataFrame({"strategy": _yearly(daily)})
    if bh_stats is not None:
        yearly["buy_and_hold"] = _yearly(frame["buy_and_hold"].dropna())
    worst = _drawdowns(daily)

    sp = cfg.get("strategy_params", {})
    n = len(symbols)
    lines = [
        f"=== portfolio of {n} stock accounts, {_num(capital / 1e5, 0)}L each "
        f"({_num(n * capital / 1e7, 2)} Cr), {cfg['interval']}, {cfg['start']} -> {cfg['end']} ===",
        f"maps {sp.get('maps')}   zone_filters {sp.get('zone_filters') or 'none'}   "
        f"risk {sp.get('risk_per_trade')} of each stock's own equity "
        f"(~{_num(100 * sp.get('risk_per_trade', 0) / n, 3)}% of the portfolio per trade)",
        "",
        f"{'':16s}{'strategy':>12s}" + (f"{'buy & hold':>14s}" if bh_stats else ""),
    ]
    rows = [("total return", "total_return", _pct), ("CAGR", "cagr", _pct),
            ("ann. vol", "ann_vol", _pct), ("Sharpe", "sharpe", lambda x: _num(x)),
            ("Sortino", "sortino", lambda x: _num(x)), ("max drawdown", "max_drawdown", _pct),
            ("Calmar", "calmar", lambda x: _num(x))]
    for label, key, fmt in rows:
        lines.append(f"{label:16s}{fmt(stats[key]):>12s}"
                     + (f"{fmt(bh_stats[key]):>14s}" if bh_stats else ""))
    lines += [
        f"{'avg invested':16s}{_pct(stats['avg_invested']):>12s}",
        "",
        f"trades {tm['n_trades']}, win rate {_pct(tm['win_rate'])}, avg R {_num(tm['avg_r_net'], 3)} net "
        f"({_num(tm['avg_r_gross'], 3)} gross), profit factor {_num(tm['profit_factor'])}, "
        f"longest losing streak {tm['max_losing_streak']}",
        f"in R: {_num(cum_r.iloc[-1], 1)}R total, deepest drawdown {_num(r_dd, 1)}R "
        f"(closed trades, in exit order)",
        "\n--- calendar years ---",
        yearly.map(_pct).to_string(),
        "\n--- deepest drawdowns (end-of-day) ---",
        *(f"{_pct(w['depth']):>8s}  peak {w['peak']}  trough {w['trough']}  "
          f"recovered {w['recovered'] or 'not yet'}" for w in worst),
    ]
    report = "\n".join(lines)
    print(report)

    port.to_parquet(a.batch / "portfolio_equity.parquet")
    frame.to_csv(a.batch / "portfolio_daily.csv")
    (a.batch / "portfolio_report.txt").write_text(report + "\n")
    (a.batch / "portfolio_metrics.json").write_text(json.dumps(
        {"strategy": stats, "buy_and_hold": bh_stats, "trades": tm,
         "total_r": float(cum_r.iloc[-1]), "max_drawdown_r": r_dd,
         "yearly": yearly.reset_index(names="year").to_dict(orient="records"),
         "drawdowns": worst}, indent=2, default=str))
    print(f"\nwritten: {a.batch}/portfolio_report.txt, portfolio_daily.csv, "
          f"portfolio_equity.parquet, portfolio_metrics.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
