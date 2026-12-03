"""
Compare two batch runs of the same strategy, a baseline and a variant (say, one
with a zone filter), before and after a split date, so a change chosen by
looking at one period can be checked on the other.

    ./venv/bin/python scripts/compare_batches.py results/<base_batch> results/<variant_batch> \\
        --split 2023-01-01 --group 'without E2=!TATASTEEL,BAJAJ-AUTO,APLAPOLLO,JSWENERGY'

Both folders are run_batch.py outputs (they hold pooled_lots.parquet). Lots are
matched on (symbol, tp): a baseline lot the variant doesn't have is *removed*,
a variant lot the baseline doesn't have is *added* (usually a signal the
baseline skipped because the gross cap was full). Lots count towards the period
they were entered in.

Every trade risks 1% of equity, so total R is what moves the account. A filter
that lifts the average R but removes trades with positive R still costs money;
the removed trades' own R is the number to read.

`--group NAME=SYM,SYM` adds a group of stocks; `NAME=!SYM,SYM` is every stock
except those. The table is written to <variant>/compare_vs_<base>.txt.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

KEY = ["symbol", "tp"]


def _stats(lots: pd.DataFrame) -> dict:
    r = lots["r_net"]
    wins, losses = r[r > 0].sum(), -r[r < 0].sum()
    per_stock = lots.groupby("symbol")["r_net"].mean()
    return {"n": len(lots), "avg_r": r.mean() if len(r) else float("nan"),
            "total_r": r.sum(), "pf": wins / losses if losses else float("nan"),
            "pos": f"{int((per_stock > 0).sum())}/{len(per_stock)}"}


def _row(base: pd.DataFrame, var: pd.DataFrame) -> dict:
    b, v = _stats(base), _stats(var)
    keys_b, keys_v = base.set_index(KEY).index, var.set_index(KEY).index
    removed = base[~keys_b.isin(keys_v)]
    added = var[~keys_v.isin(keys_b)]
    tb = base.groupby("symbol")["r_net"].sum()
    tv = var.groupby("symbol")["r_net"].sum().reindex(tb.index.union(var["symbol"].unique()),
                                                     fill_value=0.0)
    tb = tb.reindex(tv.index, fill_value=0.0)
    changed = (tv - tb).abs() > 1e-9
    return {
        "base n": b["n"], "base avgR": b["avg_r"], "base totR": b["total_r"], "base PF": b["pf"],
        "base pos": b["pos"],
        "var n": v["n"], "var avgR": v["avg_r"], "var totR": v["total_r"], "var PF": v["pf"],
        "var pos": v["pos"],
        "removed n": len(removed),
        "removed avgR": removed["r_net"].mean() if len(removed) else float("nan"),
        "removed totR": removed["r_net"].sum(),
        "added n": len(added), "added totR": added["r_net"].sum(),
        "delta totR": v["total_r"] - b["total_r"],
        "stocks better": f"{int((tv[changed] > tb[changed]).sum())}/{int(changed.sum())}",
    }


def _groups(specs: list[str], symbols: set[str]) -> dict[str, set[str]]:
    out = {"all": set(symbols)}
    for spec in specs:
        name, _, syms = spec.partition("=")
        if not syms:
            raise SystemExit(f"--group {spec!r}: expected NAME=SYM,SYM or NAME=!SYM,SYM")
        neg = syms.startswith("!")
        listed = {s.strip() for s in syms.lstrip("!").split(",") if s.strip()}
        unknown = listed - symbols
        if unknown:
            raise SystemExit(f"--group {name}: not in the batches: {sorted(unknown)}")
        out[name] = symbols - listed if neg else listed
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("base", type=Path)
    p.add_argument("variant", type=Path)
    p.add_argument("--split", required=True, help="first entry date of the later period")
    p.add_argument("--group", action="append", default=[], metavar="NAME=SYMS")
    a = p.parse_args(argv)

    base = pd.read_parquet(a.base / "pooled_lots.parquet")
    var = pd.read_parquet(a.variant / "pooled_lots.parquet")
    if set(base["symbol"]) != set(var["symbol"]):
        raise SystemExit(f"the batches cover different stocks: "
                         f"{sorted(set(base['symbol']) ^ set(var['symbol']))}")
    split = pd.Timestamp(a.split)
    periods = {
        f"< {split:%Y-%m-%d}": lambda f: f[f["entry_ts"] < split],
        f">= {split:%Y-%m-%d}": lambda f: f[f["entry_ts"] >= split],
        "whole run": lambda f: f,
    }
    rows = []
    for gname, syms in _groups(a.group, set(base["symbol"])).items():
        for pname, cut in periods.items():
            rows.append({"group": gname, "period": pname,
                         **_row(cut(base[base["symbol"].isin(syms)]),
                                cut(var[var["symbol"].isin(syms)]))})
    tab = pd.DataFrame(rows).set_index(["group", "period"])
    for c in tab.columns:
        if "avgR" in c:
            tab[c] = tab[c].map(lambda x: f"{x:+.3f}")
        elif "totR" in c:
            tab[c] = tab[c].map(lambda x: f"{x:+.1f}")
        elif c.endswith("PF"):
            tab[c] = tab[c].map(lambda x: f"{x:.2f}")

    sides = ["n", "avgR", "totR", "PF", "pos"]
    report = "\n".join([
        f"baseline: {a.base}",
        f"variant : {a.variant}",
        f"split   : lots entered before {split:%Y-%m-%d} vs on/after; R is net of costs; "
        f"pos = stocks with avg R > 0",
        "\n--- baseline ---", tab[[f"base {s}" for s in sides]].to_string(),
        "\n--- variant ---", tab[[f"var {s}" for s in sides]].to_string(),
        "\n--- what changed (removed: in baseline only; added: in variant only; "
        "stocks better: variant total R higher, of stocks that changed) ---",
        tab[["removed n", "removed avgR", "removed totR", "added n", "added totR",
             "delta totR", "stocks better"]].to_string(),
    ])
    print(report)
    out = a.variant / f"compare_vs_{a.base.name}.txt"
    out.write_text(report + "\n")
    print(f"\nwritten: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
