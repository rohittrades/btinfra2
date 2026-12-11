"""Strategies for btinfra2, kept outside the `btinfra` engine package.

Importing this package registers every strategy in it, so a `RunConfig` can name
them (`strategy="tp_zone_long"`). It is not installed into the venv: scripts put
the repo root on `sys.path` and `import strategies` (see scripts/run_backtest.py).
"""

from .tp_zone_long import TpZoneLong, TpZonePortfolio

__all__ = ["TpZoneLong", "TpZonePortfolio"]
