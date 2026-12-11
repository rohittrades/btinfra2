"""
`tp_zone_portfolio` — `tp_zone_long`'s entries and exits, run over many stocks in
ONE account with a fixed number of equal-sized positions.

`tp_zone_long` trades one stock per run, each stock with its own capital. This
class keeps every per-trade rule (entry, stop, target, time stop, the exit
order, the universe gate) and changes only how trades share money:

  * **N equal positions** (`n_positions`, 15 by default). A new trade gets
    1/N of the account's value at the decision close (so sizes grow and shrink
    with the account), and at most N trades are open at once. A second signal
    in a stock that is already held opens a separate trade and takes its own
    position, as in `tp_zone_long` (overlap adds a lot).
  * **No free position → the signal is skipped** (`no_slot`).
  * **Cash.** A trade needs the cash to pay for itself plus a charges reserve
    (`charges_reserve`, 0.2% a side, above NSE delivery charges of ~0.12%), so
    the account never borrows. If positions have gained, a free position can
    find less cash than 1/N of the account; the trade is then made smaller
    (`capped`), or skipped as `no_cash` when not even one share fits.
  * **One bar, many stocks.** Every exit on a bar is taken before any entry, so
    a position freed on a bar can be reused on that bar's close. When several
    stocks signal on one bar and there are fewer free positions than signals,
    they are taken in a random order drawn from (`seed`, bar) — fixed for a
    seed, and independent of what happened on other bars.

The per-trade rules (see strategy.py and the README) are unchanged:

  exits, from the bar after entry, in this order:
     open  <= stop     -> at the open   (stop_gap)
     open  >= target   -> at the open   (target_gap)
     low   <= stop     -> at the stop   (stop; wins a bar that also hit the target)
     high  >= target   -> at the target (target)
     N bars after entry -> at the close (time)
  entry at the decision bar's close; stop = extreme - stop_depth_datr * day ATR;
  target = entry + rrr * (entry - stop).

**Bars are counted per stock.** The panel's timeline is the union of every
stock's bars, so a stock may have no bar where others do. The time stop counts
the stock's OWN bars (as a one-stock run does), and a stock is only checked for
exits on bars it printed. A stock whose data ends before the panel does closes
its open trades at its own last bar (`end`), and takes no entry on it.

Look-ahead: as `tp_zone_long` — a signal acts at the close of its own decision
bar; exits use levels set at entry and the current bar's prices; sizing uses
the decision bar's mark before its fills.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Mapping

import numpy as np
import pandas as pd

from btinfra.execution import FillRequest
from btinfra.strategy import BarContext, Strategy, register

from .signals import DEFAULT_CLASSES, DEFAULT_TP_TYPES, load_signals
from .strategy import SIGNAL_COLUMNS, _parse_windows


@dataclass
class PortfolioLot:
    lot_id: str
    symbol: str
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
    slot_value: float
    stop: float
    target: float
    risk_per_share: float
    time_exit_i: int
    exit_i: int | None = None
    exit_ts: pd.Timestamp | None = None
    exit_px: float | None = None
    exit_reason: str | None = None


@register("tp_zone_portfolio")
class TpZonePortfolio(Strategy):
    def __init__(
        self,
        signals: Mapping[str, str | Path | pd.DataFrame],
        maps: Iterable[str] = ("day",),
        classes: Iterable[str] = DEFAULT_CLASSES,
        tp_types: Iterable[str] = DEFAULT_TP_TYPES,
        zone_filters: Mapping[str, Mapping[str, Iterable]] | None = None,
        entry_windows: Mapping[str, Iterable[Iterable[str | pd.Timestamp]]] | None = None,
        stop_depth_datr: float = 0.25,
        rrr: float = 2.5,
        n_positions: int = 15,
        time_stop_bars: int = 105,
        charges_reserve: float = 0.002,
        seed: int = 0,
    ) -> None:
        if not signals:
            raise ValueError("signals: give one signal file (or table) per stock")
        self.signals_source = dict(signals)
        self.maps, self.classes, self.tp_types = tuple(maps), tuple(classes), tuple(tp_types)
        self.zone_filters = zone_filters or {}
        # None = no universe gate at all. With a gate, a stock missing from the
        # mapping was never a member, so it may not be entered.
        self.entry_windows = (None if entry_windows is None else
                              {s: _parse_windows(w) for s, w in entry_windows.items()})
        self.stop_depth_datr = float(stop_depth_datr)
        self.rrr = float(rrr)
        self.n_positions = int(n_positions)
        self.time_stop_bars = int(time_stop_bars)
        self.charges_reserve = float(charges_reserve)
        self.seed = int(seed)
        if not (self.rrr > 0 and self.n_positions > 0 and self.time_stop_bars > 0
                and self.stop_depth_datr >= 0 and 0 <= self.charges_reserve < 0.1):
            raise ValueError("rrr, n_positions and time_stop_bars must be > 0, "
                             "stop_depth_datr >= 0, charges_reserve in [0, 0.1)")

    # ------------------------------------------------------------------ setup
    def _load(self, sym: str, timeline: pd.DatetimeIndex, interval) -> pd.DataFrame:
        src = self.signals_source[sym]
        if isinstance(src, pd.DataFrame):
            return src.copy()
        # A stock listed inside the window has a file that starts later than the
        # panel: load it over what it covers, not over the whole panel.
        attrs = pd.read_parquet(src, columns=["side"]).attrs
        lo = max(timeline[0], pd.Timestamp(attrs["from_date"]))
        hi = min(timeline[-1], pd.Timestamp(attrs["to_date"]))
        if lo > hi:
            return pd.DataFrame(columns=list(SIGNAL_COLUMNS))
        return load_signals(src, symbol=sym, start=lo, end=hi, maps=self.maps,
                            classes=self.classes, tp_types=self.tp_types,
                            zone_filters=self.zone_filters, interval=interval)

    def prepare(self, panel) -> None:
        unknown = sorted(set(self.signals_source) - set(panel.symbols))
        if unknown:
            raise ValueError(f"signals given for stocks not in the panel: {unknown}")
        timeline = panel.timeline
        self._col = {s: j for j, s in enumerate(panel.symbols)}
        self._o = panel.opens.to_numpy(dtype=float)
        self._h = panel.highs.to_numpy(dtype=float)
        self._l = panel.lows.to_numpy(dtype=float)
        self._c = panel.closes.to_numpy(dtype=float)
        has_bar = np.isfinite(self._c)
        # Each stock's own bars, by panel index, and its last one.
        self._own_bars = {s: np.flatnonzero(has_bar[:, j]) for s, j in self._col.items()}
        self._last_i = panel.n_bars - 1
        self._stock_last = {s: (int(b[-1]) if len(b) else -1)
                            for s, b in self._own_bars.items()}

        tables = []
        for sym in self.signals_source:
            sig = self._load(sym, timeline, getattr(panel, "interval", None))
            missing = [c for c in SIGNAL_COLUMNS if c not in sig.columns]
            if missing:
                raise ValueError(f"{sym}: signal table is missing {missing}")
            for c in ("day_class", "week_class", "day_atr_move_cat", "week_atr_move_cat"):
                if c not in sig.columns:
                    sig[c] = None
            sig = sig[(sig["decision_ts"] >= timeline[0]) & (sig["decision_ts"] <= timeline[-1])]
            if sig.empty:
                continue
            bar = timeline.get_indexer(pd.DatetimeIndex(sig["decision_ts"]))
            if (bar < 0).any():
                raise ValueError(f"{sym}: decision bars not on the panel's timeline: "
                                 f"{list(sig['decision_ts'][bar < 0])[:5]}")
            closes = self._c[bar, self._col[sym]]
            if not np.allclose(closes, sig["decision_close"].to_numpy(dtype=float),
                               rtol=1e-9, atol=1e-6):
                worst = int(np.nanargmax(np.abs(closes - sig["decision_close"].to_numpy(dtype=float))))
                raise ValueError(
                    f"{sym}: signal decision_close {sig['decision_close'].iloc[worst]} != panel "
                    f"close {closes[worst]} at {sig['decision_ts'].iloc[worst]}: the signals and "
                    f"the backtest are not reading the same bars")
            if self.entry_windows is None:
                in_universe = np.ones(len(sig), dtype=bool)
            else:
                ts = pd.DatetimeIndex(sig["decision_ts"])
                in_universe = np.zeros(len(sig), dtype=bool)
                for a, b in self.entry_windows.get(sym, ()):
                    in_universe |= np.asarray((ts >= a) & (ts <= b))
            tables.append(sig.assign(symbol=sym, bar=bar, in_universe=in_universe)
                          .rename_axis("tp").reset_index())
        if not tables:
            raise ValueError("no signal inside the panel for any stock")
        sig = pd.concat(tables, ignore_index=True).sort_values(
            ["bar", "symbol", "tp"], kind="stable").reset_index(drop=True)
        self.signals = sig
        self.skipped: dict[int, str] = {k: "not_in_universe"
                                        for k in sig.index[~sig["in_universe"]]}
        self._by_bar: dict[int, list[int]] = {}
        for k, b in zip(sig.index[sig["in_universe"]], sig["bar"][sig["in_universe"]]):
            self._by_bar.setdefault(int(b), []).append(int(k))

        self.open_lots: list[PortfolioLot] = []
        self.closed_lots: list[PortfolioLot] = []
        self._taken: dict[int, str] = {}
        self._fills: list[FillRequest] = []
        self._n_lots = 0

    # --------------------------------------------------------------- per bar
    def on_bar(self, ctx: BarContext) -> None:
        i = ctx.i
        freed = 0.0  # cash this bar's exits bring in, net of the charges reserve

        # 1. exits — every stock, before any entry
        for lot in list(self.open_lots):
            j = self._col[lot.symbol]
            if not np.isfinite(self._c[i, j]):
                continue  # this stock printed no bar here
            px, reason = self._exit_level(lot, i, j)
            if reason is None and (i == self._last_i or i == self._stock_last[lot.symbol]):
                px, reason = float(self._c[i, j]), "end"
            if reason:
                self._close(lot, i, ctx.t, px, reason)
                freed += lot.shares * px * (1.0 - self.charges_reserve)

        # 2. entries at this bar's close
        cands = self._by_bar.get(i)
        if cands:
            if len(cands) > 1:
                order = np.random.default_rng([self.seed, i]).permutation(len(cands))
                cands = [cands[k] for k in order]
            # The engine's cash before this bar's fills: equity is marked at the
            # same closes, so cash = equity - holdings at those closes.
            held = sum(q * float(ctx.close_row[self._col[s]]) for s, q in ctx.positions.items())
            cash = float(ctx.equity) - held + freed
            for k in cands:
                cash -= self._open(k, i, ctx, cash)
        return None

    def pop_fills(self) -> list[FillRequest] | None:
        out, self._fills = self._fills, []
        return out or None

    # ---------------------------------------------------------------- lots
    def _exit_level(self, lot: PortfolioLot, i: int, j: int) -> tuple[float | None, str | None]:
        o, h, lo, c = self._o[i, j], self._h[i, j], self._l[i, j], self._c[i, j]
        if o <= lot.stop:
            return float(o), "stop_gap"
        if o >= lot.target:
            return float(o), "target_gap"
        if lo <= lot.stop:
            return lot.stop, "stop"
        if h >= lot.target:
            return lot.target, "target"
        if i >= lot.time_exit_i:
            return float(c), "time"
        return None, None

    def _open(self, k: int, i: int, ctx: BarContext, cash: float) -> float:
        """Open signal `k` if it fits; return the cash it uses."""
        row = self.signals.loc[k]
        sym = row["symbol"]
        if i == self._last_i or i == self._stock_last[sym]:
            self.skipped[k] = "last_bar"
            return 0.0
        entry = float(self._c[i, self._col[sym]])
        stop = float(row["price"]) - self.stop_depth_datr * float(row["day_atr_28"])
        risk = entry - stop
        if not (np.isfinite(risk) and risk > 0):
            self.skipped[k] = "no_risk"
            return 0.0
        if len(self.open_lots) >= self.n_positions:
            self.skipped[k] = "no_slot"
            return 0.0
        slot = float(ctx.equity) / self.n_positions
        wanted = math.floor(slot / entry)
        afford = math.floor(max(cash, 0.0) / (entry * (1.0 + self.charges_reserve)))
        shares = min(wanted, afford)
        if shares < 1:
            self.skipped[k] = "no_cash" if wanted >= 1 else "size_below_1"
            return 0.0

        # The time stop is N of the stock's own bars after entry; past its last
        # bar it never fires, and the stock's last bar closes the lot (`end`).
        own = self._own_bars[sym]
        pos = int(np.searchsorted(own, i))
        time_exit_i = int(own[pos + self.time_stop_bars]) if pos + self.time_stop_bars < len(own) \
            else self._last_i + 1
        self._n_lots += 1
        lot = PortfolioLot(
            lot_id=f"{sym}:{self._n_lots:05d}", symbol=sym, tp=row["tp"],
            tp_type=row["tp_type"], maps_hit=row["maps_hit"],
            day_class=row["day_class"], week_class=row["week_class"],
            day_atr_move_cat=row["day_atr_move_cat"],
            week_atr_move_cat=row["week_atr_move_cat"],
            entry_i=i, entry_ts=ctx.t, entry_px=entry, shares=int(shares),
            wanted_shares=int(wanted), capped=shares < wanted, slot_value=slot,
            stop=stop, target=entry + self.rrr * risk, risk_per_share=risk,
            time_exit_i=time_exit_i,
        )
        self.open_lots.append(lot)
        self._taken[k] = lot.lot_id
        self._fills.append(FillRequest(sym, lot.shares, entry, tag=lot.lot_id))
        return lot.shares * entry * (1.0 + self.charges_reserve)

    def _close(self, lot: PortfolioLot, i: int, t, px: float, reason: str) -> None:
        lot.exit_i, lot.exit_ts, lot.exit_px, lot.exit_reason = i, t, float(px), reason
        self.open_lots.remove(lot)
        self.closed_lots.append(lot)
        self._fills.append(FillRequest(lot.symbol, -lot.shares, float(px), tag=lot.lot_id))

    # ---------------------------------------------------------------- output
    def finalize(self, result) -> dict[str, pd.DataFrame]:
        """`lots`: one row per trade, with fills, costs, P&L, R and the return on
        the position. `signals`: every qualifying signal, and what became of it.
        `bars_held` counts the stock's own bars."""
        cols = [*PortfolioLot.__dataclass_fields__, "bars_held", "entry_fill", "exit_fill",
                "costs", "pnl_gross", "pnl_net", "r_gross", "r_net", "ret_net"]
        lots = pd.DataFrame([asdict(lot) for lot in self.closed_lots])
        if lots.empty:
            lots = pd.DataFrame(columns=cols)
        else:
            tr = result.trades
            buys = tr[tr["quantity"] > 0].groupby("tag")["price"].first()
            sells = tr[tr["quantity"] < 0].groupby("tag")["price"].first()
            costs = tr.groupby("tag")["cost"].sum()
            lots["bars_held"] = [
                int(np.searchsorted(self._own_bars[s], x) - np.searchsorted(self._own_bars[s], e))
                for s, e, x in zip(lots["symbol"], lots["entry_i"], lots["exit_i"])]
            lots["entry_fill"] = lots["lot_id"].map(buys)
            lots["exit_fill"] = lots["lot_id"].map(sells)
            lots["costs"] = lots["lot_id"].map(costs)
            lots["pnl_gross"] = lots["shares"] * (lots["exit_fill"] - lots["entry_fill"])
            lots["pnl_net"] = lots["pnl_gross"] - lots["costs"]
            at_risk = lots["shares"] * lots["risk_per_share"]
            lots["r_gross"] = lots["pnl_gross"] / at_risk
            lots["r_net"] = lots["pnl_net"] / at_risk
            lots["ret_net"] = lots["pnl_net"] / (lots["shares"] * lots["entry_fill"])
            lots = lots.sort_values(["entry_i", "lot_id"]).reset_index(drop=True)

        sig = self.signals.copy()
        sig["lot_id"] = [self._taken.get(k) for k in sig.index]
        sig["skip_reason"] = [self.skipped.get(k) for k in sig.index]
        return {"lots": lots, "signals": sig}
