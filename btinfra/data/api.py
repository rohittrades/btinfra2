"""
`ApiSource` — btinfra's OHLCV source, backed by the **liveohlc HTTP API**
(default `http://127.0.0.1:8765`). This is the single source of price data:
there is **no fallback to raw parquet**. If the API is unreachable, a run fails
loudly rather than silently reading files behind your back.

Why the API and not the parquet store directly? It is the one data path shared
across the SuperTrader repos (zonedetv1, db_builder, …), and it serves things a
raw reader can't: whole **indices** (`type="index"`), **equal-weight synthetic
indices** (`mode="equalwt"`, with `exclude`), and **weekly** bars. Same
canonical frame out, so the engine/strategies/metrics never change.

Instrument addressing (set on the source, usually once per run):
  - `type="stock"`  → a Kite tradingsymbol (RELIANCE, TCS, …).
  - `type="index"`  → a registry index name (NIFTY50, NIFTYBANK, …), with
                      `mode="default"` (official) or `mode="equalwt"` (+`exclude`).

Endpoint: GET /ohlcv?type&symbol&interval&from_date&to_date[&mode&exclude]
Response: {..., "partial_bar": <bool>,
           "candles": [{datetime, open, high, low, close, volume[, partial]}, ...]}

**`to_date` is a point-in-time cutoff (liveohlc, 2026-08-26).** Bars are stamped
at the START of their interval, so the server used to admit a bar on the strength
of when it began and then return everything that happened until it ended — a day
bar sits at 00:00, so a 13:15 cutoff returned the closing print. That leak is
fixed: a bar is now returned only once it has CLOSED (`bar_end <= to_date`).

Two consequences btinfra has to live with:

  1. `to_date=<date>T00:00:00` with `interval=day` no longer returns that day —
     at midnight none of that session has traded. An end bound must therefore be
     the moment the last wanted bar has closed, which for a calendar date means
     the NEXT day's midnight. A caller that passes `end` + 1 day is correct on
     both day and hourly; a bare `RunConfig.end` date is NOT, and silently drops
     its final session.

     ⚠️ UNRESOLVED, and deliberately not papered over here. `DataSource.get` in
     `base.py` documents `end` as INCLUSIVE on the bar's own timestamp, and
     `LocalParquetSource` still implements exactly that — so the two sources now
     disagree on the last bar of every day-interval window. That is what
     `scripts/smoke/smoke_api.py` step 3 asserts against, and it has been failing
     since the server changed (verified: it fails identically with this file
     reverted). Both readings are defensible — making `ApiSource` inclusive
     again would silently ADD a day to any caller that already passes `end` + 1
     day, while leaving it exclusive keeps `RunConfig.end` lossy. Picking one is
     a decision about the repo's own convention, not a port of the API change,
     so it is left to a deliberate call rather than made here.

  2. A cutoff landing INSIDE a bar yields a *partial* bar, rebuilt from the
     finest data on disk and covering only the elapsed part. It carries
     `"partial": true` (the key is absent, not false, on closed bars) and the
     response carries `"partial_bar"`. `ApiSource` DROPS partial bars by default
     — see `include_partial`.
"""

from __future__ import annotations

import os
from datetime import datetime

import pandas as pd

from ..config import INTERVAL_DAY
from .base import DataNotFound, canonical_frame, empty_bars
from .http import get_json

DEFAULT_BASE_URL = os.environ.get("LIVEOHLC_BASE_URL", "http://127.0.0.1:8765")
SERVICE = "liveohlc API"

# Process-wide response cache. Historical bars are immutable within a session,
# so caching keyed by the full request lets a parameter sweep (many runs over
# the same universe/dates) reuse one fetch instead of re-hitting the server.
_CACHE: dict[tuple, pd.DataFrame] = {}


def clear_cache() -> None:
    _CACHE.clear()


class ApiSource:
    """Fetch OHLCV from the liveohlc API. Implements `DataSource`."""

    def __init__(
        self,
        base_url: str | None = None,
        type: str = "stock",
        mode: str = "default",
        exclude: list[str] | None = None,
        *,
        timeout: float = 30.0,
        max_retries: int = 3,
        use_cache: bool = True,
        include_partial: bool = False,
    ) -> None:
        if type not in ("stock", "index"):
            raise ValueError(f"type must be 'stock' or 'index', got {type!r}")
        if mode not in ("default", "equalwt"):
            raise ValueError(f"mode must be 'default' or 'equalwt', got {mode!r}")
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.type = type
        self.mode = mode
        self.exclude = list(exclude or [])
        self.timeout = timeout
        self.max_retries = max_retries
        self.use_cache = use_cache
        # A partial bar is a bar still forming at `to_date`. The canonical frame
        # has no column to say so (`canonical_frame` projects to OHLCV_COLS), so
        # keeping one would hand the engine an unfinished bar that is
        # indistinguishable from a closed one — it would fill at a "close" that
        # has not happened. Every consumer here assumes closed bars, so the
        # default drops it; opt in for a live/paper path that wants the forming
        # bar, and then own the distinction yourself.
        self.include_partial = include_partial

    # -- DataSource API -----------------------------------------------------
    def has(self, symbol: str, interval: str) -> bool:
        """Existence check: the API 404s iff the symbol has no data at all, so a
        tiny probe window suffices (an existing-but-empty range returns 200)."""
        try:
            self.get(symbol, interval, datetime(2020, 1, 1), datetime(2020, 1, 2))
            return True
        except DataNotFound:
            return False

    def get(
        self,
        symbol: str,
        interval: str,
        start: datetime,
        end: datetime,
    ) -> pd.DataFrame:
        if start > end:
            raise ValueError(f"start {start.isoformat()} is after end {end.isoformat()}")

        params: list[tuple[str, str]] = [
            ("type", self.type),
            ("symbol", symbol),
            ("interval", interval),
            ("from_date", start.isoformat()),
            ("to_date", end.isoformat()),
        ]
        if self.type == "index":
            params.append(("mode", self.mode))
            if self.mode == "equalwt":
                params.extend(("exclude", s) for s in self.exclude)

        key = (self.base_url, tuple(params), self.include_partial)
        if self.use_cache and key in _CACHE:
            return _CACHE[key]

        payload = get_json(
            "/ohlcv", params,
            base_url=self.base_url, service=SERVICE,
            timeout=self.timeout, max_retries=self.max_retries,
        )
        df = self._to_frame(payload, interval, self.include_partial)
        if self.use_cache:
            _CACHE[key] = df
        return df

    # -- internals ----------------------------------------------------------
    @staticmethod
    def _to_frame(
        payload: dict, interval: str, include_partial: bool = False
    ) -> pd.DataFrame:
        candles = payload.get("candles", [])
        if not include_partial:
            # `partial` is absent on closed bars, so this only ever drops the
            # trailing forming bar. Filtered BEFORE canonical_frame, which
            # projects to OHLCV_COLS and would otherwise erase the flag.
            candles = [c for c in candles if not c.get("partial")]
        if not candles:
            return empty_bars()
        return canonical_frame(pd.DataFrame(candles), interval)


# -- catalog helpers (used by data/universe.py and data/calendar.py) --------

def _catalog(path: str, params=None, base_url: str | None = None) -> dict:
    return get_json(path, params, base_url=base_url or DEFAULT_BASE_URL, service=SERVICE)


def fetch_indices(base_url: str | None = None) -> list[str]:
    """Registry index names, e.g. NIFTY50, NIFTYBANK, NIFTYIT."""
    return list(_catalog("/indices", base_url=base_url).get("indices", []))


def fetch_constituents(index: str, base_url: str | None = None) -> tuple[str, ...]:
    """Constituent tradingsymbols of a registry index (exact name, e.g. NIFTY50)."""
    payload = _catalog("/constituents", {"index": index}, base_url=base_url)
    return tuple(payload.get("constituents", []))


def fetch_tradable_days(
    from_date: str | None = None,
    to_date: str | None = None,
    base_url: str | None = None,
) -> list[str]:
    """ISO date strings the market traded (full calendar if no bounds given)."""
    params: dict[str, str] = {}
    if from_date is not None:
        params["from_date"] = from_date
    if to_date is not None:
        params["to_date"] = to_date
    return list(_catalog("/tradable-days", params or None, base_url=base_url).get("days", []))


# -- indicators (log enrichment; deliberately OUTSIDE the canonical bar frame) --
#
# liveohlc attaches EMA/ADX/ATR/Bollinger as flat columns on each candle (see that
# repo's README). They are fetched here by a STANDALONE function rather than by
# `ApiSource.get`, on purpose: `canonical_frame` defines the five-column contract
# every downstream consumer (Panel, engine, metrics) relies on, and widening it
# would change the shape of every strategy's input for the sake of a few log
# columns. Nothing about the engine path changes because this exists — a caller
# that wants indicators asks for them explicitly, and only the trade log reads them.
#
# Look-ahead safety is the caller's to keep: the server computes each bar's value
# from bars <= that bar (it loads warm-up history BEFORE `from_date` and trims
# back), so a value stamped at `t` is honest as of `t`. Snapshot it at the bar the
# decision was made on — see `indicator_snapshot`.

# The full default set: ema 9/21/50, adx+DI 14/21, atr 14/21/50, bollinger 20/2.
DEFAULT_INDICATOR_SPEC: dict[str, str] = {"indicators": "true"}


def fetch_indicators(
    symbol: str,
    interval: str,
    start: datetime,
    end: datetime,
    *,
    spec: dict[str, str] | None = None,
    type: str = "stock",
    mode: str = "default",
    exclude: list[str] | None = None,
    base_url: str | None = None,
    timeout: float = 30.0,
    max_retries: int = 3,
    use_cache: bool = True,
) -> pd.DataFrame:
    """Indicator columns for one symbol over a window, indexed by `datetime`.

    `spec` is passed straight through as query params, so it speaks the API's own
    language: `{"indicators": "true"}` (the default) for the full set,
    `{"ema": "9,21", "adx": "14"}` for a subset, `{"indicators": "true", "atr": ""}`
    for everything-but-ATR. OHLCV columns are dropped — only the columns the
    response names in its `indicators` array come back, so the frame is exactly
    the log enrichment and nothing else.

    Returns an EMPTY frame (no columns) when the window has no bars or the server
    attaches no indicators, so callers can treat "no indicators" uniformly.
    """
    base = (base_url or DEFAULT_BASE_URL).rstrip("/")
    params: list[tuple[str, str]] = [
        ("type", type),
        ("symbol", symbol),
        ("interval", interval),
        ("from_date", start.isoformat()),
        ("to_date", end.isoformat()),
    ]
    if type == "index":
        params.append(("mode", mode))
        if mode == "equalwt":
            params.extend(("exclude", s) for s in (exclude or []))
    params.extend(sorted((spec if spec is not None else DEFAULT_INDICATOR_SPEC).items()))

    key = (base, tuple(params), "indicators")
    if use_cache and key in _CACHE:
        return _CACHE[key]

    payload = get_json(
        "/ohlcv", params,
        base_url=base, service=SERVICE, timeout=timeout, max_retries=max_retries,
    )
    cols = list(payload.get("indicators") or [])
    candles = payload.get("candles") or []
    # Same rule as ApiSource._to_frame: a still-forming bar's indicator values are
    # computed from a partial bar, so they must not be snapshotted as if closed.
    candles = [c for c in candles if not c.get("partial")]
    if not cols or not candles:
        df = pd.DataFrame(index=pd.DatetimeIndex([], name="datetime"))
    else:
        df = pd.DataFrame(candles)
        df["datetime"] = pd.to_datetime(df["datetime"])
        if interval == INTERVAL_DAY:
            # Same normalisation `canonical_frame` applies, for the same reason:
            # some symbols carry stray intraday stamps on day bars, and the
            # snapshot below matches on the panel's (normalised) timestamps.
            df["datetime"] = df["datetime"].dt.normalize()
        df = (
            df.sort_values("datetime")
            .drop_duplicates(subset=["datetime"], keep="first")
            .set_index("datetime")
        )
        df.index.name = "datetime"
        # A column the server named but never populated comes back all-null; keep
        # it (an absent column and a warmup-null column mean different things).
        df = df[[c for c in cols if c in df.columns]]

    if use_cache:
        _CACHE[key] = df
    return df


def indicator_snapshot(frame: pd.DataFrame, t) -> dict:
    """Every indicator value as of bar `t`, as a dict ready to splat into a row.

    All-None when the frame is empty, `t` is missing, or `t` predates the data —
    log enrichment must never break a completed run, which is the same rule
    `rs_snapshot` follows in the near-zones backtest.

    `t` must be the bar the decision was made on, NOT a later fill bar: the
    caller owns that choice because only it knows its own fill timing.
    """
    if frame.empty or len(frame.columns) == 0:
        return {}
    blank = {c: None for c in frame.columns}
    if t is None:
        return blank
    try:
        row = frame.loc[pd.Timestamp(t)]
    except KeyError:
        return blank
    if isinstance(row, pd.DataFrame):  # duplicate stamp (shouldn't happen; be safe)
        row = row.iloc[0]
    return {c: (None if pd.isna(row[c]) else round(float(row[c]), 6))
            for c in frame.columns}
