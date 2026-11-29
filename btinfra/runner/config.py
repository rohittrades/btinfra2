"""
`RunConfig` — the single, serializable description of a backtest. Everything a
run needs is here (universe, interval, dates, strategy + params, costs,
capital), so a run can be reproduced from `config.json` alone.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..data import universe


@dataclass
class RunConfig:
    name: str
    strategy: str  # registry key, e.g. "my_strategy"
    strategy_params: dict = field(default_factory=dict)

    # Base URL of the external as-of feature API a strategy reads via
    # `ctx.feature(name)`. None -> the default (see data.features.FeatureAPI).
    feature_base_url: str | None = None

    # universe: give EITHER explicit symbols OR an index name to resolve.
    symbols: list[str] | None = None
    universe: str | None = None

    # Data source. btinfra fetches OHLCV from the liveohlc API only (no parquet
    # fallback); "local"/"kite" exist for explicit opt-in.
    source: str = "api"  # "api" | "local" | "kite"
    base_url: str | None = None  # liveohlc base; None → LIVEOHLC_BASE_URL / localhost
    instrument_type: str = "stock"  # "stock" | "index" (API addressing)
    mode: str = "default"  # index mode: "default" (official) | "equalwt"
    exclude: list[str] = field(default_factory=list)  # equal-weight drops
    interval: str = "day"
    start: str = "2018-01-01"
    end: str = "2025-12-31"

    initial_capital: float = 1_000_000.0
    product: str = "delivery"  # cost model: "delivery" | "intraday"
    slippage_bps: float = 0.0

    persist: bool = True
    results_dir: str | None = None  # default: config.RESULTS_ROOT

    def resolved_symbols(self) -> list[str]:
        if self.symbols:
            return list(self.symbols)
        if self.universe:
            return list(universe.constituents(self.universe))
        raise ValueError(f"RunConfig '{self.name}' needs `symbols` or `universe`.")

    def to_dict(self) -> dict:
        return asdict(self)
