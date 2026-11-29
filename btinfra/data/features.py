"""
The feature layer — how a strategy reads an external signal it needs besides OHLCV.

btinfra fetches such features from a local HTTP API that answers an **as-of point
query**: the value of one feature, for one symbol, as of one timestamp. A strategy
reads it per bar with `ctx.feature(name)`, which asks the API for every tradable
symbol as of the *current* bar. Because the query is always "as of this bar," a
strategy can never read a future value.

(First version: one call per symbol, no caching or concurrency — kept simple on
purpose. Those are optimisations to add later if the call volume needs them.)
"""

from __future__ import annotations

import pandas as pd

from .api import DEFAULT_BASE_URL
from .http import get_json


class FeatureAPI:
    """Client for the local as-of feature API.

    Assumed endpoint (adjust `value()` to match the real service):

        GET {base_url}/feature?name=<feat>&symbol=<sym>&as_of=<iso>
        -> {"value": <float>}
    """

    def __init__(self, base_url: str | None = None) -> None:
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")

    def value(self, name: str, symbol: str, t: pd.Timestamp) -> float:
        """One feature value for one symbol, as of time `t`."""
        payload = get_json(
            "/feature",
            [("name", name), ("symbol", symbol), ("as_of", t.isoformat())],
            base_url=self.base_url, service="feature API",
        )
        return float(payload["value"])

    def cross_section(self, name: str, symbols: list[str], t: pd.Timestamp) -> pd.Series:
        """Feature `name` for every symbol, as of `t` (one API call per symbol)."""
        return pd.Series(
            {s: self.value(name, s, t) for s in symbols}, dtype="float64", name=name
        )
