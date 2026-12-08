"""
Run a backtest from a JSON `RunConfig` and print (and save) its report.

    ./venv/bin/python scripts/run_backtest.py configs/tp_zone_long_reliance_60m.json
    ./venv/bin/python scripts/run_backtest.py CONFIG --no-persist      # print only
    ./venv/bin/python scripts/run_backtest.py CONFIG --set slippage_bps=5 \\
        --set strategy_params.zone_filters='{"day": {"atr_move_cat": ["M","L","XL"]}}'

`--set key=value` overrides one config field (value parsed as JSON when it can
be, else taken as a string); `strategy_params.<key>` reaches into the params.

**The universe is point-in-time by default** (`--universe cohorts`, the same
gate `run_batch.py` applies): the run may only enter its stock while that stock
was actually in the Nifty 50, and its window is trimmed to that membership and
padded past it so a lot open at the boundary can finish — see
`scripts/universe_gate.py`. A config that sets `entry_windows` itself is left
alone, and `--universe none` runs ungated, which is what a deliberate
single-name study of a non-index stock wants.

The report is the equity-curve metrics, frictionless buy-and-hold of the traded
symbol over the same bars, and — when the strategy keeps a trade log (`lots`) —
the signal funnel, trade stats in R and breakdowns. With persistence on, it is
written to `report.txt` and `trade_metrics.json` beside the run's other
artifacts in results/<name>_<timestamp>/.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd  # noqa: E402

import btinfra as bt
import universe_gate as ug  # noqa: E402
import strategies  # noqa: E402,F401  (registers the repo's strategies)
from btinfra.metrics import price_curve_stats, trade_breakdown, trade_metrics  # noqa: E402

SMALL_SAMPLE = 30  # below this many trades in a group, say so beside it


def _parse_set(items: list[str], cfg: dict) -> dict:
    for item in items:
        key, _, raw = item.partition("=")
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            value = raw
        target = cfg
        *parents, leaf = key.split(".")
        for k in parents:
            target = target.setdefault(k, {})
        target[leaf] = value
    return cfg


def _pct(x: float) -> str:
    return "n/a" if x is None or pd.isna(x) else f"{x * 100:,.2f}%"


def _num(x: float, nd: int = 2) -> str:
    return "n/a" if x is None or pd.isna(x) else f"{x:,.{nd}f}"


def _table(df: pd.DataFrame) -> str:
    view = df.copy()
    view["win_rate"] = view["win_rate"].map(_pct)
    for c in ("avg_r_gross", "avg_r_net", "total_r_net"):
        view[c] = view[c].map(lambda v: _num(v, 2))
    return view.to_string()


def build_report(res: bt.RunResult) -> tuple[str, dict]:
    cfg = res.config
    out = [res.summary()]
    extra: dict = {}

    symbols = cfg.resolved_symbols()
    if res.panel is not None and len(symbols) == 1:
        sym = symbols[0]
        bh = price_curve_stats(res.panel.closes[sym])
        extra["buy_and_hold"] = {"symbol": sym, **bh}
        out += [
            f"\n--- buy-and-hold {sym}, same bars, frictionless ---",
            f"total return  : {_pct(bh['total_return'])}",
            f"CAGR          : {_pct(bh['cagr'])}",
            f"Sharpe        : {_num(bh['sharpe'])}",
            f"max drawdown  : {_pct(bh['max_drawdown'])}",
        ]

    lots = res.extras.get("lots")
    if lots is None:
        return "\n".join(out), extra

    sig = res.extras.get("signals")
    if sig is not None:
        out.append("\n--- signals ---")
        for label, n in sig.attrs.get("funnel", {}).items():
            out.append(f"{label:<55}: {n}")
        skips = sig["skip_reason"].value_counts().to_dict()
        out.append(f"{'became lots':<55}: {int(sig['lot_id'].notna().sum())}")
        out.append(f"{'skipped':<55}: {skips or 0}")
        extra["funnel"] = sig.attrs.get("funnel", {})
        extra["skipped"] = skips

    tm = trade_metrics(lots)
    extra["trades"] = tm
    if tm["n_trades"]:
        extra["trades"]["capped_lots"] = int(lots["capped"].sum()) if "capped" in lots else None
        out += [
            "\n--- trades (R = P&L / amount at risk at entry; net = after charges) ---",
            f"trades        : {tm['n_trades']}"
            + (f"   ⚠ small sample (< {SMALL_SAMPLE})" if tm["n_trades"] < SMALL_SAMPLE else
               "   (small sample: read the splits below with care)"),
            f"win rate      : {_pct(tm['win_rate'])}",
            f"avg R         : {_num(tm['avg_r_net'], 3)} net   ({_num(tm['avg_r_gross'], 3)} gross)",
            f"avg win/loss  : {_num(tm['avg_win_r'])}R / {_num(tm['avg_loss_r'])}R",
            f"profit factor : {_num(tm['profit_factor'])}",
            f"total R       : {_num(tm['total_r_net'])} net",
            f"net P&L       : {_num(tm['pnl_net'])}",
            f"losing streak : {tm['max_losing_streak']} (longest, in exit order)",
            f"bars held     : {_num(tm['median_bars_held'], 0)} median",
            f"exit reasons  : {tm['exit_reasons']}",
            f"capped lots   : {extra['trades']['capped_lots']} (shrunk to fit the gross cap)",
        ]
        # (title, the lots it covers, the column or Series to group by)
        splits = [
            ("year", lots, lots["entry_ts"].dt.year.rename("year")),
            ("maps_hit", lots, "maps_hit"),
            ("tp_type", lots, "tp_type"),
            ("exit_reason", lots, "exit_reason"),
        ]
        # A map's zone move size only matters for lots that qualified on that map.
        if "maps_hit" in lots:
            for m in ("day", "week"):
                col = f"{m}_atr_move_cat"
                if col in lots:
                    on_map = lots[lots["maps_hit"].str.split("+").map(lambda ms: m in ms)]
                    splits.append((f"{col} (lots that qualified on the {m} map)", on_map, col))
        extra["breakdowns"] = {}
        for name, frame, by in splits:
            if isinstance(by, str) and by not in frame:
                continue
            if frame.empty:
                continue
            tb = trade_breakdown(frame, by)
            extra["breakdowns"][name] = tb.reset_index().to_dict(orient="records")
            out += [f"\n--- by {name} ---", _table(tb)]
    return "\n".join(out), extra


def _gate(cfg: dict) -> None:
    """Narrow this run to the stock's Nifty 50 membership, in place.

    Refusals are loud on purpose. A run on a stock that was never in the index,
    or a strategy that cannot be gated, is not a smaller result — it is a
    different experiment from the one the cohorts file describes, and it should
    say so before it spends an hour.
    """
    strategy = cfg["strategy"]
    if not ug.accepts_windows(strategy):
        print(f"universe: NOT gated — strategy '{strategy}' takes no entry_windows")
        return
    params = cfg.setdefault("strategy_params", {})
    if params.get("entry_windows") is not None:
        print("universe: entry_windows already set in the config; left as it is")
        return
    syms = cfg.get("symbols") or []
    sym = params.get("symbol") or (syms[0] if len(syms) == 1 else None)
    if sym is None or (syms and sym not in syms):
        raise SystemExit(
            f"cannot gate a run over {syms or 'no symbols'}: the gate is per stock "
            f"and this config does not name one. Use scripts/run_batch.py for "
            f"several, or --universe none.")
    windows, off = ug.plan([sym], cfg["start"], cfg["end"])
    if sym in off:
        raise SystemExit(f"{sym}: {off[sym]} ({cfg['start']} .. {cfg['end']}). "
                         f"Run it with --universe none if that is deliberate.")
    tail = ug.tail_for(cfg)
    lo, hi = ug.clip(cfg["start"], cfg["end"], windows[sym], tail)
    params["entry_windows"] = [list(w) for w in windows[sym]]
    print(f"universe: point-in-time Nifty 50 — {sym} enterable in "
          f"{len(windows[sym])} spell(s) "
          f"{', '.join(f'{a[:10]}..{b[:10]}' for a, b in windows[sym])}; "
          f"run {lo[:10]} -> {hi[:10]} (lots open at the end of a spell get "
          f"{tail.days} calendar days to finish)")
    cfg["start"], cfg["end"] = lo, hi


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("config", type=Path, help="JSON file of RunConfig fields")
    p.add_argument("--no-persist", action="store_true", help="print only; write nothing")
    p.add_argument("--universe", default="cohorts", choices=["cohorts", "none"],
                   help="cohorts (default): enter the stock only while it was in "
                        "the Nifty 50. none: trade every signal in the file")
    p.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                   help="override a config field (repeatable)")
    a = p.parse_args(argv)

    cfg_dict = _parse_set(a.set, json.loads(a.config.read_text()))
    if a.universe == "cohorts":
        _gate(cfg_dict)
    else:
        print("universe: NOT gated (--universe none) — every signal in the file is "
              "tradable, including bars when the stock was outside the Nifty 50")
    cfg = bt.RunConfig(**cfg_dict)
    if a.no_persist:
        cfg.persist = False
    res = bt.run(cfg)
    report, extra = build_report(res)
    print(report)
    if res.out_dir:
        (res.out_dir / "report.txt").write_text(report + "\n")
        (res.out_dir / "trade_metrics.json").write_text(json.dumps(extra, indent=2, default=str))
        print(f"\nreport: {res.out_dir / 'report.txt'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
