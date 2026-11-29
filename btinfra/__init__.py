"""btinfra — modular, event-driven backtesting infrastructure for SuperTrader.

Price data comes from the liveohlc API (`ApiSource`); the on-disk parquet
store (kitedataloader contract) and a Kite Connect live source sit behind the
same `DataSource` seam.

This repo ships the engine only — no strategies are registered. Write one,
register it, then run it by name:

    import btinfra as bt
    from btinfra.strategy import Strategy, register

    @register("my_strategy")
    class MyStrategy(Strategy):
        def on_bar(self, ctx):
            ...                      # return a target book, or None to hold

    res = bt.run(bt.RunConfig(name="demo", strategy="my_strategy",
                              symbols=["RELIANCE"], interval="day",
                              start="2018-01-01", end="2024-12-31"))
    print(res.summary())
"""

from __future__ import annotations

__version__ = "0.0.1"

from .runner import RunConfig, RunResult, run, sweep
from .metrics import compute_metrics

__all__ = ["RunConfig", "RunResult", "run", "sweep", "compute_metrics", "__version__"]
