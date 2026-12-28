"""Tracker screen backend: turn a tanker's position history into port calls (stops) and voyage legs.

A stop at sea (no known port) is reported but never splits a voyage: legs run from one named port to the next.
"""
from __future__ import annotations

import math
import statistics
from bisect import bisect_right
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Optional

import aiosqlite

from ..db import Database, _dt, _iso
from ..models import CargoEstimate, Position, read_cap, utcnow

SLOW_KN, SLOW_MOORED_KN = 1.0, 2.0  # the second applies when the ship reports at anchor (1) or moored (5)
_AT_REST = (1, 5)
MIN_STOP_H = 6.0
MERGE_GAP_H = 12.0
SAME_PLACE_NM = 10.0
SPIKE_H, SPIKE_NM = 1.0, 3.0  # a burst of speed this short and this near does not end a stop
JITTER_NM = 0.5  # movement below this is not added to a leg's distance until it builds up
MIN_LEG_NM = 1.0  # an open-ended leg needs at least this much movement
MAX_ROWS = 20_000  # rows read per vessel; denser tracks are thinned evenly in time
MAX_POINTS = 1500
CARGO_MAX_AGE_H = 72.0
_HOUR_MS = 3_600_000
_MAX_HOURS = 24 * 366 * 10

PortOf = Callable[[float, float], Any]


# ---- geometry and cleaning ----
def distance_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance; correct across the antimeridian."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * 3440.065 * math.asin(min(1.0, math.sqrt(a)))


def _nm(a: Position, b: Position) -> float:
    return distance_nm(a.lat, a.lon, b.lat, b.lon)


def _ms(ts: datetime) -> int:
    return round((ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)).timestamp() * 1000)


def _hours(a: Position, b: Position) -> float:
    return (_ms(b.ts) - _ms(a.ts)) / _HOUR_MS


def _speed(p: Position) -> float | None:
    """Reported speed, or None for the AIS 'not available' value (102.3)."""
    return p.sog_kn if 0 <= p.sog_kn < 102.2 else None


def _clean(points: Iterable[Position]) -> list[Position]:
    """Sort, keep the last row per timestamp, drop impossible coordinates and lone position glitches."""
    by_ts = {_ms(p.ts): p for p in points if -90 <= p.lat <= 90 and -180 <= p.lon <= 180}
    pts = [by_ts[t] for t in sorted(by_ts)]

    def jump(a: Position, b: Position) -> bool:
        d = _nm(a, b)
        return d > 5 and d > 50 * _hours(a, b)

    out: list[Position] = []
    for i, p in enumerate(pts):
        if out and i + 1 < len(pts) and jump(out[-1], p) and jump(p, pts[i + 1]) and not jump(out[-1], pts[i + 1]):
            continue
        out.append(p)
    return out


# ---- stops ----
def _slow(p: Position) -> bool:
    sog, at_rest = _speed(p), p.nav_status in _AT_REST
    if sog is None:
        return at_rest
    return sog < (SLOW_MOORED_KN if at_rest else SLOW_KN)


def _stayed(a: Position, b: Position) -> bool:
    """Could the ship have stayed put between these two slow points? Allows drift, but not a trip."""
    return _nm(a, b) <= max(1.0, min(SAME_PLACE_NM, SLOW_MOORED_KN * _hours(a, b)))


def _is_spike(pts: list[Position], last_slow: int, end: int) -> bool:
    """Are the fast points strictly between last_slow and end only a brief blip at the same place?"""
    fast = pts[last_slow + 1:end]
    return not fast or (_hours(fast[0], fast[-1]) <= SPIKE_H
                        and all(_nm(pts[last_slow], p) <= SPIKE_NM for p in fast))


def _port_lookup(port_of: PortOf | None) -> Callable[[Position], Optional[str]]:
    if port_of is None:
        try:
            from .regions import port_of
        except ImportError:
            return lambda p: None

    def lookup(p: Position) -> str | None:
        found = port_of(p.lat, p.lon)
        return (found[0] if isinstance(found, tuple) and found else found) or None
    return lookup


def _describe(pts: list[Position], slow: list[int], ports: dict[int, str | None]) -> dict[str, Any]:
    """Port and centre of a stop. The port needs a fifth of the points, so grazing a port edge is not a call."""
    port, n = Counter(ports[i] for i in slow if ports[i]).most_common(1)[0] if any(ports[i] for i in slow) else (None, 0)
    ref = pts[slow[0]].lon
    lon = ref + statistics.median((pts[i].lon - ref + 180) % 360 - 180 for i in slow)
    return {"port": port if n * 5 >= len(slow) else None, "slow": slow,
            "lat": statistics.median(pts[i].lat for i in slow), "lon": (lon + 180) % 360 - 180}


def _find_stops(pts: list[Position], port: Callable[[Position], Optional[str]]) -> list[dict[str, Any]]:
    ports = {i: port(p) for i, p in enumerate(pts) if _slow(p)}
    runs: list[list[int]] = []
    named: str | None = None  # last named port seen in the current run
    for i, here in ports.items():
        last = runs[-1][-1] if runs else None
        if (last is not None and not (named and here and named != here)
                and _stayed(pts[last], pts[i]) and _is_spike(pts, last, i)):
            runs[-1].append(i)
            named = here or named
        else:
            runs.append([i])
            named = here
    stops: list[dict[str, Any]] = []
    for run in runs:
        a, b = pts[run[0]], pts[run[-1]]
        # Feeds without speed report 0 kn, so also check that the ship did not actually travel.
        if _hours(a, b) < MIN_STOP_H or _nm(a, b) > SLOW_MOORED_KN * _hours(a, b):
            continue
        stop = _describe(pts, run, ports)
        prev = stops[-1] if stops else None
        if (prev and prev["port"] == stop["port"] and _hours(pts[prev["slow"][-1]], a) < MERGE_GAP_H
                and (stop["port"] or distance_nm(prev["lat"], prev["lon"], stop["lat"], stop["lon"]) <= SAME_PLACE_NM)):
            merged = _describe(pts, prev["slow"] + run, ports)
            stops[-1] = {**merged, "port": stop["port"]}
        else:
            stops.append(stop)
    return stops


# ---- legs ----
def _distance(track: list[Position]) -> float:
    total, anchor = 0.0, track[0]
    for p in track[1:]:
        step = _nm(anchor, p)
        if step >= JITTER_NM:
            total, anchor = total + step, p
    return total + (_nm(anchor, track[-1]) if total else 0.0)


def _known(cargo: Iterable[CargoEstimate]) -> list[CargoEstimate]:
    return sorted((c for c in cargo if c.state != "unknown"), key=lambda c: _ms(c.ts))


def _cargo_between(cargo: list[CargoEstimate], start: int, end: int) -> tuple[float | None, str]:
    during = [c for c in cargo if start <= _ms(c.ts) <= end]
    if not during:
        return None, "unknown"
    counts = Counter(c.state for c in during)
    top = max(counts.values())
    state = next(c.state for c in reversed(during) if counts[c.state] == top)  # a tie goes to the newest
    return round(statistics.median(c.cargo_bbl for c in during), 1), state


def detect_legs(points: list[Position], cargo: Iterable[CargoEstimate] = (), port_of: PortOf | None = None) -> dict:
    """Port calls and voyage legs from one vessel's positions, in any order."""
    pts, known = _clean(points), _known(cargo)
    stops = _find_stops(pts, _port_lookup(port_of))
    out: dict[str, list[dict[str, Any]]] = {"stops": [], "legs": []}
    for s in stops:
        s["first"], s["last"] = s["slow"][0], s["slow"][-1]
        s["ended"] = not _is_spike(pts, s["last"], len(pts))  # a blip at the very end is not a departure
        out["stops"].append({"port": s["port"], "arrived": _ms(pts[s["first"]].ts),
                             "departed": _ms(pts[s["last"]].ts) if s["ended"] else None,
                             "lat": round(s["lat"], 5), "lon": round(s["lon"], 5)})
    calls = [s for s in stops if s["port"]]
    for a, b in zip([None, *calls], [*calls, None]):
        if not pts or (a and not b and not a["ended"]):
            continue
        i, j = a["last"] if a else 0, b["first"] if b else len(pts) - 1
        # While stopped at sea only the net drift counts, so skip the points in the middle of such a stop.
        idle = {k for s in stops if not s["port"] for k in range(s["first"] + 1, s["last"])}
        track = [pts[k] for k in range(i, j + 1) if k not in idle]
        nm = _distance(track)
        if not a and nm < MIN_LEG_NM:
            continue
        start, end = _ms(pts[i].ts), _ms(pts[j].ts)
        bbl, state = _cargo_between(known, start, end)
        out["legs"].append({
            "from": a["port"] if a else None, "to": b["port"] if b else None,
            "departed": start if a else None, "arrived": end if b else None, "distance_nm": round(nm, 1),
            "avg_speed_kn": round(nm / ((end - start) / _HOUR_MS), 2) if end > start else None,
            "cargo_bbl": bbl, "state": state})
    return out


# ---- payload ----
async def _rows(db: Database, table: str, mmsi: int, since: str, extra: str = "") -> list[aiosqlite.Row]:
    """Rows since a time and never after the (replay) clock (``ts <= read_cap()``, docs/REPLAY.md), unordered.
    Above MAX_ROWS keep the newest row per time slot, plus the very first row."""
    where = f"FROM {table} WHERE mmsi=? AND ts>=? AND ts<=? {extra}"
    args = (mmsi, since, _iso(read_cap()))
    cur = await db.conn.execute(f"SELECT COUNT(*) AS n, MIN(ts) AS a, MAX(ts) AS b {where}", args)
    span = await cur.fetchone()
    if span["n"] <= MAX_ROWS:
        cur = await db.conn.execute(f"SELECT * {where}", args)
        return list(await cur.fetchall())
    width = math.ceil(((_dt(span["b"]) - _dt(span["a"])).total_seconds() + 1) / (MAX_ROWS - 2))
    cur = await db.conn.execute(
        f"""SELECT * FROM {table} WHERE id IN (
              SELECT id FROM (SELECT id, MAX(ts) {where} GROUP BY CAST(strftime('%s', ts) AS INTEGER) / {width})
              UNION SELECT id FROM (SELECT id, MIN(ts) {where}))""", args + args)
    return list(await cur.fetchall())


def _row_cargo(r: aiosqlite.Row) -> CargoEstimate:
    d = dict(r)
    d.pop("id", None)
    return CargoEstimate(**{**d, "ts": _dt(d["ts"])})


def _downsample(items: list, limit: int = MAX_POINTS) -> list:
    """At most `limit` evenly spaced items, always with the first and last."""
    n = len(items)
    return items if n <= limit else [items[i * (n - 1) // (limit - 1)] for i in range(limit)]


async def legs_payload(db: Database, mmsi: int, hours: float = 24 * 30) -> dict | None:
    """Everything the Tracker screen needs for one vessel, or None if we have never seen it."""
    vessel = await db.get_vessel(mmsi)
    if vessel is None:
        cur = await db.conn.execute("SELECT 1 FROM positions WHERE mmsi=? LIMIT 1", (mmsi,))
        if await cur.fetchone() is None:
            return None
    since = utcnow() - timedelta(hours=min(hours, _MAX_HOURS))
    points = _clean(Database._row_pos(r) for r in await _rows(db, "positions", mmsi, _iso(since)))
    rows = await _rows(db, "cargo", mmsi, _iso(since - timedelta(hours=CARGO_MAX_AGE_H)), "AND state<>'unknown'")
    cargo = _known(_row_cargo(r) for r in rows)
    times = [_ms(c.ts) for c in cargo]

    def laden(t: int) -> float | None:
        i = bisect_right(times, t) - 1
        return cargo[i].laden_fraction if i >= 0 and t - times[i] <= CARGO_MAX_AGE_H * _HOUR_MS else None

    return {
        "mmsi": mmsi, "name": vessel.name if vessel else "",
        "vessel_class": vessel.vessel_class.value if vessel else "UNKNOWN", "hours": hours,
        **detect_legs(points, cargo),
        "points": [{"t": _ms(p.ts), "lat": p.lat, "lon": p.lon, "sog_kn": _speed(p), "draught_m": p.draught_m,
                    "laden_fraction": laden(_ms(p.ts))} for p in _downsample(points)]}
