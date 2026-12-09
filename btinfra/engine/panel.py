"""
`Panel` — the aligned wide representation the engine iterates over.

Each field (open/high/low/close/volume) becomes a T×N DataFrame: rows are the
master timeline (the sorted union of every symbol's bar timestamps), columns
are symbols. A cell is NaN where that symbol had no bar at that time (not yet
listed, a gap, etc.). This single structure serves:
  - the event loop (row t = the cross-section at time t),
  - mark-to-market (forward-filled closes give a price for held names on bars
    where they didn't trade),
  - cross-sectional strategies (a whole row is the universe snapshot).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from ..data.base import DataNotFound, DataSource


@dataclass
class Panel:
    symbols: list[str]
    timeline: pd.DatetimeIndex
    opens: pd.DataFrame
    highs: pd.DataFrame
    lows: pd.DataFrame
    closes: pd.DataFrame
    volumes: pd.DataFrame
    #: The bar interval the panel was built at (`build` sets it). None for a
    #: panel assembled by hand, e.g. from synthetic bars in a smoke test.
    interval: str | None = None

    @property
    def n_bars(self) -> int:
        return len(self.timeline)

    def closes_ffilled(self) -> pd.DataFrame:
        """Closes with each symbol's last known price carried forward — the
        mark-to-market price source for held positions."""
        return self.closes.ffill()

    @classmethod
    def build(
        cls,
        source: DataSource,
        symbols: list[str],
        interval: str,
        start: datetime,
        end: datetime,
        *,
        skip_missing: bool = True,
    ) -> "Panel":
        """Load each symbol's bars and align them onto one timeline.

        Symbols with no data are skipped (with a warning) when `skip_missing`,
        else they raise. Requesting a symbol+interval that exists but is empty
        in-range simply contributes no rows.
        """
        frames: dict[str, pd.DataFrame] = {}
        for sym in symbols:
            try:
                df = source.get(sym, interval, start, end)
            except DataNotFound:
                if skip_missing:
                    print(f"  [panel] skip {sym}: no {interval} data")
                    continue
                raise
            if not df.empty:
                frames[sym] = df

        if not frames:
            raise ValueError(
                f"No data for any of {len(symbols)} symbols "
                f"({interval}, {start.date()}..{end.date()})."
            )

        kept = list(frames)

        def wide(field: str) -> pd.DataFrame:
            m = pd.concat({s: frames[s][field] for s in kept}, axis=1)
            m.columns = kept
            return m.sort_index()

        opens = wide("open")
        timeline = pd.DatetimeIndex(opens.index, name="datetime")
        return cls(
            symbols=kept,
            timeline=timeline,
            opens=opens,
            highs=wide("high"),
            lows=wide("low"),
            closes=wide("close"),
            volumes=wide("volume"),
            interval=interval,
        )
