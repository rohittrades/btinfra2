"""
Run a backtest from a JSON `RunConfig` and print (and save) its report.

    ./venv/bin/python scripts/run_backtest.py configs/tp_zone_long_reliance_60m.json
    ./venv/bin/python scripts/run_backtest.py CONFIG --no-persist      # print only
    ./venv/bin/python scripts/run_backtest.py CONFIG --set slippage_bps=5 \\
        --set strategy_params.zone_filters='{"day": {"atr_move_cat": ["M","L","XL"]}}'

`--set key=value` overrides one config field (value parsed as JSON when it can
be, else taken as a string); `strategy_params.<key>` reaches into the params.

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

import pandas as pd  # noqa: E402

import btinfra as bt  # noqa: E402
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


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("config", type=Path, help="JSON file of RunConfig fields")
    p.add_argument("--no-persist", action="store_true", help="print only; write nothing")
    p.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                   help="override a config field (repeatable)")
    a = p.parse_args(argv)

    cfg_dict = _parse_set(a.set, json.loads(a.config.read_text()))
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
