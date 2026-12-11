"""Pages for reading a batch run's trades one at a time, sampled by market regime.

    ./venv/bin/python scripts/trade_viewer.py results/cohort67_day_tune_20261209_151601 --demo --open

Each trade (one lot of `pooled_lots.parquet`) is drawn on four panes:

* **Nifty 50 · day**: the market around the trade, shaded by regime
  (``configs/market_regimes_nifty50.json``), with the entry and exit marked;
* **<stock> · week** and **<stock> · day**: that map's demand and supply
  zones as they stood at the turning point's decision bar (the unified signal
  file's rank 1-3 DZ and SZ, and the nearest broken DZ), with the trade. The
  benchmark classes entries on the daily map only; the weekly one is context;
* **<stock> · 60minute**: the trade itself: the turning point (swing low), the
  entry at the decision bar's close, the stop and target as a risk/reward box
  from entry to exit, the exit, and the rank-1 daily DZ's classing band.

A zone is drawn as its ``band_mid`` ± 0.25 × ``day_atr_28``, on either map: the
band the position class (in_band / through_band) is measured against. The
signal files do not carry zonedet's own band edges.

Nothing after the tune phase is drawn: every series stops at its last bar on
or before the tune end, so a page cannot show the holdout.

Like turningpoint's pages, each file is self-contained: library and data
inlined, so it opens offline.
"""

from __future__ import annotations

import json
import webbrowser
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, Mapping, Optional

import numpy as np
import pandas as pd

from ..config import PHASES
from ..data.api import ApiSource

__all__ = ["load_regimes", "assign_regimes", "regime_stats", "sample_trades", "load_inputs",
           "trade_payloads", "render_trades_page", "render_index", "sample_filename", "OUTCOMES"]

_STATIC = Path(__file__).resolve().parent / "static"
_TEMPLATE = _STATIC / "trades.html"
_LIB = _STATIC / "lightweight-charts.standalone.production.js"
_REPO = Path(__file__).resolve().parents[2]
DEFAULT_REGIMES = _REPO / "configs" / "market_regimes_nifty50.json"
DEFAULT_OUT = _REPO / "charts"

#: The sample a trade falls in by its net R: a winner made money after costs.
OUTCOMES: tuple[str, ...] = ("winners", "losers")

#: Regime colours, shared by the page and the index.
REGIME_COLORS: dict[str, str] = {"bull": "#26a69a", "bear": "#ef5350", "sideways": "#e0a43a"}

#: The classing band's half-width, in daily ATRs (turningpoint's in_band edge).
BAND_DATR = 0.25

#: Bars each trade carries, either side of it.
H60_BEFORE, H60_AFTER = 140, 30      # 60minute bars before the entry / after the exit
DAY_BEFORE, DAY_AFTER = 270, 40      # sessions before the entry / after the exit
WEEK_BEFORE, WEEK_AFTER = 170, 12    # weeks before the entry / after the exit
NIFTY_FROM = "2014-06-01"
#: Zone maps drawn, and the slots each carries in the unified file.
ZONE_MAPS: tuple[str, ...] = ("week", "day")
_SLOTS = (("dz", ("rank1", "rank2", "rank3", "broken")), ("sz", ("rank1", "rank2", "rank3")))

#: Zone fields read from the unified file, per zone slot.
_ZONE_FIELDS = ("zone_start", "band_mid", "atr_move_cat", "trend", "regime",
                "origin", "displacement")


# --------------------------------------------------------------------------
# regimes and samples
# --------------------------------------------------------------------------
def load_regimes(path: str | Path = DEFAULT_REGIMES) -> tuple[pd.DataFrame, dict]:
    """The regime periods as a frame (name, regime, start, end, pivots), and the file."""
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    periods = pd.DataFrame(spec["periods"])
    periods["start"] = pd.to_datetime(periods["start"])
    periods["end"] = pd.to_datetime(periods["end"])
    if (periods["start"].iloc[1:].values <= periods["end"].iloc[:-1].values).any():
        raise ValueError(f"{path}: regime periods overlap or are out of order")
    return periods, spec


def assign_regimes(trades: pd.DataFrame, periods: pd.DataFrame) -> pd.DataFrame:
    """`trades` with `period` and `regime` columns, by the entry's session.

    Raises if a trade falls outside every period.
    """
    out = trades.copy()
    day = out["entry_ts"].dt.normalize()
    out["period"] = None
    out["regime"] = None
    for p in periods.itertuples():
        m = (day >= p.start) & (day <= p.end)
        out.loc[m, "period"] = p.name
        out.loc[m, "regime"] = p.regime
    if out["period"].isna().any():
        bad = out.loc[out["period"].isna(), "entry_ts"]
        raise ValueError(f"{len(bad)} trade(s) outside every regime period, e.g. {bad.iloc[0]}")
    out["outcome"] = np.where(out["r_net"] > 0, "winners", "losers")
    return out


def regime_stats(trades: pd.DataFrame, by: str) -> pd.DataFrame:
    """Trades, winners, losers, win rate, mean/t/total net R, per `by` group."""
    def one(g: pd.DataFrame) -> pd.Series:
        r = g["r_net"]
        sd = r.std(ddof=1)
        return pd.Series({
            "trades": len(r), "winners": int((r > 0).sum()), "losers": int((r <= 0).sum()),
            "win_rate": float((r > 0).mean()), "avg_r": float(r.mean()),
            "t": float(r.mean() / sd * np.sqrt(len(r))) if len(r) > 1 and sd > 0 else float("nan"),
            "total_r": float(r.sum()),
        })
    return trades.groupby(by, sort=False).apply(one, include_groups=False)


def sample_trades(trades: pd.DataFrame, regimes: Iterable[str], n: int,
                  seed: int) -> dict[tuple[str, str], pd.DataFrame]:
    """Up to `n` random trades per (regime, outcome), each sorted by entry time.

    Each sample draws from its own generator, seeded by (`seed`, regime,
    outcome), so changing `n` or adding a regime leaves the others' draws
    alone: a sample of 50 is the first 50 of the same shuffle a sample of 80
    starts with.
    """
    out = {}
    for ri, regime in enumerate(regimes):
        for oi, outcome in enumerate(OUTCOMES):
            pool = trades[(trades["regime"] == regime) & (trades["outcome"] == outcome)]
            pool = pool.sort_values(["entry_ts", "symbol", "lot_id"])
            order = np.random.default_rng([seed, ri, oi]).permutation(len(pool))
            out[(regime, outcome)] = pool.iloc[order[:n]].sort_values("entry_ts")
    return out


# --------------------------------------------------------------------------
# inputs: bars and signal rows
# --------------------------------------------------------------------------
def _tune_end() -> pd.Timestamp:
    return pd.Timestamp(PHASES["tune"][1]) + pd.Timedelta(hours=23, minutes=59, seconds=59)


def _fetch(source: ApiSource, symbol: str, interval: str, start: str) -> pd.DataFrame:
    # ApiSource's end is a cutoff on bar close: the holdout's first midnight
    # admits every tune bar and nothing after it. Clipped again to be sure.
    end = pd.Timestamp(PHASES["tune"][1]) + pd.Timedelta(days=1)
    f = source.get(symbol, interval, pd.Timestamp(start).to_pydatetime(), end.to_pydatetime())
    return f[f.index <= _tune_end()]


@dataclass
class Inputs:
    """Everything the pages are drawn from, fetched once per symbol."""
    h60: dict[str, pd.DataFrame]
    day: dict[str, pd.DataFrame]
    week: dict[str, pd.DataFrame]
    nifty: pd.DataFrame
    signals: dict[str, pd.DataFrame]


def load_inputs(trades: pd.DataFrame, run_dir: str | Path, *,
                progress: bool = True) -> Inputs:
    """Bars (liveohlc) and signal rows (each stock's unified file, as its run read it)."""
    run_dir = Path(run_dir)
    stocks = ApiSource(type="stock")
    h60, day, week, signals = {}, {}, {}, {}
    symbols = sorted(trades["symbol"].unique())
    for k, sym in enumerate(symbols, 1):
        if progress:
            print(f"  [{k}/{len(symbols)}] {sym}", flush=True)
        h60[sym] = _fetch(stocks, sym, "60minute", "2015-01-01")
        day[sym] = _fetch(stocks, sym, "day", "2013-06-01")
        week[sym] = _fetch(stocks, sym, "week", "2011-01-01")
        signals[sym] = _signal_rows(run_dir, sym, trades.loc[trades["symbol"] == sym, "tp"])
    nifty = _fetch(ApiSource(type="index"), "NIFTY50", "day", NIFTY_FROM)
    return Inputs(h60, day, week, nifty, signals)


def _stock_run_config(run_dir: Path, symbol: str) -> dict:
    hits = sorted(p for p in run_dir.iterdir()
                  if p.is_dir() and p.name.rsplit("_", 2)[0] == symbol)
    if len(hits) != 1:
        raise FileNotFoundError(f"expected one run folder for {symbol} in {run_dir}, "
                                f"found {[p.name for p in hits]}")
    return json.loads((hits[0] / "config.json").read_text(encoding="utf-8"))


def _signal_rows(run_dir: Path, symbol: str, tps: Iterable[int]) -> pd.DataFrame:
    """The unified and position rows (daily and weekly) of these turning points.

    Only decision-time columns: no `forward_*` is read.
    """
    unified = Path(_stock_run_config(run_dir, symbol)["strategy_params"]["signals"])
    stem = unified.name.removeprefix("unified_")
    zone_cols = [f"zone_{m}_{zt}_{slot}_{f}" for m in ZONE_MAPS
                 for zt, slots in _SLOTS for slot in slots for f in _ZONE_FIELDS]
    cols = ["side", "tp_type", "extreme_ts", "decision_ts", "price", "decision_close",
            "atr", "move", "day_atr_28", *(f"zone_{m}_dz_broken_at" for m in ZONE_MAPS),
            *zone_cols]
    rows = pd.read_parquet(unified, columns=cols)
    for m, prefix in (("day", "position_"), ("week", "position_week_")):
        pos = pd.read_parquet(unified.with_name(prefix + stem),
                              columns=[f"zone_{m}_dz_rank1_offset_day_atr",
                                       f"zone_{m}_dz_rank1_offset_class"])
        if not pos.index.equals(rows.index):
            raise ValueError(f"{prefix}{stem} does not match {unified.name} row for row")
        rows = rows.join(pos)
    return rows.loc[list(tps)]


# --------------------------------------------------------------------------
# payload
# --------------------------------------------------------------------------
def _t(ts) -> Optional[int]:
    """Epoch seconds, reading the naive IST stamp as UTC so the chart shows IST."""
    return None if ts is None or pd.isna(ts) else int(pd.Timestamp(ts).value // 10**9)


def _epochs(index: pd.DatetimeIndex) -> list[int]:
    return pd.DatetimeIndex(index).as_unit("s").asi8.tolist()


def _num(v, nd=2) -> Optional[float]:
    return None if v is None or pd.isna(v) else round(float(v), nd)


def _candles(f: pd.DataFrame) -> list[list]:
    t = _epochs(f.index)
    return [[ti, round(o, 2), round(h, 2), round(lo, 2), round(c, 2)]
            for ti, o, h, lo, c in zip(t, f["open"].tolist(), f["high"].tolist(),
                                        f["low"].tolist(), f["close"].tolist())]


def _zones(sig: pd.Series, zone_map: str) -> list[dict]:
    """One zone map's zones for a turning point, each as a box from its start."""
    datr = float(sig["day_atr_28"])
    broken_at = sig[f"zone_{zone_map}_dz_broken_at"]
    out = []
    for zt, slots in _SLOTS:
        for slot in slots:
            pre = f"zone_{zone_map}_{zt}_{slot}_"
            mid = sig[pre + "band_mid"]
            if pd.isna(mid):
                continue
            broken = slot == "broken"
            out.append({
                "type": zt.upper(), "rank": None if broken else int(slot[-1]),
                "state": "broken" if broken else "intact",
                "mid": _num(mid), "lo": _num(mid - BAND_DATR * datr),
                "hi": _num(mid + BAND_DATR * datr),
                "t1": _t(sig[pre + "zone_start"]),
                "t2": _t(broken_at) if broken else None,
                "start": str(sig[pre + "zone_start"])[:10],
                "broken_at": str(broken_at)[:10] if broken else None,
                "cat": sig[pre + "atr_move_cat"], "trend": sig[pre + "trend"],
                "zregime": sig[pre + "regime"], "origin": sig[pre + "origin"],
                "disp": _num(sig[pre + "displacement"]),
            })
    return out


def _excursions(h60: pd.DataFrame, entry_i: int, exit_i: int, lot) -> tuple:
    """Best and worst price reached while the lot was open, in R from the entry.

    The bars after the entry bar and before the exit bar count in full. The exit
    bar counts in full only for a time or end-of-window exit (held to its close);
    a stop or target exit counts its fill, since the bar's range beyond the level
    may have come after the exit.
    """
    held = h60.iloc[entry_i + 1:exit_i]
    hi = [held["high"].max()] if len(held) else []
    lo = [held["low"].min()] if len(held) else []
    if lot.exit_reason in ("time", "end"):
        hi.append(h60["high"].iloc[exit_i]); lo.append(h60["low"].iloc[exit_i])
    else:
        hi.append(lot.exit_px); lo.append(lot.exit_px)
    risk = lot.entry_px - lot.stop
    return (max(hi) - lot.entry_px) / risk, (lot.entry_px - min(lo)) / risk


def _pct(a, b) -> Optional[float]:
    return None if a is None or b is None or pd.isna(a) or pd.isna(b) else round((b / a - 1) * 100, 2)


def trade_payloads(sample: pd.DataFrame, inputs: Inputs,
                   periods: pd.DataFrame) -> list[dict]:
    """One JSON-ready dict per trade of `sample`, with its bars."""
    nifty = inputs.nifty["close"]
    out = []
    for lot in sample.itertuples():
        h60, day = inputs.h60[lot.symbol], inputs.day[lot.symbol]
        sig = inputs.signals[lot.symbol].loc[lot.tp]
        if pd.Timestamp(sig["decision_ts"]) != lot.entry_ts:
            raise ValueError(f"{lot.symbol} lot {lot.lot_id}: tp {lot.tp} decided at "
                             f"{sig['decision_ts']}, but the lot entered at {lot.entry_ts}")
        e_i = h60.index.get_loc(lot.entry_ts)
        x_i = h60.index.get_loc(lot.exit_ts)
        if abs(h60["close"].iloc[e_i] - lot.entry_px) > 1e-6 * lot.entry_px:
            raise ValueError(f"{lot.symbol} lot {lot.lot_id}: entry {lot.entry_px} is not "
                             f"the {lot.entry_ts} close {h60['close'].iloc[e_i]}")
        x_i_ext = h60.index.get_indexer([pd.Timestamp(sig["extreme_ts"])])[0]
        first = max(0, min(e_i - H60_BEFORE, (x_i_ext if x_i_ext >= 0 else e_i) - 20))
        h60_win = h60.iloc[first:x_i + H60_AFTER + 1]

        e_day, x_day = lot.entry_ts.normalize(), lot.exit_ts.normalize()
        d_e = day.index.searchsorted(e_day)
        d_x = day.index.searchsorted(x_day)
        day_win = day.iloc[max(0, d_e - DAY_BEFORE):d_x + DAY_AFTER + 1]
        week = inputs.week[lot.symbol]
        w_e = week.index.searchsorted(e_day, side="right") - 1     # the week bar holding the entry
        w_x = week.index.searchsorted(x_day, side="right") - 1
        week_win = week.iloc[max(0, w_e - WEEK_BEFORE):w_x + WEEK_AFTER + 1]

        mfe, mae = _excursions(h60, e_i, x_i, lot)
        n_e = nifty.index.searchsorted(e_day)
        nifty_entry = nifty.iloc[n_e - 1] if n_e > 0 else None   # last close before the entry session
        nifty_exit = nifty.asof(x_day)
        nifty_pre = nifty.iloc[n_e - 21] if n_e > 20 else None
        dz1_start = sig["zone_day_dz_rank1_zone_start"]
        age = (int(day.index.searchsorted(e_day) - day.index.searchsorted(dz1_start))
               if pd.notna(dz1_start) else None)
        wdz1_start = sig["zone_week_dz_rank1_zone_start"]
        wage = (int(w_e - week.index.searchsorted(wdz1_start))
                if pd.notna(wdz1_start) else None)
        wclass = sig["zone_week_dz_rank1_offset_class"]
        per = periods[periods["name"] == lot.period].iloc[0]

        out.append({
            "lot": lot.lot_id, "symbol": lot.symbol, "tp": int(lot.tp),
            "regime": lot.regime, "period": lot.period,
            "period_span": f"{per.start:%Y-%m-%d} → {per.end:%Y-%m-%d}",
            "win": bool(lot.r_net > 0),
            "entry_t": _t(lot.entry_ts), "entry_ts": f"{lot.entry_ts:%Y-%m-%d %H:%M}",
            "entry_px": _num(lot.entry_px), "stop": _num(lot.stop), "target": _num(lot.target),
            "risk": _num(lot.risk_per_share), "shares": int(lot.shares),
            "exit_t": _t(lot.exit_ts), "exit_ts": f"{lot.exit_ts:%Y-%m-%d %H:%M}",
            "exit_px": _num(lot.exit_px), "exit_reason": lot.exit_reason,
            "bars_held": int(lot.bars_held),
            "r_net": _num(lot.r_net, 3), "r_gross": _num(lot.r_gross, 3),
            "cost_r": _num(lot.r_gross - lot.r_net, 3),
            "mfe_r": _num(mfe), "mae_r": _num(mae),
            "tp_type": lot.tp_type, "day_class": lot.day_class,
            "move_cat": lot.day_atr_move_cat,
            "extreme_t": _t(sig["extreme_ts"]), "extreme_ts": f"{sig['extreme_ts']:%Y-%m-%d %H:%M}",
            "extreme_px": _num(sig["price"]), "atr": _num(sig["atr"]),
            "move_atr": _num(sig["move"] / sig["atr"]) if sig["atr"] else None,
            "day_atr": _num(sig["day_atr_28"]),
            "offset_datr": _num(sig["zone_day_dz_rank1_offset_day_atr"]),
            "dz1_age": age,
            "week_class": None if pd.isna(wclass) else str(wclass),
            "week_offset_datr": _num(sig["zone_week_dz_rank1_offset_day_atr"]),
            "wdz1_age": wage,
            "nifty_pre20": _pct(nifty_pre, nifty_entry),
            "nifty_trade": _pct(nifty_entry, nifty_exit),
            "zones": _zones(sig, "day"), "wzones": _zones(sig, "week"),
            "h60": _candles(h60_win), "day": _candles(day_win), "week": _candles(week_win),
        })
    return out


def _nifty_payload(nifty: pd.DataFrame, periods: pd.DataFrame) -> dict:
    regime = [None] * len(nifty)
    for p in periods.itertuples():
        m = (nifty.index >= p.start) & (nifty.index <= p.end)
        for i in np.flatnonzero(m):
            regime[i] = p.regime
    return {"candles": _candles(nifty), "regime": regime}


# --------------------------------------------------------------------------
# render
# --------------------------------------------------------------------------
def render_trades_page(trades: list[dict], inputs: Inputs, periods: pd.DataFrame,
                       path: str | Path, *, title: str, subtitle: str = "",
                       index_href: Optional[str] = None,
                       open_browser: bool = False) -> Path:
    """Write one page of trades and return its path."""
    if not trades:
        raise ValueError("No trades to draw.")
    data = {
        "title": title, "subtitle": subtitle, "index_href": index_href,
        "trades": trades, "nifty": _nifty_payload(inputs.nifty, periods),
        "regime_colors": REGIME_COLORS, "band_datr": BAND_DATR,
    }
    html = (_TEMPLATE.read_text(encoding="utf-8")
            .replace("__TITLE__", title)
            .replace("__LIB__", _LIB.read_text(encoding="utf-8"))
            .replace("__DATA__", json.dumps(data, separators=(",", ":"))))
    path = Path(path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8")
    if open_browser:
        webbrowser.open(path.as_uri())
    return path


# --------------------------------------------------------------------------
# index
# --------------------------------------------------------------------------
_INDEX_TEMPLATE = _STATIC / "trades_index.html"


def sample_filename(regime: str, outcome: str) -> str:
    return f"{regime}_{outcome}.html"


def _esc(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _badge(regime: str) -> str:
    return f'<span class="badge" style="background:{REGIME_COLORS[regime]}">{regime}</span>'


def _r(v: float, nd: int = 3) -> str:
    cls = "win" if v > 0 else "loss" if v < 0 else ""
    return f'<span class="{cls}">{v:+.{nd}f}</span>'


def render_index(trades: pd.DataFrame, samples: Mapping[tuple[str, str], pd.DataFrame],
                 periods: pd.DataFrame, spec: dict, nifty: pd.DataFrame, path: str | Path, *,
                 run_name: str, seed: int, per_sample: int) -> Path:
    """Write the index: the regimes, their stats, and a link to every sample and trade."""
    close = nifty["close"]
    rows = []
    stats = regime_stats(trades, "period")
    for p in periods.itertuples():
        before = close[close.index < p.start]
        a = before.iloc[-1] if len(before) else close.iloc[0]
        b = close.asof(p.end)
        s = stats.loc[p.name]
        rows.append(
            f"<tr><td class='l'>{_esc(p.name)}</td><td class='l'>{_badge(p.regime)}</td>"
            f"<td class='n'>{p.start:%Y-%m-%d}</td><td class='n'>{p.end:%Y-%m-%d}</td>"
            f"<td class='n'>{a:,.0f} → {b:,.0f}</td><td class='n'>{(b / a - 1) * 100:+.1f}%</td>"
            f"<td class='n'>{int(s.trades):,}</td><td class='n'>{s.win_rate * 100:.1f}%</td>"
            f"<td class='n'>{_r(s.avg_r)}</td><td class='n'>{s.t:+.2f}</td>"
            f"<td class='n'>{_r(s.total_r, 1)}</td></tr>")
    period_table = (
        "<table><tr><th class='l'>period</th><th class='l'>regime</th><th>from</th><th>to</th>"
        "<th>Nifty 50</th><th>change</th><th>trades</th><th>win rate</th><th>avg R net</th>"
        "<th>t</th><th>total R</th></tr>" + "".join(rows) + "</table>")

    regimes = list(dict.fromkeys(periods["regime"]))
    rstats = regime_stats(trades, "regime")
    rrows = []
    for reg in regimes:
        s = rstats.loc[reg]
        rrows.append(
            f"<tr><td class='l'>{_badge(reg)}</td><td class='n'>{int(s.trades):,}</td>"
            f"<td class='n'>{int(s.winners):,}</td><td class='n'>{int(s.losers):,}</td>"
            f"<td class='n'>{s.win_rate * 100:.1f}%</td><td class='n'>{_r(s.avg_r)}</td>"
            f"<td class='n'>{s.t:+.2f}</td><td class='n'>{_r(s.total_r, 1)}</td></tr>")
    s = regime_stats(trades.assign(all="all"), "all").loc["all"]
    rrows.append(
        f"<tr><td class='l'><b>all</b></td><td class='n'>{int(s.trades):,}</td>"
        f"<td class='n'>{int(s.winners):,}</td><td class='n'>{int(s.losers):,}</td>"
        f"<td class='n'>{s.win_rate * 100:.1f}%</td><td class='n'>{_r(s.avg_r)}</td>"
        f"<td class='n'>{s.t:+.2f}</td><td class='n'>{_r(s.total_r, 1)}</td></tr>")
    regime_table = (
        "<table><tr><th class='l'>regime</th><th>trades</th><th>winners</th><th>losers</th>"
        "<th>win rate</th><th>avg R net</th><th>t</th><th>total R</th></tr>"
        + "".join(rrows) + "</table>")

    cards = []
    for reg in regimes:
        for outcome in OUTCOMES:
            smp = samples[(reg, outcome)]
            pool = int(((trades["regime"] == reg) & (trades["outcome"] == outcome)).sum())
            href = sample_filename(reg, outcome)
            reasons = ", ".join(f"{k} {v}" for k, v in smp["exit_reason"].value_counts().items())
            items = "".join(
                f"<li><a href='{href}#{k}'>{_esc(t.symbol)} {t.entry_ts:%Y-%m-%d}</a> "
                f"{_r(t.r_net, 2)} {_esc(t.exit_reason)}</li>"
                for k, t in enumerate(smp.itertuples(), 1))
            cards.append(
                f"<div class='sample'><h3>{_badge(reg)} <a href='{href}'>{outcome}</a></h3>"
                f"<div class='meta'>{len(smp)} random of {pool:,} · avg R net "
                f"{smp['r_net'].mean():+.3f} · "
                + " · ".join(f"{_esc(k)} {v}" for k, v in smp["period"].value_counts().items()) +
                f"<br>exits: {reasons}</div>"
                f"<details><summary>the {len(smp)} trades, in time order</summary>"
                f"<ol class='trades'>{items}</ol></details></div>")

    body = f"""
<h1>tp_zone_long benchmark · trades by market regime</h1>
<p>Run <code>{_esc(run_name)}</code> · tune phase 2015-2022 · {len(trades):,} trades.
Each sample is {per_sample} trades drawn at random (seed {seed}) from one regime's winners
(net R &gt; 0) or losers (net R ≤ 0), shown in time order. Each opens on the trade viewer: Nifty 50,
the stock's weekly and daily zones, and the trade on 60-minute bars; ◀ ▶ or the arrow keys move
between trades.</p>
<div id="nifty"></div>
<h2>Regimes</h2>
<p class="note">{_esc(spec.get("basis", ""))}</p>
{period_table}
<h2>By regime</h2>
{regime_table}
<h2>Samples</h2>
<div class="samples">{"".join(cards)}</div>
<p style="margin-top:22px">Regimes: <code>configs/market_regimes_nifty50.json</code>.
Nothing after the tune end ({PHASES["tune"][1]}) is drawn.</p>
"""
    t_close = close.index
    pspans = []
    for p in periods.itertuples():
        inside = t_close[(t_close >= p.start) & (t_close <= p.end)]
        pspans.append({"name": p.name, "regime": p.regime,
                       "t1": _t(inside[0]), "t2": _t(inside[-1])})
    data = {"candles": _candles(nifty[nifty.index >= "2014-09-01"]), "periods": pspans,
            "colors": REGIME_COLORS}
    title = f"tp_zone_long benchmark · trades by market regime"
    html = (_INDEX_TEMPLATE.read_text(encoding="utf-8")
            .replace("__TITLE__", title)
            .replace("__BODY__", body)
            .replace("__LIB__", _LIB.read_text(encoding="utf-8"))
            .replace("__DATA__", json.dumps(data, separators=(",", ":"))))
    path = Path(path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8")
    return path
