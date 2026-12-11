"""How far the Nifty 50 moved over each trade, by the trade's outcome.

    ./venv/bin/python scripts/nifty_by_outcome.py results/cohort67_day_tune_20261209_151601

Draws a random share of a batch run's lots (`pooled_lots.parquet`), labels each

  * **breakeven**: a time-stop exit with net R in [-0.25, +0.25]
  * **winner**:    any other lot with net R > 0
  * **loser**:     any other lot with net R <= 0

and measures the Nifty 50's % change from the trade's entry fill to its exit
fill, on the index's 60-minute bars, timed as the engine fills:

  * entry: the close of the entry bar (the strategy fills at its decision close)
  * exit:  the open of the exit bar for gap exits (stop_gap, target_gap), which
           fill there; the close of the exit bar for everything else. Stops and
           targets fill somewhere inside that hour, so their index move is
           approximate to within the exit bar.

Writes sample.csv (one row per sampled lot), hist.csv (share of each class per
1% bucket), summary.txt and chart.html (the three distributions as small
multiples) to results/nifty_by_outcome_<run>_<stamp>/. Needs liveohlc on :8765.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from btinfra.data.api import ApiSource  # noqa: E402

SEED = 20261210
CLASSES = ("winner", "loser", "breakeven")
OPEN_FILLS = ("stop_gap", "target_gap")
EDGES = [-np.inf, -5, -4, -3, -2, -1, 0, 1, 2, 3, 4, 5, np.inf]


def classify(lots: pd.DataFrame, band: float) -> pd.Series:
    be = (lots["exit_reason"] == "time") & lots["r_net"].between(-band, band)
    return pd.Series(np.where(be, "breakeven", np.where(lots["r_net"] > 0, "winner", "loser")),
                     index=lots.index)


def nifty_move(lots: pd.DataFrame, nifty: pd.DataFrame) -> pd.DataFrame:
    """Index level at each lot's entry and exit fill, and the % change between."""
    for col in ("entry_ts", "exit_ts"):
        missing = ~lots[col].isin(nifty.index)
        if missing.any():
            raise SystemExit(f"{missing.sum()} {col} values have no Nifty 60-minute bar, "
                             f"e.g. {lots.loc[missing, col].iloc[0]}")
    entry = nifty["close"].reindex(lots["entry_ts"]).to_numpy()
    at_open = lots["exit_reason"].isin(OPEN_FILLS).to_numpy()
    exit_ = np.where(at_open, nifty["open"].reindex(lots["exit_ts"]).to_numpy(),
                     nifty["close"].reindex(lots["exit_ts"]).to_numpy())
    return pd.DataFrame({"nifty_entry": entry, "nifty_exit": exit_,
                         "nifty_pct": (exit_ / entry - 1) * 100}, index=lots.index)


def describe(x: pd.Series) -> dict:
    q = x.quantile([0.10, 0.25, 0.50, 0.75, 0.90])
    return {"n": len(x), "mean": x.mean(), "sd": x.std(), "p10": q[0.10], "p25": q[0.25],
            "median": q[0.50], "p75": q[0.75], "p90": q[0.90], "pct_up": (x > 0).mean() * 100}


def welch(a: pd.Series, b: pd.Series) -> tuple[float, float]:
    diff = a.mean() - b.mean()
    return diff, diff / np.sqrt(a.var() / len(a) + b.var() / len(b))


# --------------------------------------------------------------------------
# chart: one histogram per class, shared axes (small multiples)
# --------------------------------------------------------------------------
CHART_LO, CHART_HI = -8, 11          # 1% bins; the end bins also hold everything beyond
CLASS_TITLES = {"winner": "Winners", "loser": "Losers", "breakeven": "Breakevens"}

_CHART_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Nifty 50 move over the trade, by outcome</title>
<style>
.viz-root { color-scheme: light; --surface-1:#ffffff; --text-primary:#191919; --text-secondary:#666666;
  --grid:#e7e7e7; --axis:#c2c2c2; --border:rgba(11,11,11,0.10);
  --s-winner:#257de0; --s-loser:#f47230; --s-breakeven:#00b894; }
@media (prefers-color-scheme: dark) { :root:where(:not([data-theme="light"])) .viz-root {
  color-scheme: dark; --surface-1:#191919; --text-primary:#efefef; --text-secondary:#9c9c9c;
  --grid:#303030; --axis:#474747; --border:rgba(255,255,255,0.10);
  --s-winner:#338ced; --s-loser:#e76624; --s-breakeven:#00a888; } }
:root[data-theme="dark"] .viz-root { color-scheme: dark; --surface-1:#191919; --text-primary:#efefef;
  --text-secondary:#9c9c9c; --grid:#303030; --axis:#474747; --border:rgba(255,255,255,0.10);
  --s-winner:#338ced; --s-loser:#e76624; --s-breakeven:#00a888; }
body { margin:0; }
.viz-root { background:var(--surface-1); color:var(--text-primary); min-height:100vh; padding:24px 28px;
  box-sizing:border-box; font:14px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }
h1 { font-size:18px; font-weight:600; margin:0 0 4px; }
.sub { color:var(--text-secondary); margin:0 0 16px; max-width:820px; }
#chart { width:100%; max-width:820px; height:auto; display:block; }
svg text { font-size:12px; fill:var(--text-secondary); font-variant-numeric:tabular-nums; }
svg .head { font-size:13px; fill:var(--text-primary); font-weight:600; }
svg .head tspan.dim { font-weight:400; fill:var(--text-secondary); }
svg .med { fill:var(--text-primary); }
.bar { cursor:default; }
.bar:hover, .bar:focus { opacity:0.8; outline:none; }
#tip { position:fixed; pointer-events:none; display:none; background:var(--surface-1); color:var(--text-primary);
  border:1px solid var(--border); border-radius:6px; padding:6px 9px; box-shadow:0 2px 8px rgba(0,0,0,0.12); font-size:12px; }
#tip strong { font-variant-numeric:tabular-nums; }
#tip .key { display:inline-block; width:12px; height:2px; vertical-align:middle; margin-right:6px; }
table { border-collapse:collapse; margin-top:18px; font-variant-numeric:tabular-nums; }
th, td { padding:5px 12px; text-align:right; border-bottom:1px solid var(--grid); }
th { color:var(--text-secondary); font-weight:500; }
th:first-child, td:first-child { text-align:left; }
td .key { display:inline-block; width:12px; height:2px; vertical-align:middle; margin-right:8px; }
details { margin-top:14px; color:var(--text-secondary); }
</style></head>
<body><div class="viz-root">
<h1>Nifty 50 % change over the trade, by outcome</h1>
<p class="sub">__SUBTITLE__</p>
<svg id="chart" role="img" aria-label="Three histograms of the Nifty 50 percent change over each trade, for winners, losers and breakevens"></svg>
<table id="stats"></table>
<details><summary>Share of each class per 1% bucket (table view)</summary><table id="bins"></table></details>
<div id="tip"></div>
</div>
<script>
const D = __DATA__;
const NS = "http://www.w3.org/2000/svg";
const W = 820, ML = 52, MR = 16, PH = 120, HEAD = 40, GAP = 22, AX = 34;
const pw = W - ML - MR, nb = D.edges.length - 1, bw = pw / nb;
const H = D.classes.length * (HEAD + PH + GAP) + AX;
const svg = document.getElementById("chart");
svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
const ymax = Math.ceil(Math.max(...D.classes.map(c => Math.max(...c.share))) / 10) * 10;
const x = v => ML + (v - D.edges[0]) / (D.edges[nb] - D.edges[0]) * pw;
function el(tag, attrs, parent) { const e = document.createElementNS(NS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]); (parent || svg).appendChild(e); return e; }
function txt(s, attrs, parent) { const t = el("text", attrs, parent); t.textContent = s; return t; }
const fmt = v => (v > 0 ? "+" : v < 0 ? "\\u2212" : "") + Math.abs(v).toFixed(2) + "%";
const tip = document.getElementById("tip");
function showTip(ev, c, i) { tip.replaceChildren();
  const k = document.createElement("span"); k.className = "key"; k.style.background = `var(--s-${c.key})`;
  const s = document.createElement("strong"); s.textContent = c.share[i].toFixed(1) + "% of " + c.title.toLowerCase();
  const d = document.createElement("div"); d.textContent = `${c.count[i]} trades \\u00b7 Nifty ${D.labels[i]}`;
  tip.append(k, s, d); tip.style.display = "block";
  const r = (ev.target.getBoundingClientRect ? ev.target.getBoundingClientRect() : {left: ev.clientX, top: ev.clientY});
  const px = ev.clientX ?? r.left, py = ev.clientY ?? r.top;
  tip.style.left = Math.min(px + 12, window.innerWidth - tip.offsetWidth - 8) + "px"; tip.style.top = (py - tip.offsetHeight - 10) + "px"; }
D.classes.forEach((c, ci) => {
  const top = ci * (HEAD + PH + GAP), y0 = top + HEAD, base = y0 + PH;
  const y = v => base - v / ymax * PH;
  const h = txt("", {x: 0, y: top + 16, class: "head"});
  const t1 = document.createElementNS(NS, "tspan"); t1.textContent = c.title; h.appendChild(t1);
  const t2 = document.createElementNS(NS, "tspan"); t2.setAttribute("class", "dim");
  t2.textContent = `  ${c.n} trades \\u00b7 Nifty up in ${c.pct_up.toFixed(0)}% \\u00b7 mean ${fmt(c.mean)}`; h.appendChild(t2);
  for (let g = 0; g <= ymax; g += 10) { el("line", {x1: ML, x2: W - MR, y1: y(g), y2: y(g), stroke: g ? "var(--grid)" : "var(--axis)", "stroke-width": 1});
    txt(g + "%", {x: ML - 8, y: y(g) + 4, "text-anchor": "end"}); }
  el("line", {x1: x(0), x2: x(0), y1: y0 - 4, y2: base, stroke: "var(--axis)", "stroke-width": 1, "stroke-dasharray": "3 3"});
  c.share.forEach((v, i) => { if (v <= 0) return;
    const bx = x(D.edges[i]) + 1, w = bw - 2, by = y(v), bh = base - by, r = Math.min(4, bh, w / 2);
    const p = el("path", {class: "bar", tabindex: 0, fill: `var(--s-${c.key})`,
      d: `M${bx},${base} V${by + r} Q${bx},${by} ${bx + r},${by} H${bx + w - r} Q${bx + w},${by} ${bx + w},${by + r} V${base} Z`});
    p.addEventListener("pointermove", ev => showTip(ev, c, i)); p.addEventListener("pointerleave", () => tip.style.display = "none");
    p.addEventListener("focus", ev => { const b = p.getBoundingClientRect(); showTip({clientX: b.left + b.width / 2, clientY: b.top, target: p}, c, i); });
    p.addEventListener("blur", () => tip.style.display = "none"); });
  const mx = x(Math.max(D.edges[0], Math.min(D.edges[nb], c.median)));
  el("line", {x1: mx, x2: mx, y1: y0, y2: base, stroke: "var(--text-primary)", "stroke-width": 1.5});
  txt("median " + fmt(c.median), {x: mx, y: y0 - 5, "text-anchor": "middle", class: "med"});
});
const axY = D.classes.length * (HEAD + PH + GAP) - GAP + 18;
D.edges.forEach((e, i) => { if (e % 2 || e === D.edges[nb] - 1) return;
  const lab = i === 0 ? "\\u2264" + fmt(e + 1).replace(".00", "") : i === nb ? "" : fmt(e).replace(".00", "");
  if (lab) txt(e === 0 ? "0%" : lab, {x: i === 0 ? x(e) + bw / 2 : x(e), y: axY, "text-anchor": "middle"}); });
txt("> +" + (D.edges[nb] - 1) + "%", {x: x(D.edges[nb]) - bw / 2, y: axY, "text-anchor": "middle"});
txt("Nifty 50 % change from entry fill to exit fill", {x: ML + pw / 2, y: axY + 16, "text-anchor": "middle"});
function row(tbl, cells, head, key) { const tr = document.createElement("tr");
  cells.forEach((v, j) => { const td = document.createElement(head ? "th" : "td");
    if (j === 0 && key) { const k = document.createElement("span"); k.className = "key"; k.style.background = `var(--s-${key})`; td.appendChild(k); }
    td.appendChild(document.createTextNode(v)); tr.appendChild(td); }); tbl.appendChild(tr); }
const st = document.getElementById("stats");
row(st, ["class", "trades", "mean", "median", "p10", "p90", "Nifty up", "median bars held", "avg net R"], true);
D.classes.forEach(c => row(st, [c.title, c.n, fmt(c.mean), fmt(c.median), fmt(c.p10), fmt(c.p90),
  c.pct_up.toFixed(1) + "%", c.bars, (c.r > 0 ? "+" : "") + c.r.toFixed(2) + "R"], false, c.key));
const bt = document.getElementById("bins");
row(bt, ["Nifty change", ...D.classes.map(c => c.title)], true);
D.labels.forEach((l, i) => row(bt, [l, ...D.classes.map(c => c.share[i].toFixed(1) + "%")]));
</script></body></html>
"""


def render_chart(sample: pd.DataFrame, path: Path, subtitle: str) -> None:
    edges = list(range(CHART_LO, CHART_HI + 1))
    clipped = sample["nifty_pct"].clip(CHART_LO + 1e-9, CHART_HI - 1e-9)
    idx = np.searchsorted(edges, clipped, side="left") - 1        # bins are (lo, hi]
    labels = [f"{lo:+d}% to {hi:+d}%" for lo, hi in zip(edges[:-1], edges[1:])]
    labels[0], labels[-1] = f"<= {edges[1]:+d}%", f"> {edges[-2]:+d}%"
    classes = []
    for c in CLASSES:
        m = (sample["outcome"] == c).to_numpy()
        counts = np.bincount(idx[m], minlength=len(edges) - 1)
        x = sample.loc[m, "nifty_pct"]
        classes.append({"key": c, "title": CLASS_TITLES[c], "n": int(m.sum()),
                        "count": counts.tolist(), "share": (counts / m.sum() * 100).round(2).tolist(),
                        "mean": x.mean(), "median": x.median(), "p10": x.quantile(0.1),
                        "p90": x.quantile(0.9), "pct_up": (x > 0).mean() * 100,
                        "bars": int(sample.loc[m, "bars_held"].median()),
                        "r": sample.loc[m, "r_net"].mean()})
    data = {"edges": edges, "labels": labels, "classes": classes}
    page = (_CHART_HTML.replace("__SUBTITLE__", html.escape(subtitle))
            .replace("__DATA__", json.dumps(data)))
    path.write_text(page)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("run_dir", help="a batch run folder holding pooled_lots.parquet")
    p.add_argument("--frac", type=float, default=0.25, help="share of lots to sample")
    p.add_argument("--seed", type=int, default=SEED)
    p.add_argument("--band", type=float, default=0.25, help="breakeven band on time stops, in R")
    p.add_argument("--out", help="output folder (default results/nifty_by_outcome_<run>_<stamp>)")
    a = p.parse_args()

    run = Path(a.run_dir)
    lots = pd.read_parquet(run / "pooled_lots.parquet")
    lots = lots.sort_values(["entry_ts", "symbol", "lot_id"]).reset_index(drop=True)
    sample = lots.sample(frac=a.frac, random_state=a.seed).sort_values("entry_ts")
    sample["outcome"] = classify(sample, a.band)

    start = sample["entry_ts"].min().normalize().to_pydatetime()
    end = (sample["exit_ts"].max().normalize() + pd.Timedelta(days=1)).to_pydatetime()
    nifty = ApiSource(type="index").get("NIFTY50", "60minute", start, end)
    sample = sample.join(nifty_move(sample, nifty))

    out = Path(a.out) if a.out else (Path("results") /
          f"nifty_by_outcome_{run.name}_{dt.datetime.now():%Y%m%d_%H%M%S}")
    out.mkdir(parents=True, exist_ok=True)
    cols = ["lot_id", "symbol", "entry_ts", "exit_ts", "exit_reason", "bars_held", "r_net",
            "outcome", "nifty_entry", "nifty_exit", "nifty_pct"]
    sample[cols].to_csv(out / "sample.csv", index=False)

    groups = {c: sample.loc[sample["outcome"] == c, "nifty_pct"] for c in CLASSES}
    groups["all sampled"] = sample["nifty_pct"]
    stats = pd.DataFrame({k: describe(v) for k, v in groups.items()}).T
    stats["avg_r_net"] = [sample.loc[sample["outcome"] == c, "r_net"].mean() for c in CLASSES] + \
                         [sample["r_net"].mean()]
    stats["median_bars"] = [sample.loc[sample["outcome"] == c, "bars_held"].median()
                            for c in CLASSES] + [sample["bars_held"].median()]

    labels = ["<= -5%"] + [f"{lo:+d}% to {hi:+d}%" for lo, hi in zip(EDGES[1:-2], EDGES[2:-1])] + ["> +5%"]
    bucket = pd.cut(sample["nifty_pct"], EDGES, labels=labels, right=True)
    hist = (pd.crosstab(bucket, sample["outcome"], normalize="columns") * 100)[list(CLASSES)]
    hist.index.name = "nifty_pct"
    hist.round(2).to_csv(out / "hist.csv")

    lines = [f"run      {run}", f"sample   {len(sample)} of {len(lots)} lots "
             f"({a.frac:.0%}, seed {a.seed})",
             f"classes  breakeven = time stop with net R in [-{a.band}, +{a.band}]; "
             "else winner if net R > 0, loser if not",
             "nifty    % change, entry-bar close -> exit-bar close (gap exits: exit-bar open), "
             "60-minute bars", "",
             "Nifty 50 % change over the trade, by outcome",
             stats.to_string(float_format=lambda v: f"{v:,.2f}"), "",
             "Difference in mean Nifty % change (Welch)"]
    for x, y in (("winner", "loser"), ("winner", "breakeven"), ("loser", "breakeven")):
        diff, t = welch(groups[x], groups[y])
        lines.append(f"  {x} - {y}: {diff:+.2f} pts, t = {t:+.2f}")
    lines += ["", "Share of each class per Nifty bucket (%)", hist.to_string(float_format=lambda v: f"{v:.1f}"),
              "", "Exit reasons by class", pd.crosstab(sample["exit_reason"], sample["outcome"])[list(CLASSES)].to_string()]
    text = "\n".join(lines)
    (out / "summary.txt").write_text(text + "\n")
    render_chart(sample, out / "chart.html",
                 f"{len(sample)} of {len(lots)} tp_zone_long benchmark trades ({a.frac:.0%} random sample, "
                 f"seed {a.seed}), 2015-2022. Breakeven = time-stop exit within ±{a.band}R net; "
                 "every other trade is a winner or loser by the sign of its net R. Index move "
                 "measured on 60-minute bars from the entry fill to the exit fill. Bars show the "
                 "share of each class; the dashed line is 0%.")
    print(text)
    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
