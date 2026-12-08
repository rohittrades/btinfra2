"""
Run one config across several stocks, one independent backtest each, and report
them side by side plus the trades of all of them pooled.

    ./venv/bin/python scripts/run_batch.py configs/tp_zone_long_reliance_60m.json \\
        --symbols RELIANCE HDFCBANK ICICIBANK INFY TCS

Each stock gets the base config with its own `symbols`, `strategy_params.symbol`,
signal file and run window.

**The signal file is found by glob**, `unified_<symbol>_<interval>_*.parquet` in
the base config's signal directory, and a symbol matching zero or several files
is an error that names them. Signal files do not share one date range: a stock
listed inside the window starts at its own date, so swapping the symbol into one
path (the old behaviour) cannot address them. `--signals-template` with a
`{symbol}` placeholder still overrides, for picking a range deliberately.

**Each stock's window is clamped to what its signal file covers**, so a run asked
for 2015-2022 gives a late lister only the years it has rather than failing. The
per-stock table reports each window; stocks with different windows saw different
markets, so read the equity columns across rows with that in mind.

**The universe is point-in-time by default** (`--universe cohorts`): each stock
may only be ENTERED while it was actually in the Nifty 50, from
`btinfra.data.cohorts`. Without this a batch trades every signal in its file, so
a stock that left the index in 2020 keeps trading to the end of the run and the
backtest stops being a large-cap backtest — the whole point of the cohorts file.
Two things follow:

  - a stock's window starts at its first eligible bar, and its end is padded
    past its last one by `_exit_tail`, because a lot open at the boundary runs
    to its own stop, target or time stop (decided 2026-12-05) and needs bars to
    do it in. The pad never crosses the run's own end, so a tune run cannot
    reach into the holdout for them;
  - signals outside the windows are reported as `not_in_universe` (the
    `off_univ` column), never dropped quietly.

`--universe none` turns the gate off for a deliberate single-symbol run; a batch
over the cohorts should not use it.

Each stock is a separate account (its own initial capital), so the per-stock
equity numbers are not a portfolio. The pooled section weighs every trade
equally, in R. Everything lands in results/<batch>_<timestamp>/: one folder per
stock (the usual artifacts plus report.txt), and batch_report.txt,
per_stock.csv, pooled_lots.parquet and batch_metrics.json.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import traceback
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import pandas as pd  # noqa: E402

import btinfra as bt  # noqa: E402
import strategies  # noqa: E402,F401  (registers the repo's strategies)
import universe_gate as ug  # noqa: E402  (scripts/universe_gate.py)
from btinfra.config import RESULTS_ROOT  # noqa: E402
from btinfra.metrics import trade_breakdown, trade_metrics  # noqa: E402
from run_backtest import _num, _parse_set, _pct, _table, build_report  # noqa: E402

MOVE_CATS = ["XS", "S", "M", "L", "XL"]


def _signals_for(base: dict, override: str | None, symbol: str) -> Path:
    """The one signal file for `symbol`, or an error that says what it found.

    Globbing rather than swapping the symbol into a fixed path, because the files
    no longer share a date range. Several matches is a refusal, not a choice:
    silently picking among ranges is how a result nobody can reproduce gets made.
    """
    if override:
        cand = Path(override.format(symbol=symbol))
        hits = sorted(cand.parent.glob(cand.name)) if "*" in cand.name else (
            [cand] if cand.exists() else [])
    else:
        sp = base.get("signals_dir") or base.get("strategy_params", {}).get("signals")
        if not sp:
            raise SystemExit("no signal path in the config; pass --signals-template")
        folder = Path(sp)
        folder = folder if folder.is_dir() else folder.parent
        interval = base.get("interval", "60minute")
        hits = sorted(folder.glob(f"unified_{symbol}_{interval}_*.parquet"))

    if not hits:
        where = override or f"{folder}/unified_{symbol}_{interval}_*.parquet"
        raise SystemExit(f"{symbol}: no signal file at {where}")
    if len(hits) > 1:
        names = "\n  ".join(h.name for h in hits)
        raise SystemExit(
            f"{symbol}: {len(hits)} signal files match, so which range to use is "
            f"ambiguous — archive the ones you do not want, or pass "
            f"--signals-template:\n  {names}")
    return hits[0]


def _window(path: Path, start, end) -> tuple[str, str]:
    """The run window for this stock: the asked-for one, clipped to the file.

    `signals.load_signals` refuses a file that does not cover the run's range, so
    a batch over one wide range would fail on every stock that lists late. The
    file's own `from_date`/`to_date` attrs are what that check reads.
    """
    attrs = pd.read_parquet(path, columns=["side"]).attrs
    f_from, f_to = pd.Timestamp(attrs["from_date"]), pd.Timestamp(attrs["to_date"])
    lo = max(pd.Timestamp(start), f_from)
    hi = min(pd.Timestamp(end), f_to)
    if lo >= hi:
        raise SystemExit(f"{path.name} covers {f_from.date()}..{f_to.date()}, which "
                         f"does not overlap the run's {start}..{end}")
    return str(lo), str(hi)


def _on_map(lots: pd.DataFrame, m: str) -> pd.DataFrame:
    return lots[lots["maps_hit"].str.split("+").map(lambda ms: m in ms)]


def _crosstab(lots: pd.DataFrame, col: str) -> pd.DataFrame:
    """symbol × move size: 'avg R net (n)' per cell."""
    g = lots.groupby(["symbol", col])["r_net"].agg(["mean", "size"])
    cell = g.apply(lambda r: f"{r['mean']:+.2f} ({int(r['size'])})", axis=1)
    tab = cell.unstack(col).reindex(columns=[c for c in MOVE_CATS if c in set(lots[col])])
    return tab.fillna("")


MIN_CELL = 5  # trades a stock needs in a bin to count towards its consistency


def _consistency(lots: pd.DataFrame, col: str) -> pd.DataFrame:
    """Per bin: how many stocks have enough trades in it, how many of those are
    positive (avg R net > 0), and the median of their per-stock averages."""
    g = lots.groupby([col, "symbol"])["r_net"].agg(["mean", "size"]).reset_index()
    g = g[g["size"] >= MIN_CELL]
    rows = []
    for cat in [c for c in MOVE_CATS if c in set(g[col])]:
        c = g[g[col] == cat]
        rows.append({col: cat, "stocks": len(c), "positive": int((c["mean"] > 0).sum()),
                     "share_positive": f"{(c['mean'] > 0).mean() * 100:.0f}%",
                     "median_stock_avg_r": round(float(c["mean"].median()), 3)})
    return pd.DataFrame(rows).set_index(col)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("config", type=Path)
    p.add_argument("--symbols", nargs="+", required=True)
    p.add_argument("--name", help="batch name (default: the strategy name)")
    p.add_argument("--signals-template", help="signal file path with a {symbol} placeholder")
    p.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    p.add_argument("--universe", default="cohorts", choices=["cohorts", "none"],
                   help="cohorts (default): enter a stock only while it was in "
                        "the Nifty 50. none: trade every signal in the file")
    p.add_argument("--no-persist", action="store_true")
    a = p.parse_args(argv)

    base = _parse_set(a.set, json.loads(a.config.read_text()))
    batch = a.name or base["strategy"]
    out_dir = None
    if not a.no_persist:
        out_dir = RESULTS_ROOT / f"{batch}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        out_dir.mkdir(parents=True, exist_ok=True)

    # Resolve every stock's file and window before running any of them: an
    # ambiguous or missing file should stop the batch now, not an hour in.
    gated = a.universe == "cohorts"
    if gated and not ug.accepts_windows(base["strategy"]):
        raise SystemExit(
            f"strategy '{base['strategy']}' takes no entry_windows, so it cannot be "
            f"gated to the point-in-time universe. Pass --universe none to run it "
            f"ungated, knowing every signal in each file will be traded.")
    tail = ug.tail_for(base) if gated else pd.Timedelta(0)
    entry_windows, off_universe = (ug.plan(a.symbols, base["start"], base["end"])
                                   if gated else ({}, {}))
    if gated:
        print(f"universe: point-in-time Nifty 50, entries gated to membership; "
              f"open lots run {tail.days} calendar days past it to finish")
        for sym, why in off_universe.items():
            print(f"    skipping {sym}: {why}")

    plan: dict[str, tuple[Path, str, str]] = {}
    for sym in a.symbols:
        if sym in off_universe:
            continue
        sig = _signals_for(base, a.signals_template, sym)
        lo_asked, hi_asked = base["start"], base["end"]
        if gated:
            lo_asked, hi_asked = ug.clip(lo_asked, hi_asked, entry_windows[sym], tail)
        lo, hi = _window(sig, lo_asked, hi_asked)
        plan[sym] = (sig, lo, hi)
    if not plan:
        print(f"no stock left to run; {len(off_universe)} were off-universe")
        return 1
    spans = {(lo, hi) for _, lo, hi in plan.values()}
    print(f"{len(plan)} stocks, {len(spans)} distinct window(s)")

    rows, all_lots, failed = [], [], {}
    for sym in a.symbols:
        sig, lo, hi = plan[sym]
        cfg = copy.deepcopy(base)
        cfg.update(name=sym, symbols=[sym], universe=None, start=lo, end=hi)
        cfg["strategy_params"] = {**cfg.get("strategy_params", {}), "symbol": sym,
                                  "signals": str(sig)}
        if gated:
            cfg["strategy_params"]["entry_windows"] = [list(w) for w in entry_windows[sym]]
        cfg["persist"] = out_dir is not None
        if out_dir is not None:
            cfg["results_dir"] = str(out_dir)
        print(f"--- {sym}  {lo[:10]} -> {hi[:10]}  {sig.name}", flush=True)
        try:
            res = bt.run(bt.RunConfig(**cfg))
        except Exception as e:  # noqa: BLE001 — report and carry on with the rest
            failed[sym] = f"{type(e).__name__}: {e}"
            print(f"    FAILED {failed[sym]}")
            traceback.print_exc(limit=1)
            continue
        report, extra = build_report(res)
        if res.out_dir:
            (res.out_dir / "report.txt").write_text(report + "\n")
        lots = res.extras["lots"].assign(symbol=sym)
        tm = trade_metrics(lots)
        m, bh = res.metrics, extra.get("buy_and_hold", {})
        skips = res.extras["signals"]["skip_reason"]
        rows.append({
            "symbol": sym, "from": lo[:10], "to": hi[:10],
            "spells": len(entry_windows.get(sym, ())) or None,
            "off_univ": int(skips.eq("not_in_universe").sum()) if gated else None,
            "years": round((pd.Timestamp(hi) - pd.Timestamp(lo)).days / 365.25, 2),
            "signals": len(res.extras["signals"]), "lots": tm["n_trades"],
            "skipped": int(skips.notna().sum()),
            "win_rate": tm.get("win_rate"), "avg_r_gross": tm.get("avg_r_gross"),
            "avg_r_net": tm.get("avg_r_net"), "total_r_net": tm.get("total_r_net"),
            "profit_factor": tm.get("profit_factor"),
            "total_return": m.total_return, "cagr": m.cagr, "max_dd": m.max_drawdown,
            "exposure": m.avg_exposure, "cost_drag": m.cost_drag,
            "bh_return": bh.get("total_return"), "bh_cagr": bh.get("cagr"),
            "bh_max_dd": bh.get("max_drawdown"),
        })
        all_lots.append(lots)
        print(f"    {tm['n_trades']} lots, avg {_num(tm.get('avg_r_net'), 3)}R net, "
              f"return {_pct(m.total_return)}", flush=True)

    if not rows:
        print("no stock ran", failed)
        return 1
    per_stock = pd.DataFrame(rows).set_index("symbol")
    pooled = pd.concat(all_lots, ignore_index=True)
    ptm = trade_metrics(pooled)

    view = per_stock.copy()
    for c in ("win_rate", "total_return", "cagr", "max_dd", "exposure", "cost_drag",
              "bh_return", "bh_cagr", "bh_max_dd"):
        view[c] = view[c].map(_pct)
    for c, nd in (("avg_r_gross", 3), ("avg_r_net", 3), ("total_r_net", 1), ("profit_factor", 2)):
        view[c] = view[c].map(lambda v, nd=nd: _num(v, nd))

    cfg_note = base.get("strategy_params", {})
    # The range actually run, never the one asked for: with the universe gate on
    # the two differ, and a report header is the first thing a reader believes.
    ran = f"{per_stock['from'].min()} -> {per_stock['to'].max()}"
    windows = (ran if len(spans) == 1
               else f"{ran}, {len(spans)} distinct per-stock windows")
    out = [
        f"=== batch {batch}: {len(rows)} stocks, {base['interval']}, {windows} ===",
        f"zone_filters: {cfg_note.get('zone_filters') or 'none'}   rrr {cfg_note.get('rrr')}   "
        f"risk {cfg_note.get('risk_per_trade')}   time stop {cfg_note.get('time_stop_bars')} bars",
        ("universe: point-in-time Nifty 50 (btinfra.data.cohorts). Entries only "
         "while a stock was in the index; a lot open when it left ran on to its "
         f"own stop, target or time stop, within {tail.days} calendar days. "
         "Each stock's window (from/to) is already trimmed to its membership "
         "plus that tail, so off_univ counts only the signals left inside the "
         "window that membership still refused — the gap years of a stock that "
         "rejoined, and the tail. Everything earlier or later is out by the "
         "window itself."
         if gated else
         "universe: NOT gated (--universe none) — every signal in each file was "
         "tradable, including bars when the stock was outside the Nifty 50"),
        *([f"off-universe, not run: {', '.join(sorted(off_universe))}"]
          if off_universe else []),
        "each stock is its own account; equity columns are per stock, not a portfolio",
        *(["stocks cover different windows (see from/to): equity columns are not "
           "comparable across rows"] if len(spans) > 1 else []),
        "\n--- per stock ---", view.to_string(),
        "\n--- all trades pooled (each trade weighs the same) ---",
        f"trades        : {ptm['n_trades']}",
        f"win rate      : {_pct(ptm['win_rate'])}",
        f"avg R         : {_num(ptm['avg_r_net'], 3)} net   ({_num(ptm['avg_r_gross'], 3)} gross)",
        f"avg win/loss  : {_num(ptm['avg_win_r'])}R / {_num(ptm['avg_loss_r'])}R",
        f"profit factor : {_num(ptm['profit_factor'])}",
        f"exit reasons  : {ptm['exit_reasons']}",
    ]
    breakdowns = {}
    day_lots = _on_map(pooled, "day")
    splits = [
        ("day_atr_move_cat (pooled, lots that qualified on the day map)", day_lots,
         "day_atr_move_cat"),
        ("week_atr_move_cat (pooled, lots that qualified on the week map)",
         _on_map(pooled, "week"), "week_atr_move_cat"),
        ("maps_hit (pooled)", pooled, "maps_hit"),
        ("tp_type (pooled)", pooled, "tp_type"),
        ("year (pooled)", pooled, pooled["entry_ts"].dt.year.rename("year")),
    ]
    for title, frame, by in splits:
        if frame.empty:
            continue
        tb = trade_breakdown(frame, by)
        if isinstance(by, str) and by.endswith("atr_move_cat"):
            tb = tb.reindex([c for c in [*MOVE_CATS, "-"] if c in tb.index])
        breakdowns[title] = tb.reset_index().to_dict(orient="records")
        out += [f"\n--- by {title} ---", _table(tb)]
    if not day_lots.empty:
        out += ["\n--- stock x day_atr_move_cat: avg R net (trades), day-map lots ---",
                _crosstab(day_lots, "day_atr_move_cat").to_string()]
        cons = _consistency(day_lots, "day_atr_move_cat")
        breakdowns["day_atr_move_cat consistency"] = cons.reset_index().to_dict(orient="records")
        out += [f"\n--- day_atr_move_cat across stocks (stocks with >= {MIN_CELL} trades "
                f"in the bin) ---", cons.to_string()]
    if failed:
        out += ["\n--- failed ---", *(f"{s}: {e}" for s, e in failed.items())]
    out.append(f"\nnote: {ptm['n_trades']} trades pooled; per-stock and per-cell counts are "
               f"small, so read single cells loosely.")
    report = "\n".join(out)
    print("\n" + report)

    if out_dir is not None:
        (out_dir / "batch_report.txt").write_text(report + "\n")
        per_stock.to_csv(out_dir / "per_stock.csv")
        pooled.to_parquet(out_dir / "pooled_lots.parquet")
        (out_dir / "batch_metrics.json").write_text(json.dumps(
            {"symbols": a.symbols, "failed": failed, "pooled": ptm, "breakdowns": breakdowns,
             "base_config": base}, indent=2, default=str))
        print(f"\nbatch report: {out_dir / 'batch_report.txt'}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
