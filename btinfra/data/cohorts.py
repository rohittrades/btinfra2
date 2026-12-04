"""
`cohorts` — the point-in-time Nifty 50 universe this repo backtests on.

Every backtest draws its universe from
`databases/nse_universe/lists/nifty50_cohorts.csv`: the stocks that were
*actually* in the Nifty 50 at the time, re-selected once a year around the March
reconstitution and held to the next one. See `nse_universe/METHODOLOGY.md` §12
(D15–D24).

This replaces `sample50`, which fixed its 50 names once in 2010. That controlled
survivorship bias but not **universe drift**: a name picked for being large in
2010 can be a smallcap by 2020, so the backtest quietly stops being a large-cap
backtest. The cohorts file fixes that by moving the universe instead of the
stocks. `sample50` is kept importable so the 41 existing runs in `results/`
stay reproducible — do not delete it.

The file is one row per **(stock, cohort year)**, 600 rows over 80 stocks, not
one row per stock. Three columns carry the bias control, and a run must honour
all three:

  - `tradable_from` / `tradable_to` — the window inside that cohort year. A run
    must not trade a stock outside its spells. Membership is not always
    contiguous: VEDL was in for 2015, out for 2016–17, back for 2018–20, so a
    single start/end pair would claim it was tradable through a gap. That is
    what `Member.spans` and `Member.tradable_on()` are for.
  - `kite_tradingsymbol` — blank means there is no price data at all. Eleven
    rows are blank (HDFC in 9 cohorts, CAIRN and IDFC in 2015). They are
    returned as *exclusions with a reason*, never dropped silently: HDFC was a
    top-5 Nifty 50 name for the whole 2015–2023 stretch and pretending it was
    never in the index is the bias this file exists to avoid.
  - `status` / `exit_date` — a stock that stopped trading mid-cohort has
    `tradable_to` clipped to its last session (HDFC 2023-07-12, merged into
    HDFCBANK).

Report by `symbol`, trade by `kite_tradingsymbol`: they differ for renamed names
(TATAMOTORS→TMPV, CADILAHC→ZYDUSLIFE).

**The open cohort ends where the data did.** Cohort 2026 is capped at
2026-12-01, the last session the universe was built from, not at the next March
review. So `year_for()` returns None for later dates and `tradable_to` stops
there — a run to "today" simply has no universe past 2026-12-01 rather than
silently extending the last cohort. Rebuilding the file is what moves that
forward, and per D23 it is treated as fixed once built, so extend it
deliberately rather than as a side effect of a run.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from ..config import COHORTS_CSV

REQUIRED_COLS: tuple[str, ...] = (
    "cohort_year", "cohort_start", "cohort_end", "symbol", "kite_tradingsymbol",
    "tradable_from", "tradable_to", "exit_reason", "exit_date", "status",
    "price_source",
)
DATE_COLS: tuple[str, ...] = (
    "cohort_start", "cohort_end", "tradable_from", "tradable_to", "exit_date",
)

Span = tuple[pd.Timestamp, pd.Timestamp]


@dataclass(frozen=True)
class Membership:
    """One (stock, cohort year) row — the stock was a Nifty 50 member that year."""

    symbol: str
    tradingsymbol: str | None
    cohort_year: int
    status: str
    tradable_from: pd.Timestamp
    tradable_to: pd.Timestamp
    exit_reason: str | None
    exit_date: pd.Timestamp | None
    price_source: str

    @property
    def span(self) -> Span:
        return self.tradable_from, self.tradable_to


@dataclass(frozen=True)
class Member:
    """One stock, with every spell it was a member for.

    `eligible_from` and `last_trade_date` keep the names `sample50` used, so
    callers written against that contract still work. They are a lossy view of
    `spans` whenever membership has a gap, so anything deciding whether a given
    bar may be traded should ask `tradable_on()` instead.
    """

    symbol: str
    tradingsymbol: str | None
    status: str
    price_source: str
    spans: tuple[Span, ...]
    cohort_years: tuple[int, ...]
    exit_reason: str | None
    exit_date: pd.Timestamp | None

    @property
    def eligible_from(self) -> pd.Timestamp:
        return self.spans[0][0]

    @property
    def last_trade_date(self) -> pd.Timestamp | None:
        return self.exit_date

    @property
    def alive(self) -> bool:
        return self.exit_date is None

    @property
    def contiguous(self) -> bool:
        """False if the stock left the index and came back."""
        ys = self.cohort_years
        return list(ys) == list(range(ys[0], ys[-1] + 1))

    def tradable_on(self, when: str | pd.Timestamp) -> bool:
        t = pd.Timestamp(when)
        return any(a <= t <= b for a, b in self.spans)

    def window(
        self,
        floor: str | pd.Timestamp | None = None,
        ceil: str | pd.Timestamp | None = None,
    ) -> tuple[pd.Timestamp, pd.Timestamp]:
        """Outer bounds of this stock's membership, optionally clipped to a run's
        range. For a stock with a gap this spans the gap too — gate bars with
        `tradable_on()`."""
        start, end = self.spans[0][0], self.spans[-1][1]
        if floor is not None:
            start = max(start, pd.Timestamp(floor))
        if ceil is not None:
            end = min(end, pd.Timestamp(ceil))
        return start, end


def load(path: str | Path | None = None) -> pd.DataFrame:
    """The cohorts CSV, with dates parsed. Raises if a required column is gone —
    a renamed column must be noticed, not silently treated as missing data."""
    csv = Path(path) if path is not None else COHORTS_CSV
    if not csv.exists():
        raise FileNotFoundError(f"cohorts CSV not found at {csv}")
    df = pd.read_csv(csv)
    missing = [c for c in REQUIRED_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"{csv.name} is missing {missing}")
    for col in DATE_COLS:
        df[col] = pd.to_datetime(df[col], errors="coerce")
    return df.sort_values(["cohort_year", "symbol"]).reset_index(drop=True)


def _str_or_none(v: object) -> str | None:
    return str(v) if isinstance(v, str) and v.strip() else None


def memberships(
    path: str | Path | None = None,
    year: int | None = None,
) -> list[Membership]:
    """Every (stock, cohort year) row, or just one cohort year's 50."""
    df = load(path)
    if year is not None:
        df = df[df["cohort_year"] == year]
        if df.empty:
            raise ValueError(f"no cohort for year {year}; have {cohort_years(path)}")
    out: list[Membership] = []
    for r in df.itertuples(index=False):
        exit_date = getattr(r, "exit_date")
        out.append(Membership(
            symbol=str(r.symbol),
            tradingsymbol=_str_or_none(getattr(r, "kite_tradingsymbol")),
            cohort_year=int(r.cohort_year),
            status=str(r.status),
            tradable_from=pd.Timestamp(r.tradable_from),
            tradable_to=pd.Timestamp(r.tradable_to),
            exit_reason=_str_or_none(getattr(r, "exit_reason")),
            exit_date=None if pd.isna(exit_date) else pd.Timestamp(exit_date),
            price_source=str(r.price_source),
        ))
    return out


def cohort_years(path: str | Path | None = None) -> list[int]:
    return sorted(load(path)["cohort_year"].unique().tolist())


def year_for(when: str | pd.Timestamp, path: str | Path | None = None) -> int | None:
    """The cohort year whose window contains `when`, or None if outside the study."""
    t = pd.Timestamp(when)
    df = load(path)
    hit = df[(df["cohort_start"] <= t) & (t <= df["cohort_end"])]
    return int(hit["cohort_year"].iloc[0]) if not hit.empty else None


def members(
    path: str | Path | None = None,
    as_of: str | pd.Timestamp | None = None,
    since: str | pd.Timestamp | None = None,
) -> list[Member]:
    """Each stock that was a member at any point in [since, as_of], once, with
    all of its spells. No window = the whole study."""
    lo = pd.Timestamp(since) if since is not None else None
    hi = pd.Timestamp(as_of) if as_of is not None else None
    grouped: dict[str, list[Membership]] = {}
    for ms in memberships(path):
        if hi is not None and ms.tradable_from > hi:
            continue
        if lo is not None and ms.tradable_to < lo:
            continue
        grouped.setdefault(ms.symbol, []).append(ms)
    out: list[Member] = []
    for symbol, rows in grouped.items():
        rows.sort(key=lambda m: m.cohort_year)
        last = rows[-1]
        out.append(Member(
            symbol=symbol,
            tradingsymbol=last.tradingsymbol,
            status=last.status,
            price_source=last.price_source,
            spans=tuple(m.span for m in rows),
            cohort_years=tuple(m.cohort_year for m in rows),
            exit_reason=next((m.exit_reason for m in reversed(rows) if m.exit_reason), None),
            exit_date=next((m.exit_date for m in reversed(rows) if m.exit_date is not None), None),
        ))
    out.sort(key=lambda m: m.symbol)
    return out


def backtestable(
    path: str | Path | None = None,
    as_of: str | pd.Timestamp | None = None,
    since: str | pd.Timestamp | None = None,
) -> tuple[list[Member], list[tuple[Member, str]]]:
    """Split the window's members into the stocks a run can trade and the ones it
    cannot, each with a reason.

    Report the exclusions. A stock here was genuinely in the Nifty 50 during the
    window and is still missing from the result, so every number the run produces
    is that much kinder than reality. Same contract as `sample50.backtestable`.
    """
    usable: list[Member] = []
    excluded: list[tuple[Member, str]] = []
    for m in members(path, as_of=as_of, since=since):
        if m.tradingsymbol is None:
            years = (f"cohort {m.cohort_years[0]}" if len(m.cohort_years) == 1
                     else f"cohorts {m.cohort_years[0]}-{m.cohort_years[-1]}")
            excluded.append((m, f"no price data ({m.price_source}), {years}"))
        else:
            usable.append(m)
    return usable, excluded


def symbols(
    path: str | Path | None = None,
    as_of: str | pd.Timestamp | None = None,
    since: str | pd.Timestamp | None = None,
) -> list[str]:
    """Tradingsymbols a run can use (the price-store names)."""
    usable, _ = backtestable(path, as_of=as_of, since=since)
    return [m.tradingsymbol for m in usable]  # type: ignore[misc]


def breadth(path: str | Path | None = None) -> pd.DataFrame:
    """Per cohort year: how many names are in it, and how many can be traded.

    The gap is the bias a run carries. It is 3 names in 2015 (HDFC, CAIRN,
    IDFC), 1 from 2016 to 2023 (HDFC), 0 from 2024.
    """
    df = load(path)
    has_px = df["kite_tradingsymbol"].notna() & (
        df["kite_tradingsymbol"].astype(str).str.strip() != "")
    g = df.assign(tradable=has_px).groupby("cohort_year")
    out = g.agg(
        cohort_start=("cohort_start", "first"),
        cohort_end=("cohort_end", "first"),
        members=("symbol", "size"),
        tradable=("tradable", "sum"),
    )
    out["excluded"] = out["members"] - out["tradable"]
    return out.reset_index()
