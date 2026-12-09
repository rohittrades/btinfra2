"""
`tp_zone_long` — long a turningpoint swing low that sits in or through its daily
or weekly demand zone; one lot per signal, each with its own stop, target and
time stop. The rules are written out in the README beside this file.

Per bar, for the strategy's one symbol:

  1. EXITS — every open lot, from the bar after its entry, in this order:
       open  <= stop          -> exit at the open    (stop_gap)
       open  >= target        -> exit at the open    (target_gap)
       low   <= stop          -> exit at the stop    (stop; wins if the target
                                                       was also reached this bar)
       high  >= target        -> exit at the target  (target)
       bar  == entry + N bars -> exit at the close   (time)
     On the panel's last bar every lot still open exits at the close (end).
  2. ENTRIES — every signal decided on this bar, at this bar's close:
       stop   = price - stop_depth_datr * day_atr_28     (the extreme gives way)
       R      = entry - stop
       target = entry + rrr * R
       shares = floor(risk_per_trade * equity / R), capped so the open lots'
                value stays <= max_gross * equity; < 1 share -> skipped
  3. Both go to the engine as explicit fills (`pop_fills`), tagged with the lot
     id; `on_bar` itself returns None, so the engine's weight book is unused.

Look-ahead: a signal is acted on at the close of its own decision bar, when it
first becomes known; exits only use levels set at entry and the current bar's
own prices. `equity` for sizing is the decision bar's mark, before its fills.

Universe: with `entry_windows` set, a signal whose decision bar falls outside
them never becomes a lot — it is kept in the signals table as
`not_in_universe`, so the count is visible rather than silently missing. That
count is not the whole of what the universe excluded: a runner also trims the
run's window to membership, so most off-universe signals are never in the panel
to begin with. What lands here is what the window still lets through — a
stock's gap years, and the tail the window is padded by. The
windows come from the point-in-time Nifty 50 (`btinfra.data.cohorts`), and they
gate ENTRIES ONLY: a lot already open when the stock leaves the index runs on
to its own stop, target or time stop (decided 2026-12-05). Without the
parameter the strategy trades every signal, which is right for a single-symbol
run and wrong for a universe batch — `scripts/run_batch.py` sets it.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Mapping

import numpy as np
import pandas as pd

from btinfra.data.cohorts import session_end
from btinfra.execution import FillRequest
from btinfra.strategy import BarContext, Strategy, register

from .signals import DEFAULT_CLASSES, DEFAULT_TP_TYPES, load_signals

#: Columns a signal table must have (from `load_signals`, or built by hand in tests).
SIGNAL_COLUMNS: tuple[str, ...] = ("tp_type", "decision_ts", "price", "decision_close",
                                   "day_atr_28", "maps_hit")


def _parse_windows(
    windows: Iterable[Iterable[str | pd.Timestamp]] | None,
) -> tuple[tuple[pd.Timestamp, pd.Timestamp], ...] | None:
    """`[[from, to], ...]` as timestamps, sorted. None means no universe gate.

    An empty list is not the same as None: it says this stock was never a member
    of the run's universe, so it must trade nothing. Refusing it here would turn
    a correct, empty result into a crash mid-batch.
    """
    if windows is None:
        return None
    out: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    for w in windows:
        a, b = (pd.Timestamp(x) for x in w)
        if a > b:
            raise ValueError(f"entry window {a} .. {b} ends before it starts")
        # The ends are dates. An intraday bar on the last eligible day is inside
        # the window, so stretch a bare date to the end of its session; see
        # `cohorts.session_end`.
        out.append((a.normalize() if a == a.normalize() else a, session_end(b)))
    return tuple(sorted(out))


@dataclass
class Lot:
    lot_id: str
    tp: object
    tp_type: str
    maps_hit: str
    day_class: object
    week_class: object
    day_atr_move_cat: object
    week_atr_move_cat: object
    entry_i: int
    entry_ts: pd.Timestamp
    entry_px: float
    shares: int
    wanted_shares: int
    capped: bool
    stop: float
    target: float
    risk_per_share: float
    time_exit_i: int
    exit_i: int | None = None
    exit_ts: pd.Timestamp | None = None
    exit_px: float | None = None
    exit_reason: str | None = None


@register("tp_zone_long")
class TpZoneLong(Strategy):
    def __init__(
        self,
        signals: str | Path | pd.DataFrame,
        symbol: str = "RELIANCE",
        maps: Iterable[str] = ("day", "week"),
        classes: Iterable[str] = DEFAULT_CLASSES,
        tp_types: Iterable[str] = DEFAULT_TP_TYPES,
        zone_filters: Mapping[str, Mapping[str, Iterable]] | None = None,
        entry_windows: Iterable[Iterable[str | pd.Timestamp]] | None = None,
        stop_depth_datr: float = 0.25,
        rrr: float = 2.5,
        risk_per_trade: float = 0.01,
        max_gross: float = 1.0,
        time_stop_bars: int = 105,
    ) -> None:
        self.signals_source = signals
        self.symbol = symbol
        self.maps, self.classes, self.tp_types = tuple(maps), tuple(classes), tuple(tp_types)
        self.zone_filters = zone_filters or {}
        self.entry_windows = _parse_windows(entry_windows)
        self.stop_depth_datr = float(stop_depth_datr)
        self.rrr = float(rrr)
        self.risk_per_trade = float(risk_per_trade)
        self.max_gross = float(max_gross)
        self.time_stop_bars = int(time_stop_bars)
        if not (self.rrr > 0 and self.risk_per_trade > 0 and self.max_gross > 0
                and self.time_stop_bars > 0 and self.stop_depth_datr >= 0):
            raise ValueError("rrr, risk_per_trade, max_gross and time_stop_bars must be > 0, "
                             "stop_depth_datr >= 0")

    # ------------------------------------------------------------------ setup
    def prepare(self, panel) -> None:
        if self.symbol not in panel.symbols:
            raise ValueError(f"{self.symbol} is not in the panel ({panel.symbols})")
        timeline = panel.timeline
        if isinstance(self.signals_source, pd.DataFrame):
            sig = self.signals_source.copy()
        else:
            sig = load_signals(
                self.signals_source, symbol=self.symbol,
                start=timeline[0], end=timeline[-1], maps=self.maps,
                classes=self.classes, tp_types=self.tp_types,
                zone_filters=self.zone_filters,
                interval=getattr(panel, "interval", None),
            )
        missing = [c for c in SIGNAL_COLUMNS if c not in sig.columns]
        if missing:
            raise ValueError(f"signal table is missing {missing}")
        for c in ("day_class", "week_class", "day_atr_move_cat", "week_atr_move_cat"):
            if c not in sig.columns:
                sig[c] = None

        # Only signals decided inside the panel; each must land on one of its bars,
        # at the same close the turning point was decided on.
        sig = sig[(sig["decision_ts"] >= timeline[0]) & (sig["decision_ts"] <= timeline[-1])]
        bar = timeline.get_indexer(pd.DatetimeIndex(sig["decision_ts"]))
        if (bar < 0).any():
            raise ValueError(f"decision bars not on the panel's timeline: "
                             f"{list(sig['decision_ts'][bar < 0])[:5]}")
        closes = panel.closes[self.symbol].to_numpy()
        if not np.allclose(closes[bar], sig["decision_close"].to_numpy(), rtol=1e-9, atol=1e-6):
            worst = int(np.nanargmax(np.abs(closes[bar] - sig["decision_close"].to_numpy())))
            raise ValueError(
                f"signal decision_close {sig['decision_close'].iloc[worst]} != panel close "
                f"{closes[bar][worst]} at {sig['decision_ts'].iloc[worst]}: the signals "
                f"and the backtest are not reading the same bars"
            )
        sig = sig.assign(bar=bar)
        # The universe gate. Entries only: a lot already open when its stock
        # leaves the index finishes on its own terms, so nothing here touches
        # exits. Off-universe signals stay in the table, marked, because "this
        # stock was not in the Nifty 50 that year" is a result, not a gap.
        if self.entry_windows is None:
            in_universe = pd.Series(True, index=sig.index)
        else:
            ts = pd.DatetimeIndex(sig["decision_ts"])
            in_universe = pd.Series(False, index=sig.index)
            for a, b in self.entry_windows:
                in_universe |= pd.Series((ts >= a) & (ts <= b), index=sig.index)
        sig = sig.assign(in_universe=in_universe)
        self.signals = sig
        self.skipped: dict[object, str] = {
            tp: "not_in_universe" for tp in sig.index[~in_universe]
        }
        self._by_bar: dict[int, list] = {}
        for tp, row in sig[in_universe].iterrows():
            self._by_bar.setdefault(int(row["bar"]), []).append((tp, row))

        self._o = panel.opens[self.symbol].to_numpy()
        self._h = panel.highs[self.symbol].to_numpy()
        self._l = panel.lows[self.symbol].to_numpy()
        self._c = closes
        self._last_i = panel.n_bars - 1
        self.open_lots: list[Lot] = []
        self.closed_lots: list[Lot] = []
        self._fills: list[FillRequest] = []

    # --------------------------------------------------------------- per bar
    def on_bar(self, ctx: BarContext) -> None:
        i = ctx.i
        if not np.isfinite(self._c[i]):
            return None  # no bar for the symbol here: nothing can trade

        # 1. exits, for lots entered on an earlier bar
        for lot in list(self.open_lots):
            px, reason = self._exit_level(lot, i)
            if reason:
                self._close(lot, i, ctx.t, px, reason)

        # 2. entries at this bar's close
        for tp, row in self._by_bar.get(i, []):
            if i == self._last_i:
                self.skipped[tp] = "last_bar"
                continue
            self._open(tp, row, i, ctx)

        # the last bar closes whatever is still open
        if i == self._last_i:
            for lot in list(self.open_lots):
                self._close(lot, i, ctx.t, float(self._c[i]), "end")
        return None

    def pop_fills(self) -> list[FillRequest] | None:
        out, self._fills = self._fills, []
        return out or None

    # ---------------------------------------------------------------- lots
    def _exit_level(self, lot: Lot, i: int) -> tuple[float | None, str | None]:
        o, h, lo, c = float(self._o[i]), float(self._h[i]), float(self._l[i]), float(self._c[i])
        if o <= lot.stop:
            return o, "stop_gap"
        if o >= lot.target:
            return o, "target_gap"
        if lo <= lot.stop:
            return lot.stop, "stop"
        if h >= lot.target:
            return lot.target, "target"
        if i >= lot.time_exit_i:
            return c, "time"
        return None, None

    def _open(self, tp, row, i: int, ctx: BarContext) -> None:
        entry = float(self._c[i])
        stop = float(row["price"]) - self.stop_depth_datr * float(row["day_atr_28"])
        risk = entry - stop
        if not (np.isfinite(risk) and risk > 0):
            self.skipped[tp] = "no_risk"
            return
        equity = float(ctx.equity)
        wanted = math.floor(self.risk_per_trade * equity / risk)
        held = sum(lot.shares for lot in self.open_lots) * entry
        room = math.floor(max(self.max_gross * equity - held, 0.0) / entry)
        shares = min(wanted, room)
        if shares < 1:
            self.skipped[tp] = "cap" if wanted >= 1 else "size_below_1"
            return
        lot = Lot(
            lot_id=f"L{len(self.open_lots) + len(self.closed_lots) + 1:04d}",
            tp=tp, tp_type=row["tp_type"], maps_hit=row["maps_hit"],
            day_class=row["day_class"], week_class=row["week_class"],
            day_atr_move_cat=row["day_atr_move_cat"],
            week_atr_move_cat=row["week_atr_move_cat"],
            entry_i=i, entry_ts=ctx.t, entry_px=entry, shares=int(shares),
            wanted_shares=int(wanted), capped=shares < wanted,
            stop=stop, target=entry + self.rrr * risk, risk_per_share=risk,
            time_exit_i=i + self.time_stop_bars,
        )
        self.open_lots.append(lot)
        self._fills.append(FillRequest(self.symbol, lot.shares, entry, tag=lot.lot_id))

    def _close(self, lot: Lot, i: int, t, px: float, reason: str) -> None:
        lot.exit_i, lot.exit_ts, lot.exit_px, lot.exit_reason = i, t, float(px), reason
        self.open_lots.remove(lot)
        self.closed_lots.append(lot)
        self._fills.append(FillRequest(self.symbol, -lot.shares, float(px), tag=lot.lot_id))

    # ---------------------------------------------------------------- output
    def finalize(self, result) -> dict[str, pd.DataFrame]:
        """`lots`: one row per lot, with the prices actually filled (after
        slippage) and the costs paid, from the engine's blotter by tag.
        `signals`: every qualifying signal, and whether it became a lot."""
        lots = pd.DataFrame([asdict(lot) for lot in self.closed_lots])
        if lots.empty:
            lots = pd.DataFrame(columns=[*Lot.__dataclass_fields__, "bars_held",
                                         "entry_fill", "exit_fill", "costs",
                                         "pnl_gross", "pnl_net", "r_gross", "r_net"])
        else:
            tr = result.trades
            buys = tr[tr["quantity"] > 0].groupby("tag")["price"].first()
            sells = tr[tr["quantity"] < 0].groupby("tag")["price"].first()
            costs = tr.groupby("tag")["cost"].sum()
            lots["bars_held"] = lots["exit_i"] - lots["entry_i"]
            lots["entry_fill"] = lots["lot_id"].map(buys)
            lots["exit_fill"] = lots["lot_id"].map(sells)
            lots["costs"] = lots["lot_id"].map(costs)
            lots["pnl_gross"] = lots["shares"] * (lots["exit_fill"] - lots["entry_fill"])
            lots["pnl_net"] = lots["pnl_gross"] - lots["costs"]
            at_risk = lots["shares"] * lots["risk_per_share"]
            lots["r_gross"] = lots["pnl_gross"] / at_risk
            lots["r_net"] = lots["pnl_net"] / at_risk
            lots = lots.sort_values("entry_i").reset_index(drop=True)

        sig = self.signals.copy()
        taken = {lot.tp: lot.lot_id for lot in self.closed_lots}
        sig["lot_id"] = [taken.get(tp) for tp in sig.index]
        sig["skip_reason"] = [self.skipped.get(tp) for tp in sig.index]
        sig.attrs = dict(self.signals.attrs)
        return {"lots": lots, "signals": sig}
