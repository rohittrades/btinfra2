"""
Universe helpers — resolve an index name to its constituent tradingsymbols via
the **liveohlc API** (`/indices`, `/constituents`). No local CSV reads: the API
is the single catalog authority (same as OHLCV).

Friendly names are normalized to the API's registry names (uppercase, no
separators), so `"nifty50"`, `"NIFTY50"`, and `"nifty_it"` all resolve
(`nifty_it → NIFTYIT`). Use `available_indices()` for the exact list.

NOTE (point-in-time caveat): `/constituents` returns the index's *current*
membership, not a historical (survivorship-bias-free) record. A long backtest
that rebalances into "the Nifty 50" implicitly uses today's members throughout.
Fine for a first cut; a point-in-time endpoint is on the API wishlist.
"""

from __future__ import annotations

import re
from functools import lru_cache

from .api import fetch_constituents, fetch_indices


def _normalize(name: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", name.strip().upper())


@lru_cache(maxsize=1)
def _canonical_map() -> dict[str, str]:
    """normalized-name → exact registry name, from the API's /indices."""
    return {_normalize(n): n for n in fetch_indices()}


def _resolve(name: str) -> str:
    canon = _canonical_map().get(_normalize(name))
    if canon is None:
        raise ValueError(
            f"Unknown index '{name}'. Available: {sorted(_canonical_map().values())}"
        )
    return canon


@lru_cache(maxsize=32)
def constituents(name: str) -> tuple[str, ...]:
    """Tradingsymbols in `name` (tuple so it is hashable/cacheable)."""
    return fetch_constituents(_resolve(name))


def available_indices() -> list[str]:
    """Exact registry index names the API serves."""
    return sorted(_canonical_map().values())
