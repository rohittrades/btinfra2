"""
`KiteSource` — live OHLCV via the Kite Connect historical API. This is the
FUTURE toggle; the offline `LocalParquetSource` is what backtests use today.

It is written functionally (mirroring liveohlc/src/kite.py) so activating it is
just config, but it is intentionally **not exercised** in the current
environment — it requires:
  - `pip install kiteconnect keyring python-dotenv`  (kept OUT of btinfra's core
    requirements so offline installs stay lean; imported lazily below), and
  - a valid access token in the macOS Keychain, refreshed by the user's own
    daily login flow. btinfra never runs a login/auth flow itself.

Credential convention (shared across all SuperTrader repos):
  - KITE_API_KEY  — read from `.env` via python-dotenv.
  - access token  — keyring.get_password("kite_connect", "access_token").

Returns the SAME canonical bar frame as `LocalParquetSource` (DatetimeIndex,
naive IST, columns open/high/low/close/volume) so the two are interchangeable.
"""

from __future__ import annotations

import os
import time
from datetime import datetime

import pandas as pd

from .base import DataNotFound, canonical_frame, empty_bars

# Kite interval strings == our interval strings (SCHEMA.md uses Kite's names).
_KITE_INTERVALS = {
    "minute", "3minute", "5minute", "10minute",
    "15minute", "30minute", "60minute", "day",
}


class KiteSource:
    """Fetches OHLCV from Kite Connect. Implements `DataSource`.

    Instrument tokens are resolved once per process and cached. The client is
    built lazily on first use so importing this module never requires the
    optional Kite dependencies.
    """

    def __init__(self, exchange: str = "NSE") -> None:
        self.exchange = exchange
        self._kite = None  # KiteConnect, built lazily
        self._token_cache: dict[str, int] = {}

    # -- lazy client --------------------------------------------------------
    def _client(self):
        if self._kite is not None:
            return self._kite
        try:
            import keyring
            from dotenv import load_dotenv
            from kiteconnect import KiteConnect
        except ImportError as e:  # pragma: no cover - optional deps
            raise ImportError(
                "KiteSource needs the live-data extras. Install them with:\n"
                "    pip install kiteconnect keyring python-dotenv"
            ) from e

        load_dotenv()
        api_key = os.environ.get("KITE_API_KEY")
        access_token = keyring.get_password("kite_connect", "access_token")
        if not api_key:
            raise EnvironmentError("KITE_API_KEY not set (expected in .env).")
        if not access_token:
            raise EnvironmentError(
                "Kite access token not in keychain "
                "(service='kite_connect', account='access_token'). "
                "Run your daily login flow to refresh it."
            )
        kite = KiteConnect(api_key=api_key)
        kite.set_access_token(access_token)
        self._kite = kite
        return kite

    def _instrument_token(self, symbol: str) -> int:
        if symbol in self._token_cache:
            return self._token_cache[symbol]
        kite = self._client()
        for inst in kite.instruments(self.exchange):
            self._token_cache[inst["tradingsymbol"]] = inst["instrument_token"]
        token = self._token_cache.get(symbol)
        if token is None:
            raise DataNotFound(f"Symbol '{symbol}' not listed on {self.exchange}.")
        return token

    # -- DataSource API -----------------------------------------------------
    def has(self, symbol: str, interval: str) -> bool:
        if interval not in _KITE_INTERVALS:
            return False
        try:
            self._instrument_token(symbol)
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
        if interval not in _KITE_INTERVALS:
            raise ValueError(f"Interval '{interval}' not supported by Kite.")
        if start > end:
            raise ValueError(f"start {start} is after end {end}")

        kite = self._client()
        token = self._instrument_token(symbol)
        # Kite caps history per request by interval; a production version must
        # window long ranges into chunks. Left as a P5 refinement.
        raw = _retry(
            kite.historical_data, token,
            from_date=start, to_date=end, interval=interval,
            continuous=False, oi=False,
        )
        df = pd.DataFrame(raw)
        if df.empty:
            return empty_bars()

        # Kite returns tz-aware stamps in a `date` column; the canonical frame is
        # naive IST in a `datetime` column. Everything after that is shared.
        df = df.rename(columns={"date": "datetime"})
        df["datetime"] = pd.to_datetime(df["datetime"]).dt.tz_localize(None)
        return canonical_frame(df, interval)


def _retry(fn, *args, max_retries: int = 5, **kwargs):
    """Call a Kite API fn, backing off on rate-limit errors."""
    delay = 1.0
    for attempt in range(max_retries):
        try:
            return fn(*args, **kwargs)
        except Exception as e:  # noqa: BLE001 - kiteconnect exception types vary
            if "Too many requests" not in str(e) or attempt == max_retries - 1:
                raise
            time.sleep(delay)
            delay *= 2
