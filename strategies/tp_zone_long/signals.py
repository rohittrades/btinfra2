"""
Load turningpoint's turning points as entry signals for `tp_zone_long`.

The turning points, their zone context and their position classes are built in
the turningpoint repo and handed over as parquet files (see the README beside
this file). This module reads them, checks they are the files they claim to be,
and keeps the turning points that qualify as entries.

Look-ahead: the unified file also holds `forward_*` columns, which are measured
after the decision (hindsight). They are never read: every read names its
columns (`ALLOWED_COLUMNS` plus the zone fields a filter asks for), and a
`forward_*` name is refused. Every column that is read is known at the close of
the turning point's `decision_ts` (turningpoint's own guarantee).

Signal table (one row per qualifying turning point, index `tp`):

    side, tp_type, extreme_ts, decision_ts, price, decision_close, atr, move,
    day_atr_28                      the turning point, from the unified file
    <map>_class                     position class vs the rank-1 own-side zone
    <map>_atr_move_cat              that zone's move size bin (XS..XL)
    <map>_hit                       class qualifies AND the zone passes the filters
    maps_hit                        "day", "week" or "day+week"
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, Mapping

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

#: Turning-point columns read from the unified file. All known at decision_ts.
ALLOWED_COLUMNS: tuple[str, ...] = (
    "side", "tp_type", "extreme_ts", "decision_ts", "price", "decision_close",
    "atr", "move", "day_atr_28",
)
#: Zone maps a turning point can be placed on, and their position-file prefix.
POSITION_PREFIX: dict[str, str] = {"day": "position_", "week": "position_week_"}
#: The zone type a turning point is placed against, by its side.
SIDE_ZONE: dict[str, str] = {"long": "dz", "short": "sz"}
#: Zone fields always carried into the signal table, for reporting.
REPORT_ZONE_FIELDS: tuple[str, ...] = ("atr_move_cat",)

DEFAULT_CLASSES: tuple[str, ...] = ("in_band", "through_band")
DEFAULT_TP_TYPES: tuple[str, ...] = ("standard", "extended")


def position_path(unified_path: str | Path, zone_map: str) -> Path:
    """The position file turningpoint writes beside a unified file for `zone_map`."""
    p = Path(unified_path)
    if not p.name.startswith("unified_"):
        raise ValueError(f"expected a unified_*.parquet file, got {p.name}")
    return p.with_name(POSITION_PREFIX[zone_map] + p.name.removeprefix("unified_"))


def _zone_col(zone_map: str, zone_type: str, field: str) -> str:
    return f"zone_{zone_map}_{zone_type}_rank1_{field}"


def _read(path: Path, columns: Iterable[str]) -> pd.DataFrame:
    columns = list(columns)
    leaked = [c for c in columns if c.startswith("forward_")]
    if leaked:
        raise ValueError(f"refusing to read hindsight columns {leaked} from {path.name}")
    available = set(pq.read_schema(path).names)
    missing = [c for c in columns if c not in available]
    if missing:
        raise ValueError(
            f"{path.name} has no column(s) {missing}. If 'tp_type' is missing the file "
            f"predates extended turning points: rebuild it in turningpoint."
        )
    return pd.read_parquet(path, columns=columns)


def load_signals(
    unified_path: str | Path,
    *,
    symbol: str,
    start: pd.Timestamp,
    end: pd.Timestamp,
    side: str = "long",
    maps: Iterable[str] = ("day", "week"),
    classes: Iterable[str] = DEFAULT_CLASSES,
    tp_types: Iterable[str] = DEFAULT_TP_TYPES,
    zone_filters: Mapping[str, Mapping[str, Iterable]] | None = None,
    interval: str | None = None,
) -> pd.DataFrame:
    """The qualifying turning points in `unified_path`, as a signal table.

    A turning point qualifies when it is on `side`, its `tp_type` is in
    `tp_types`, and on at least one of `maps` it is *hit*: its position class
    against that map's rank-1 own-side zone is in `classes`, and that zone passes
    every filter in ``zone_filters[map]``.

    `zone_filters` maps a zone map to ``{field: allowed values}``, field being a
    rank-1 zone column of the unified file without its prefix, e.g.
    ``{"day": {"atr_move_cat": ["M", "L", "XL"]}}``. A map with no entry is not
    filtered.

    Raises if the files are for another symbol or (when `interval` is given)
    another bar interval, don't cover ``[start, end]``,
    lack a needed column (e.g. an old file without `tp_type`), or if a position
    file doesn't match its unified file turning point for turning point.
    """
    unified_path = Path(unified_path)
    maps, classes, tp_types = tuple(maps), tuple(classes), tuple(tp_types)
    zone_filters = {m: dict(f) for m, f in (zone_filters or {}).items()}
    if side not in SIDE_ZONE:
        raise ValueError(f"side must be one of {list(SIDE_ZONE)}, got {side!r}")
    unknown = sorted(set(maps) - set(POSITION_PREFIX)) + sorted(set(zone_filters) - set(maps))
    if unknown:
        raise ValueError(f"unknown or unused zone map(s) {unknown}; maps are {maps}")
    zt = SIDE_ZONE[side]

    zone_fields = {m: sorted({*REPORT_ZONE_FIELDS, *zone_filters.get(m, {})}) for m in maps}
    columns = [*ALLOWED_COLUMNS,
               *(_zone_col(m, zt, f) for m in maps for f in zone_fields[m])]
    u = _read(unified_path, columns)
    attrs = dict(u.attrs)

    # The file must be the run's symbol and cover the run's range.
    if attrs.get("symbol") != symbol:
        raise ValueError(f"{unified_path.name} is for {attrs.get('symbol')!r}, not {symbol!r}")
    # 60minute and 15minute variants share this strategy; a config that switches
    # the run's interval but still points at the other variant's signal folder
    # must fail here, by name, not later as a decision_close mismatch.
    if interval is not None and attrs.get("interval") != interval:
        raise ValueError(f"{unified_path.name} holds {attrs.get('interval')!r} turning "
                         f"points but the run is on {interval!r} bars; point the "
                         f"config's signals at that interval's folder")
    f_from, f_to = pd.Timestamp(attrs["from_date"]), pd.Timestamp(attrs["to_date"])
    if f_from > pd.Timestamp(start) or f_to < pd.Timestamp(end):
        raise ValueError(
            f"{unified_path.name} covers {f_from} .. {f_to}, which does not cover the "
            f"run's {start} .. {end}; rebuild it for the run's range"
        )

    table = u[list(ALLOWED_COLUMNS)].copy()
    hits = []
    funnel: dict[str, int] = {}
    base = (table["side"] == side) & table["tp_type"].isin(tp_types)
    funnel[f"{side} turning points ({'+'.join(tp_types)})"] = int(base.sum())
    for m in maps:
        ppath = position_path(unified_path, m)
        pos = _read(ppath, [_zone_col(m, zt, "offset_class")])
        if pos.attrs.get("zone_interval") != m:
            raise ValueError(f"{ppath.name} is a {pos.attrs.get('zone_interval')!r} "
                             f"position file, expected {m!r}")
        if not pos.index.equals(u.index):
            raise ValueError(f"{ppath.name} does not match {unified_path.name} "
                             f"turning point for turning point; rebuild both")
        cls = pos[_zone_col(m, zt, "offset_class")].astype("object")
        table[f"{m}_class"] = cls
        for f in REPORT_ZONE_FIELDS:
            table[f"{m}_{f}"] = u[_zone_col(m, zt, f)]
        hit = base & cls.isin(classes)
        funnel[f"{m}: class in {'/'.join(classes)}"] = int(hit.sum())
        for field, allowed in zone_filters.get(m, {}).items():
            hit &= u[_zone_col(m, zt, field)].isin(list(allowed))
            funnel[f"{m}: + {field} in {list(allowed)}"] = int(hit.sum())
        table[f"{m}_hit"] = hit
        hits.append(hit)

    any_hit = np.logical_or.reduce(hits)
    table["maps_hit"] = [
        "+".join(m for m in maps if table.at[tp, f"{m}_hit"]) for tp in table.index
    ]
    out = table[any_hit].sort_values("decision_ts").copy()
    funnel["qualifying signals (any map hit)"] = len(out)

    out.attrs = {
        "unified_path": str(unified_path),
        "position_paths": {m: str(position_path(unified_path, m)) for m in maps},
        "side": side, "maps": list(maps), "classes": list(classes),
        "tp_types": list(tp_types), "zone_filters": {m: {f: list(v) for f, v in d.items()}
                                                      for m, d in zone_filters.items()},
        "funnel": funnel,
        "turningpoint": attrs,
    }
    return out
