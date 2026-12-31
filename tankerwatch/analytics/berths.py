"""How many barrels a day did big tankers unload and load at US berths in one week? Pure counting: no database, no price.

The same rules as ``results/ships/berths.py`` and ``check.py``, which passed the exam on 2023 to 2025 (``results/ships/LOCK2.md``). They are locked:
a changed number here means a new exam. ``tests/test_berths.py`` holds both against each other.

  stop       a tanker lying still (under 0.7 knots) for 8 hours or more within 2 km, and moored for most of that time
  direction  its own typed depth changed by 2 m or more; else what other ships did within 3 km in 2022 (3 or more of them, 80 % agree); else unknown
  barrels    from the change of depth and the size of the ship; else the middle cargo of its class in 2022
  cargo      stops of one ship in the same direction less than 5 days apart are one cargo, counted when the last of them ends

One known difference: the live feed stores "speed not known" as 0 knots, the exam read it as moving. That is 1 position in 7,000. On 2023 to 2025 it
leaves the miss (623) and the right side (67.1 %) as they were (``results/ships/donald/speed.txt``).
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

LEARNED = Path(__file__).with_name("berths_2022.json")        # made by results/ships/donald/pack_berths.py from the tracks of 2022
NY = ZoneInfo("America/New_York")
CELL = 0.25                                                    # degrees
COLUMNS = ["ship", "t", "lat", "lon", "knots", "status", "depth"]


@lru_cache(maxsize=1)
def learned() -> dict[str, Any]:
    d = json.loads(LEARNED.read_text())
    lat, lon, sign, ship = (np.array(x) for x in zip(*d["votes"]))
    return {"lat": np.radians(lat), "lon": np.radians(lon), "up": sign > 0, "ship": ship.astype(int),
            "cells": {tuple(c) for c in d["cells"]}, "middle": d["middle"]}


def crude_size(length: float | None, width: float | None) -> bool:
    """Aframax or larger, and not the long and slim shape of a gas carrier."""
    if not length or not width or length < 219 or width < 40:
        return False
    return not ((length >= 280 and width <= 55) or (length >= 262 and width < 44))


def in_reach(lat: float, lon: float) -> bool:
    """Close to a berth or anchorage of 2022. The feed hears the whole world, the exam only knew US waters.
    Asked about stops, not about positions: where a ship goes afterwards says that it has left, and its new depth."""
    return (int(np.floor(lat / CELL)), int(np.floor(lon / CELL))) in learned()["cells"]


def hourly(rows: Iterable[tuple]) -> pd.DataFrame:
    """``rows``: (ship, time in UTC, lat, lon, knots, status, depth) -> the first one of every ship and hour, as in the learning year."""
    d = pd.DataFrame(list(rows), columns=COLUMNS)
    if d.empty:
        return d
    d["t"] = pd.to_datetime(d.t, utc=True, format="ISO8601").dt.tz_localize(None)
    d = d.sort_values(["ship", "t"], kind="stable")
    d = d[~d.assign(hour=d.t.dt.floor("h")).duplicated(["ship", "hour"])]
    depth = pd.to_numeric(d.depth, errors="coerce")
    return d.assign(lat=d.lat.round(3), lon=d.lon.round(3), depth=depth.where(depth > 0)).reset_index(drop=True)


def stops(d: pd.DataFrame, sizes: dict[int, tuple[float, float]]) -> pd.DataFrame:
    """Stops at a berth. Only ended ones: a ship that still lies there, or was never heard again, has not left."""
    out = []
    for ship, x in d.groupby("ship"):
        t, la, lo, status, depth = (x[c].to_numpy() for c in ("t", "lat", "lon", "status", "depth"))
        still, n, i = x.knots.to_numpy(float) < 0.7, len(x), 0
        while i < n:
            if not still[i]:
                i += 1
                continue
            j = i
            while j + 1 < n and still[j + 1] and abs(la[j + 1] - la[i]) < 0.018 and abs(lo[j + 1] - lo[i]) < 0.02 and t[j + 1] - t[j] < np.timedelta64(24, "h"):
                j += 1
            if t[j] - t[i] >= np.timedelta64(8, "h") and j + 1 < n and np.mean(status[i:j + 1] == 5) > 0.5 and in_reach(la[i], lo[i]):
                late = np.searchsorted(t, t[j] + np.timedelta64(48, "h"), "right")
                before, after = pd.Series(depth[max(0, i - 6):i + 1]).to_numpy(float)[-1], depth[j:late][-1]
                out.append((ship, t[i], t[j], np.median(la[i:j + 1]), np.median(lo[i:j + 1]), *sizes[ship], after - before))
            i = j + 1
    return pd.DataFrame(out, columns=["ship", "a", "b", "lat", "lon", "length", "width", "change"])


def directions(s: pd.DataFrame) -> np.ndarray:
    """1 loaded, -1 unloaded, 0 unknown."""
    v = learned()
    la, lo = np.radians(s.lat.to_numpy(float)), np.radians(s.lon.to_numpy(float))
    near = 6371 * np.hypot(la[:, None] - v["lat"][None], (lo[:, None] - v["lon"][None]) * np.cos(la[:, None])) <= 3
    near &= s.ship.to_numpy()[:, None] != v["ship"][None]
    votes = near.sum(1)
    share = (near & v["up"][None]).sum(1) / np.maximum(votes, 1)
    own, by_place = s.change.to_numpy(float), np.where(votes < 3, 0, np.where(share >= 0.8, 1, np.where(share <= 0.2, -1, 0)))
    return np.where(np.abs(own) >= 2, np.sign(np.nan_to_num(own)), by_place).astype(int)


def _class(width: float) -> str:
    return "Aframax" if width <= 45 else "Suezmax" if width <= 52 else "VLCC"


def eia_week(t: datetime) -> date:
    """The Friday of the EIA week (Friday 7 in the morning to Friday 7 in the morning, New York) in which a cargo is counted."""
    ny = t.replace(tzinfo=timezone.utc).astimezone(NY).replace(tzinfo=None) - timedelta(hours=7)
    return ny.date() + timedelta(days=(4 - ny.weekday()) % 7 or 7)


def weekly(s: pd.DataFrame) -> dict[date, tuple[float, float, int]]:
    """{week: (thousand barrels a day unloaded, loaded, number of cargoes)}"""
    if s.empty:
        return {}
    own = s.change.abs() * s.length * s.width * 0.9 * 1.025 * 7.33 / 1000
    s = s.assign(dir=directions(s), bbl=own.where(s.change.abs() >= 2))
    s = s[s.dir != 0].sort_values(["ship", "a"])
    s["bbl"] = [x if x == x else learned()["middle"][_class(w)][str(d)] for x, w, d in zip(s.bbl, s.width, s.dir)]
    g = s.groupby("ship")
    s["cargo"] = (~((g.dir.shift() == s.dir) & ((s.a - g.b.shift()) < pd.Timedelta(days=5)))).cumsum()
    out: dict[date, list[float]] = {}
    for _, c in s.groupby("cargo"):
        w = out.setdefault(eia_week(c.b.iloc[-1].to_pydatetime()), [0.0, 0.0, 0])
        w[0 if c.dir.iloc[0] < 0 else 1] += float(c.bbl.max()) / 7
        w[2] += 1
    return {k: (v[0], v[1], int(v[2])) for k, v in out.items()}
