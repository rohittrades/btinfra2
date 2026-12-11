"""Draw a batch run's trades, sampled by market regime, as viewer pages.

    ./venv/bin/python scripts/trade_viewer.py results/cohort67_day_tune_20261209_151601 --demo --open

Splits the run's lots (`pooled_lots.parquet`) into the regime periods of
``configs/market_regimes_nifty50.json`` by entry session, and draws random
winners (net R > 0) and losers per regime with ``btinfra.viz.trades``.

Writes one page per (regime, outcome) and an index linking them all. --demo
draws one winner and one loser per regime on a single page instead, to review
the page before drawing the samples.

Needs liveohlc on :8765 (bars). Writes to charts/trades_<run>/.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from btinfra.viz.trades import (DEFAULT_OUT, DEFAULT_REGIMES, OUTCOMES, assign_regimes,  # noqa: E402
                                load_inputs, load_regimes, render_index, render_trades_page,
                                sample_filename, sample_trades, trade_payloads)

SEED = 20261209


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("run_dir", help="a batch run folder holding pooled_lots.parquet")
    p.add_argument("--regimes", default=str(DEFAULT_REGIMES))
    p.add_argument("--per-sample", type=int, default=50, help="trades per regime and outcome")
    p.add_argument("--seed", type=int, default=SEED)
    p.add_argument("--demo", action="store_true", help="one page, one winner and one loser per regime")
    p.add_argument("--out", help="output folder (default charts/trades_<run>)")
    p.add_argument("--open", action="store_true", help="open the page in the browser when done")
    a = p.parse_args()

    run_dir = Path(a.run_dir).resolve()
    out = Path(a.out) if a.out else DEFAULT_OUT / f"trades_{run_dir.name}"
    periods, spec = load_regimes(a.regimes)
    trades = assign_regimes(pd.read_parquet(run_dir / "pooled_lots.parquet"), periods)
    regimes = list(dict.fromkeys(periods["regime"]))

    if a.demo:
        samples = sample_trades(trades, ["bull", "bear", "sideways"], 1, a.seed)
        demo = pd.concat([samples[(r, o)] for r in ["bull", "bear", "sideways"] for o in OUTCOMES])
        print(f"demo: {len(demo)} trades; fetching bars for {demo['symbol'].nunique()} stocks")
        inputs = load_inputs(demo, run_dir)
        path = render_trades_page(
            trade_payloads(demo, inputs, periods), inputs, periods, out / "demo.html",
            title=f"tp_zone_long benchmark · demo · one winner and one loser per regime",
            open_browser=a.open)
        print(path)
        return 0

    samples = sample_trades(trades, regimes, a.per_sample, a.seed)
    union = pd.concat(samples.values())
    print(f"{len(samples)} samples, {len(union)} trades; fetching bars for "
          f"{union['symbol'].nunique()} stocks")
    inputs = load_inputs(union, run_dir)
    for (regime, outcome), smp in samples.items():
        pool = int(((trades["regime"] == regime) & (trades["outcome"] == outcome)).sum())
        path = render_trades_page(
            trade_payloads(smp, inputs, periods), inputs, periods,
            out / sample_filename(regime, outcome),
            title=f"{regime} · {outcome} · {len(smp)} random of {pool:,}",
            index_href="index.html")
        print(f"  {path.name}: {len(smp)} trades, {path.stat().st_size / 1e6:.1f} MB")
    index = render_index(trades, samples, periods, spec, inputs.nifty, out / "index.html",
                         run_name=run_dir.name, seed=a.seed, per_sample=a.per_sample)
    print(index)
    if a.open:
        import webbrowser
        webbrowser.open(index.as_uri())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
