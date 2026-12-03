"""
`run(config)` — the one entry point that wires the whole pipeline together:

    RunConfig
      → resolve symbols (explicit or via index)
      → make_source (local / kite)
      → Panel.build (align symbols on one timeline)
      → build strategy from the registry
      → BacktestEngine.run (cost model + slippage)
      → compute_metrics
      → strategy.finalize (strategy-specific frames, e.g. a lot-level trade log)
      → persist artifacts (equity/trades parquet, metrics/config json, extras)

Returns a `RunResult` bundling the raw result, the metrics, the config, the
panel it ran on, the strategy's extras, and the output directory (if persisted).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd

from ..config import RESULTS_ROOT
from ..data import make_source
from ..data.features import FeatureAPI
from ..engine import BacktestEngine, BacktestResult, Panel
from ..execution import BpsSlippage, IndianEquityCostModel
from ..metrics import PerformanceMetrics, compute_metrics
from ..strategy import build as build_strategy
from .config import RunConfig


@dataclass
class RunResult:
    config: RunConfig
    result: BacktestResult
    metrics: PerformanceMetrics
    out_dir: Path | None
    panel: Panel | None = None
    # Strategy-specific frames from `Strategy.finalize`, each saved as <key>.parquet.
    extras: dict[str, pd.DataFrame] = field(default_factory=dict)

    def summary(self) -> str:
        head = f"=== {self.config.name} [{self.config.strategy}] ==="
        tail = f"\nartifacts: {self.out_dir}" if self.out_dir else ""
        return f"{head}\n{self.metrics.summary()}{tail}"


def run(config: RunConfig) -> RunResult:
    symbols = config.resolved_symbols()
    source = make_source(
        config.source,
        base_url=config.base_url,
        instrument_type=config.instrument_type,
        mode=config.mode,
        exclude=config.exclude,
    )
    start = pd.Timestamp(config.start).to_pydatetime()
    end = pd.Timestamp(config.end).to_pydatetime()

    panel = Panel.build(source, symbols, config.interval, start, end)

    strategy = build_strategy(config.strategy, **config.strategy_params)
    engine = BacktestEngine(
        cost_model=IndianEquityCostModel(product=config.product),
        slippage=BpsSlippage(config.slippage_bps),
    )
    feature_api = FeatureAPI(config.feature_base_url)  # external as-of feature API
    result = engine.run(strategy, panel, config.initial_capital, feature_api)
    metrics = compute_metrics(result)
    extras = strategy.finalize(result) or {}

    out_dir = _persist(config, result, metrics, extras) if config.persist else None
    return RunResult(config=config, result=result, metrics=metrics, out_dir=out_dir,
                     panel=panel, extras=extras)


def _persist(
    config: RunConfig,
    result: BacktestResult,
    metrics: PerformanceMetrics,
    extras: dict[str, pd.DataFrame],
) -> Path:
    root = Path(config.results_dir) if config.results_dir else RESULTS_ROOT
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = root / f"{config.name}_{stamp}"
    out_dir.mkdir(parents=True, exist_ok=True)

    result.equity.to_frame().to_parquet(out_dir / "equity.parquet")
    result.cash.to_frame().to_parquet(out_dir / "cash.parquet")
    if not result.trades.empty:
        result.trades.to_parquet(out_dir / "trades.parquet")
    for key, frame in extras.items():
        frame.to_parquet(out_dir / f"{key}.parquet")
    (out_dir / "metrics.json").write_text(json.dumps(metrics.as_dict(), indent=2, default=str))
    (out_dir / "config.json").write_text(json.dumps(config.to_dict(), indent=2, default=str))
    return out_dir
