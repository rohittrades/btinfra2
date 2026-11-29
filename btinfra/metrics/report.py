"""
Optional reporting. The built-in `PerformanceMetrics.summary()` is the primary,
dependency-free path; this adds a best-effort `quantstats` HTML tearsheet when
that package is importable (it may not install cleanly on py3.14 — hence
best-effort, never required).
"""

from __future__ import annotations

from pathlib import Path

from ..engine.result import BacktestResult


def html_tearsheet(
    result: BacktestResult,
    output_path: str | Path,
    title: str = "btinfra backtest",
) -> Path | None:
    """Write a quantstats HTML tearsheet. Returns the path, or None if
    quantstats is unavailable / fails (the run is unaffected either way)."""
    try:
        import quantstats as qs  # type: ignore
    except Exception as e:  # noqa: BLE001
        print(f"  [report] quantstats unavailable ({e.__class__.__name__}); skipping tearsheet")
        return None

    daily = result.equity.resample("1D").last().dropna()
    returns = daily.pct_change().dropna()
    output_path = Path(output_path)
    try:
        qs.reports.html(returns, output=str(output_path), title=title)
    except Exception as e:  # noqa: BLE001
        print(f"  [report] tearsheet failed ({e.__class__.__name__}); skipping")
        return None
    return output_path
