"""A portfolio run's money curve beside the Nifty 50, as a page.

One page, two homes. ``static/portfolio.html`` is the page of the claude.ai
dashboard "tp_zone_long portfolio vs Nifty 50"; it reads one data file,
:func:`dashboard_data`, as two datasets (``daily`` and ``run``). Locally,
``static/portfolio_local.html`` wraps the same page with a small stand-in for
the dashboard's runtime and inlines d3, so :func:`render_page` writes a single
file that opens from disk, offline.

Input is a ``scripts/run_portfolio.py`` run folder: ``portfolio_daily.csv``
(the account and the Nifty 50 scaled to the same capital, at each day's close),
``config.json`` and ``lots.parquet``.
"""

from __future__ import annotations

import inspect
import json
import subprocess
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd

from ..config import PHASES

_STATIC = Path(__file__).resolve().parent / "static"
_PAGE = _STATIC / "portfolio.html"
_WRAPPER = _STATIC / "portfolio_local.html"
_LIB = _STATIC / "d3.min.js"
_REPO = Path(__file__).resolve().parents[2]

DEFAULT_OUT = _REPO / "charts"
DATA_FILE = "portfolio_vs_nifty.json"
PAGE_FILE = "portfolio_vs_nifty.html"


def daily_rows(run_dir: str | Path) -> pd.DataFrame:
    """One row per trading day: the account's and the Nifty 50's value (Rs,
    both from the same starting capital) and each one's fall from its own
    previous high."""
    d = pd.read_csv(Path(run_dir) / "portfolio_daily.csv", index_col=0, parse_dates=True)
    if "nifty50" not in d.columns:
        raise ValueError(f"{run_dir}: portfolio_daily.csv has no nifty50 column "
                         "(was the run made with --no-benchmark?)")
    rows = pd.DataFrame({
        "date": d.index.strftime("%Y-%m-%d"),
        "portfolio": d["equity"].round(0).to_numpy(),
        "nifty50": d["nifty50"].round(0).to_numpy(),
        "portfolio_drawdown": (d["equity"] / d["equity"].cummax() - 1).round(5).to_numpy(),
        "nifty50_drawdown": (d["nifty50"] / d["nifty50"].cummax() - 1).round(5).to_numpy(),
    })
    if rows.isna().any().any():
        bad = rows[rows.isna().any(axis=1)]["date"].tolist()
        raise ValueError(f"{run_dir}: days without both values: {bad[:5]}")
    return rows


def phase_of(start: str, end: str) -> str:
    """The phase whose dates the run spans exactly ("tune", "holdout", "all"),
    else "custom"."""
    span = (str(start)[:10], str(end)[:10])
    return next((name for name, window in PHASES.items() if tuple(window) == span), "custom")


def run_info(run_dir: str | Path) -> dict:
    """The run's settings that the page names, as one row."""
    run_dir = Path(run_dir)
    cfg = json.loads((run_dir / "config.json").read_text(encoding="utf-8"))
    lots = pd.read_parquet(run_dir / "lots.parquet", columns=["entry_ts"])
    return {
        "name": cfg["name"],
        "phase": phase_of(cfg["start"], cfg["end"]),
        "n_positions": int(cfg["strategy_params"]["n_positions"]),
        "initial_capital": float(cfg["initial_capital"]),
        "product": cfg["product"],
        "slippage_bps": float(cfg["slippage_bps"]),
        "trades": int(len(lots)),
        "first_trade": lots["entry_ts"].min().strftime("%Y-%m-%d") if len(lots) else None,
    }


def _commit() -> str:
    try:
        sha = subprocess.run(["git", "-C", str(_REPO), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(_REPO), "status", "--porcelain", "--", "btinfra/viz"],
                               capture_output=True, text=True, check=True).stdout.strip()
        return sha + (" with uncommitted changes" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown commit"


def dashboard_data(run_dir: str | Path) -> dict:
    """The data file: ``rows`` (daily), ``run`` (settings) and ``meta``, which
    the dashboard's Sources shows beside the rows."""
    run_dir = Path(run_dir).resolve()
    code = "\n\n".join(inspect.getsource(f) for f in (daily_rows, phase_of, run_info))
    return {
        "rows": daily_rows(run_dir).to_dict(orient="records"),
        "run": run_info(run_dir),
        "meta": [
            {"label": "Run folder", "value": str(run_dir)},
            {"label": "Made by", "value": f"btinfra/viz/portfolio.py (btinfra2 {_commit()}), "
                                          f"{datetime.now():%Y-%m-%d %H:%M}"},
            {"label": "portfolio.py", "value": code, "type": "code", "lang": "python"},
        ],
    }


def write_data(run_dir: str | Path, path: str | Path, data: Optional[dict] = None) -> Path:
    """Write the dashboard's data file and return its path."""
    path = Path(path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data or dashboard_data(run_dir), separators=(",", ":")), encoding="utf-8")
    return path


def render_page(run_dir: str | Path, path: str | Path, *, data: Optional[dict] = None,
                open_browser: bool = False) -> Path:
    """Write the page as one self-contained HTML file and return its path."""
    data = data or dashboard_data(run_dir)
    run = data["run"]
    footer = (f"{run['name']} · {run['trades']:,} trades · from {data['meta'][0]['value']} · "
              f"{data['meta'][1]['value']}")
    payload = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    html = (_WRAPPER.read_text(encoding="utf-8")
            .replace("__TITLE__", _esc(f"{run['name']} vs Nifty 50"))
            .replace("__FOOTER__", _esc(footer))
            .replace("__DATA__", payload)
            .replace("__PAGE__", _PAGE.read_text(encoding="utf-8"))
            .replace("__LIB__", _LIB.read_text(encoding="utf-8")))
    path = Path(path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8")
    if open_browser:
        webbrowser.open(path.as_uri())
    return path


def _esc(s: str) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
