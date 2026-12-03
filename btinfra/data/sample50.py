"""
`sample50` — the locked 50-stock NSE sample this repo backtests on.

Every backtest here draws its universe from
`databases/nse_universe/sample50/sample50_seed2010.csv`, not from a current
index list. That file was drawn once (seeded, by size bin — see
`nse_universe/METHODOLOGY.md` §7 and `sample50/draw_log.csv`) specifically so
results are not flattered by hindsight. Its bias control only survives if a run
honours three of its columns:

  - `eligible_from` — the date a stock entered the sample. A run must not trade
    it earlier, even though the price store usually has older bars. Breadth is
    meant to grow with time: 30 names in 2010, 48 by 2026.
  - `last_trade_date` / `status` — the sample KEEPS its dead names (RELCAPITAL,
    delisted 2024-02-26; VIDEOIND, ceased trading 2021-06-15). Silently
    dropping them is exactly the survivorship bias the sample exists to avoid,
    so `backtestable()` returns them as *exclusions with a reason* rather than
    leaving them out quietly.
  - `kite_tradingsymbol` — what the price store and the liveohlc API answer to,
    which is not always today's `symbol` (TATAMOTORS→TMPV, CADILAHC→ZYDUSLIFE,
    IBREALEST→EMBDL). Backtest by tradingsymbol, report by `symbol`.

`in_kite_ohlcv_store` is deliberately NOT used here. It was found stale on
2026-12-03 (29 of 50, when all 48 Kite-supported names had day partitions) and
refreshed to 48/50 the same day, but it stays a snapshot of a store that keeps
being written to. Whether prices exist is a question for the data source, which
answers it at the moment it is asked.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from ..config import SAMPLE50_CSV

REQUIRED_COLS: tuple[str, ...] = (
    "symbol", "cohort", "entry_route", "sector", "status",
    "eligible_from", "last_trade_date", "kite_tradingsymbol", "price_source",
)


@dataclass(frozen=True)
class Member:
    """One stock in the sample, with the window a run may trade it in."""

    symbol: str  # current name — use for reporting
    tradingsymbol: str | None  # price-store name; None = no price data at all
    cohort: str  # "A" (2010 incumbents) | "B" (later entrants)
    entry_route: str
    sector: str
    status: str  # listed | delisted | ceased_trading
    eligible_from: pd.Timestamp
    last_trade_date: pd.Timestamp | None  # None while still trading
    price_source: str

    @property
    def alive(self) -> bool:
        return self.last_trade_date is None

    def window(
        self,
        floor: str | pd.Timestamp | None = None,
        ceil: str | pd.Timestamp | None = None,
    ) -> tuple[pd.Timestamp, pd.Timestamp | None]:
        """The dates a run may trade this stock between, optionally clipped to a
        run's own range. `end` is None for a stock that is still trading."""
        start = self.eligible_from
        end = self.last_trade_date
        if floor is not None:
            start = max(start, pd.Timestamp(floor))
        if ceil is not None:
            ceil = pd.Timestamp(ceil)
            end = ceil if end is None else min(end, ceil)
        return start, end


def load(path: str | Path | None = None) -> pd.DataFrame:
    """The sample CSV, with dates parsed. Raises if a required column is gone —
    a renamed column must be noticed, not silently treated as missing data."""
    csv = Path(path) if path is not None else SAMPLE50_CSV
    if not csv.exists():
        raise FileNotFoundError(f"sample50 CSV not found at {csv}")
    df = pd.read_csv(csv)
    missing = [c for c in REQUIRED_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"{csv.name} is missing {missing}")
    for col in ("eligible_from", "last_trade_date", "nse_listing_date"):
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors="coerce")
    return df


def members(path: str | Path | None = None) -> list[Member]:
    """Every stock in the sample, dead ones included, in CSV order."""
    df = load(path)
    out: list[Member] = []
    for row in df.itertuples(index=False):
        ts = getattr(row, "kite_tradingsymbol")
        ltd = getattr(row, "last_trade_date")
        out.append(Member(
            symbol=str(row.symbol),
            tradingsymbol=str(ts) if isinstance(ts, str) and ts else None,
            cohort=str(row.cohort),
            entry_route=str(row.entry_route),
            sector=str(row.sector),
            status=str(row.status),
            eligible_from=pd.Timestamp(row.eligible_from),
            last_trade_date=None if pd.isna(ltd) else pd.Timestamp(ltd),
            price_source=str(row.price_source),
        ))
    return out


def backtestable(
    path: str | Path | None = None,
    as_of: str | pd.Timestamp | None = None,
    since: str | pd.Timestamp | None = None,
) -> tuple[list[Member], list[tuple[Member, str]]]:
    """Split the sample into the stocks a run can trade and the ones it cannot,
    each with a reason. Report the exclusions: they are the bias the sample was
    built to measure, and a silent drop hides it.

    `as_of` drops stocks not yet eligible by that date; `since` drops stocks that
    had already stopped trading by it. Pass a run's own window as (since, as_of)
    and the exclusion list becomes that window's bias, which is what belongs in
    the run's output.
    """
    usable: list[Member] = []
    excluded: list[tuple[Member, str]] = []
    hi = pd.Timestamp(as_of) if as_of is not None else None
    lo = pd.Timestamp(since) if since is not None else None
    for m in members(path):
        if m.tradingsymbol is None:
            excluded.append((m, f"no price data ({m.price_source})"))
        elif hi is not None and m.eligible_from > hi:
            excluded.append((m, f"not eligible until {m.eligible_from.date()}"))
        elif lo is not None and m.last_trade_date is not None and m.last_trade_date < lo:
            excluded.append((m, f"stopped trading {m.last_trade_date.date()}, "
                                f"before this window"))
        else:
            usable.append(m)
    return usable, excluded


def symbols(path: str | Path | None = None, as_of=None) -> list[str]:
    """Tradingsymbols a run can use (the price-store names)."""
    usable, _ = backtestable(path, as_of)
    return [m.tradingsymbol for m in usable]  # type: ignore[misc]
