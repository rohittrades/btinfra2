"""
The point-in-time universe gate, shared by both runners.

A run may only ENTER a stock while it was actually in the Nifty 50
(`btinfra.data.cohorts`). Without that, a backtest keeps trading a name that
left the index years ago and quietly stops being a large-cap backtest — which
is the whole reason the cohorts file exists.

Two rules, and they are the reason this is a module rather than a few lines in
each script:

  - **entries are gated, exits are not** (decided 2026-12-05). A lot already
    open when its stock leaves the index at the March review runs on to its own
    stop, target or time stop. Squaring off at the review would be an exit the
    strategy never asked for.
  - so a run's end is **padded** past the last eligible bar by `exit_tail`, or
    those lots would be force-closed at the last bar and the policy would exist
    only on paper. The pad is clipped to what the run asked for, so a tune run
    cannot reach into the holdout to finish them.

`run_backtest.py` and `run_batch.py` both call this. One gated path and one
ungated path is how a result nobody can trust gets made.
"""

from __future__ import annotations

import inspect
import math

import pandas as pd

from btinfra.config import SESSION_MINUTES
from btinfra.data import cohorts
from btinfra.strategy.registry import STRATEGIES

Window = tuple[str, str]


def bars_per_session(interval: str) -> int:
    """Bars one NSE session yields at this interval (09:15–15:30 = 375 minutes)."""
    if interval == "day":
        return 1
    if interval.endswith("minute"):
        mins = int(interval.removesuffix("minute") or 1)
        return math.ceil(SESSION_MINUTES / mins)
    raise ValueError(f"cannot size a session in {interval!r} bars")


def exit_tail(interval: str, time_stop_bars: int) -> pd.Timedelta:
    """How far past its last eligible bar a stock's window must run so a lot
    opened on that bar can still hit its stop, target or time stop.

    The time stop is the binding one: after `time_stop_bars` the lot is closed
    whatever happens. Converted to sessions, then to calendar days with room for
    weekends and holidays. Erring long is free — entries are gated, so extra
    bars at the end can only let open lots resolve — while erring short
    force-closes them at the run's last bar and calls that an exit.
    """
    sessions = math.ceil(time_stop_bars / bars_per_session(interval))
    return pd.Timedelta(days=math.ceil(sessions * 7 / 5) + 10)


def accepts_windows(strategy: str) -> bool:
    """Does this registered strategy take `entry_windows`? Injecting the gate
    into one that does not would crash the run, and silently skipping it would
    hide that the run is ungated — callers need to tell the two apart."""
    cls = STRATEGIES.get(strategy)
    if cls is None:
        return False
    return "entry_windows" in inspect.signature(cls.__init__).parameters


def tail_for(base: dict) -> pd.Timedelta:
    """The pad for this config's interval and time stop."""
    return exit_tail(base.get("interval", "60minute"),
                     int(base.get("strategy_params", {}).get("time_stop_bars", 105)))


def plan(
    symbols: list[str], start, end, path=None,
) -> tuple[dict[str, tuple[Window, ...]], dict[str, str]]:
    """Per symbol: the windows it may be entered in, and why some cannot run.

    Membership is read for the run's own range, so the gate can never be wider
    than the phase being tested.
    """
    members = cohorts.by_tradingsymbol(path, as_of=end, since=start)
    windows: dict[str, tuple[Window, ...]] = {}
    off: dict[str, str] = {}
    for sym in symbols:
        m = members.get(sym)
        if m is None:
            off[sym] = "not in the Nifty 50 at any point in this window"
            continue
        wins = m.entry_windows(floor=start, ceil=end)
        if not wins:
            off[sym] = "no membership inside the run's range"
            continue
        windows[sym] = tuple((str(a), str(b)) for a, b in wins)
    return windows, off


def clip(start, end, windows: tuple[Window, ...], tail: pd.Timedelta) -> tuple[str, str]:
    """A run's range narrowed to this stock: start at the first bar it could be
    entered on, end a `tail` past the last one — never past what was asked for."""
    lo = max(pd.Timestamp(start), pd.Timestamp(windows[0][0]))
    hi = min(pd.Timestamp(end), pd.Timestamp(windows[-1][1]) + tail)
    return str(lo), str(hi)
