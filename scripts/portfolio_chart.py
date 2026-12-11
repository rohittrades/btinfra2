"""Draw a portfolio run's money curve beside the Nifty 50.

    ./venv/bin/python scripts/portfolio_chart.py results/tp_zone_portfolio_60l_20261211_155722 --open

Reads a ``scripts/run_portfolio.py`` run folder and writes, to
charts/portfolio_<run>/:

  portfolio_vs_nifty.html   the page, one file that opens offline
  portfolio_vs_nifty.json   the same data, for the claude.ai dashboard: replace
                            the attached file in its Sources with this one

The page is ``btinfra/viz/static/portfolio.html``, the dashboard's own page;
see ``btinfra.viz.portfolio``. Needs no services.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from btinfra.viz.portfolio import (DATA_FILE, DEFAULT_OUT, PAGE_FILE,  # noqa: E402
                                   dashboard_data, render_page, write_data)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("run_dir", help="a run_portfolio.py run folder holding portfolio_daily.csv")
    p.add_argument("--out", help="output folder (default charts/portfolio_<run>)")
    p.add_argument("--open", action="store_true", help="open the page in the browser when done")
    a = p.parse_args()

    run_dir = Path(a.run_dir).resolve()
    out = Path(a.out) if a.out else DEFAULT_OUT / f"portfolio_{run_dir.name}"
    data = dashboard_data(run_dir)
    rows, run = data["rows"], data["run"]
    print(f"{run['name']}: {len(rows)} days, {rows[0]['date']} to {rows[-1]['date']}, "
          f"phase {run['phase']}, {run['n_positions']} positions, {run['trades']:,} trades")
    print(f"  portfolio Rs {rows[0]['portfolio'] / 1e5:,.1f}L -> {rows[-1]['portfolio'] / 1e5:,.1f}L, "
          f"Nifty 50 -> {rows[-1]['nifty50'] / 1e5:,.1f}L")
    print(write_data(run_dir, out / DATA_FILE, data))
    print(render_page(run_dir, out / PAGE_FILE, data=data, open_browser=a.open))
    return 0


if __name__ == "__main__":
    sys.exit(main())
