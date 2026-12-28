"""Fleet aggregation: laden tonnage by region, floating storage, loadings/discharges.

One pass over the latest positions (≤ 48 h old) joined with the latest cargo estimate per
vessel, bucketed by :func:`regions.region_of`.  Everything is dict lookups; the only extra
database work is

* one aggregate query over the ``cargo`` table for the last 24 h (first/last estimate per
  vessel) to detect draught changes → loadings / discharges, and
* bounded ``db.track`` scans (``MAX_TRACK_SCANS`` per run) for *new* floating-storage
  candidates; the first-seen-stationary timestamp is memoised in ``kv`` under
  ``floating:<mmsi>`` so a vessel is scanned once, not on every run.

Definitions
-----------
* ``laden_vessels``       — vessels whose latest cargo state is ``laden``.
* ``laden_tonnes / bbl``  — cargo on board of ``laden`` + ``partial`` vessels (supply on water).
* ``floating_storage_bbl``— cargo of laden vessels that have been stationary (SOG < 1 kn) for
  ≥ ``FLOATING_MIN_DAYS`` days outside any port box.
* ``loadings_bbl_per_day``— sum of cargo increases over the last 24 h where the vessel sits in an
  export port box (or, failing that, an export region); discharges likewise for decreases in
  import ports/regions.
* ``avg_laden_speed_kn``  — mean SOG of laden vessels that are underway (SOG ≥ 3 kn).

A synthetic ``GLOBAL`` row sums every vessel regardless of region.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from ..db import replay_filter_for
from ..models import CargoEstimate, Position, RegionStats, read_cap, utcnow
from .regions import (EXPORT_REGIONS, IMPORT_REGIONS, REGIONS, port_of, port_role, region_of)

log = logging.getLogger("tankerwatch.fleet")

GLOBAL = "GLOBAL"
FLOATING_MIN_DAYS = 7.0
FLOATING_SOG_KN = 1.0
UNDERWAY_SOG_KN = 3.0
MIN_DRAUGHT_DELTA_M = 0.3         # smaller changes are trim/typo noise
MAX_TRACK_SCANS = 40              # cap per run on db.track() calls for new floating candidates
TRACK_SCAN_ROWS = 4000            # newest rows of the 10-day window to inspect per candidate
POSITION_MAX_AGE_HOURS = 48.0
EVENT_WINDOW_HOURS = 24.0
FLOATING_KV_PREFIX = "floating:"
#: A run of moving samples only breaks a stationary spell when it is sustained: at least this many
#: consecutive samples with SOG >= FLOATING_SOG_KN, or spanning at least MOVING_MIN_MINUTES.  A single
#: GPS/yaw blip of 1-1.5 kn while swinging at anchor does not reset the floating-storage clock.
MOVING_MIN_SAMPLES = 3
MOVING_MIN_MINUTES = 30.0
SUMMARY_WINDOW_HOURS = 25.0       # GLOBAL history fetched for the 24 h deltas (by time, not by row count)


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _dt(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


class _Acc:
    """Mutable accumulator for one region."""
    __slots__ = ("vessels", "laden_vessels", "laden_tonnes", "laden_bbl", "floating_bbl", "loadings", "discharges",
                 "speed_sum", "speed_n")

    def __init__(self) -> None:
        self.vessels = 0
        self.laden_vessels = 0
        self.laden_tonnes = 0.0
        self.laden_bbl = 0.0
        self.floating_bbl = 0.0
        self.loadings = 0.0
        self.discharges = 0.0
        self.speed_sum = 0.0
        self.speed_n = 0

    def to_stats(self, region: str, ts: datetime) -> RegionStats:
        return RegionStats(
            region=region, ts=ts, vessels=self.vessels, laden_vessels=self.laden_vessels,
            laden_tonnes=round(self.laden_tonnes, 1), laden_bbl=round(self.laden_bbl, 1),
            floating_storage_bbl=round(self.floating_bbl, 1), loadings_bbl_per_day=round(self.loadings, 1),
            discharges_bbl_per_day=round(self.discharges, 1),
            avg_laden_speed_kn=round(self.speed_sum / self.speed_n, 2) if self.speed_n else None,
        )


# --------------------------------------------------------------------------------------
# Floating storage
# --------------------------------------------------------------------------------------
def stationary_since(track: list[Position], sog_limit: float = FLOATING_SOG_KN,
                     min_moving_samples: int = MOVING_MIN_SAMPLES,
                     min_moving_minutes: float = MOVING_MIN_MINUTES) -> datetime | None:
    """Timestamp where the trailing stationary spell (SOG < ``sog_limit``) begins, or None if the vessel
    is moving.

    Walking back from the newest sample, a *sustained* run of moving samples (>= ``min_moving_samples``
    consecutive, or spanning >= ``min_moving_minutes``) ends the spell; shorter runs are treated as
    noise and skipped.  If the newest samples themselves form a sustained moving run → None.
    """
    since: datetime | None = None
    moving_run: list[Position] = []     # consecutive moving samples, newest first
    for p in reversed(track):           # track is oldest → newest
        moving = p.sog_kn is None or p.sog_kn >= sog_limit
        if moving:
            moving_run.append(p)
            span_min = (moving_run[0].ts - p.ts).total_seconds() / 60.0
            if len(moving_run) >= min_moving_samples or span_min >= min_moving_minutes:
                break
            continue
        moving_run = []
        since = p.ts
    return since


def _replay_id() -> str | None:
    """Id of the running blind replay, else None."""
    from .. import replay
    return replay.current_id()


async def _load_floating_kv(db: Any) -> dict[int, datetime]:
    cur = await db.conn.execute("SELECT key, value FROM kv WHERE key LIKE ?", (FLOATING_KV_PREFIX + "%",))
    out: dict[int, datetime] = {}
    for r in await cur.fetchall():
        try:
            mmsi = int(str(r["key"])[len(FLOATING_KV_PREFIX):])
        except ValueError:
            continue
        ts = _dt(r["value"])
        if ts is not None:
            out[mmsi] = ts
    return out


async def _forget_floating(db: Any, mmsi: int) -> None:
    await db.conn.execute("DELETE FROM kv WHERE key=?", (f"{FLOATING_KV_PREFIX}{mmsi}",))
    await db.conn.commit()


async def floating_storage(db: Any, positions: list[Position], cargo: dict[int, CargoEstimate], now: datetime,
                           max_scans: int = MAX_TRACK_SCANS) -> dict[int, datetime]:
    """Return {mmsi: stationary_since} for laden vessels that have been still ≥ 7 days outside ports.

    Side effects: memoises first-seen-stationary timestamps in kv (``floating:<mmsi>``) and
    forgets vessels that have started moving again.
    """
    shared = _replay_id() is None        # a replay must neither read nor rewrite the live memos
    known = await _load_floating_kv(db) if shared else {}
    candidates: list[Position] = []
    for p in positions:
        est = cargo.get(p.mmsi)
        if est is None or est.state != "laden":
            continue
        if p.sog_kn is None or p.sog_kn >= FLOATING_SOG_KN:
            continue
        if port_of(p.lat, p.lon) is not None:
            continue
        candidates.append(p)
    cand_set = {p.mmsi for p in candidates}

    # Vessels we were tracking that are no longer still/laden/outside port: drop the memo.
    for mmsi in list(known):
        if mmsi not in cand_set:
            await _forget_floating(db, mmsi)
            del known[mmsi]

    async def _scan(p: Position) -> datetime | None:
        try:
            # newest=True: a vessel that steamed within the window can have >> 4000 fixes; the tail
            # (where the stationary spell lives) must never be cut off by the row cap.
            track = await db.track(p.mmsi, hours=24 * (FLOATING_MIN_DAYS + 3), limit=TRACK_SCAN_ROWS, newest=True)
        except Exception:  # noqa: BLE001
            log.debug("track scan failed for %s", p.mmsi, exc_info=True)
            return None
        return stationary_since(track) if track else p.ts

    scans = 0
    for p in candidates:
        if p.mmsi in known:
            continue
        if shared and scans >= max_scans:      # a replay has no memos to pick the rest up from
            break                       # pick up the rest on the next run
        scans += 1
        since = await _scan(p)
        if since is None:
            continue
        known[p.mmsi] = since
        if shared:
            await db.set_kv(f"{FLOATING_KV_PREFIX}{p.mmsi}", _iso(since))

    min_age = timedelta(days=FLOATING_MIN_DAYS)
    # Spare budget: re-check memoised vessels that do not qualify yet (closest to 7 days first). A memo
    # written off a movement blip can only move *earlier* here, never later.
    pending = sorted((m for m, ts in known.items() if shared and (now - ts) < min_age), key=lambda m: known[m])
    by_mmsi = {p.mmsi: p for p in candidates}
    for mmsi in pending:
        if scans >= max_scans:
            break
        p = by_mmsi.get(mmsi)
        if p is None:
            continue
        scans += 1
        since = await _scan(p)
        if since is not None and since < known[mmsi]:
            known[mmsi] = since
            await db.set_kv(f"{FLOATING_KV_PREFIX}{mmsi}", _iso(since))
    return {m: ts for m, ts in known.items() if (now - ts) >= min_age}


# --------------------------------------------------------------------------------------
# Loadings / discharges
# --------------------------------------------------------------------------------------
async def cargo_deltas(db: Any, since: datetime, until: datetime | None = None) -> dict[int, tuple[float, float, float]]:
    """{mmsi: (draught_delta_m, cargo_bbl_delta, cargo_tonnes_delta)} between the first and last
    draught-based estimate stored since ``since`` and no later than ``until`` (default and upper limit: the replay
    clock, ``read_cap()``; without it a replay counted every loading up to the present day).
    One aggregate query, no per-vessel work. Reads the stored
    history plus, inside a replay, that replay's own estimates (``db.replay_filter``), never another replay's."""
    part, pp = replay_filter_for(db, "replay_id", "cargo")
    end = min(until or read_cap(), read_cap())
    cur = await db.conn.execute(
        f"""SELECT c.mmsi, c.id, c.draught_m, c.cargo_bbl, c.cargo_tonnes
             FROM cargo c
             JOIN (SELECT mmsi, MIN(id) AS lo, MAX(id) AS hi FROM cargo WHERE ts>=? AND ts<=? AND draught_m IS NOT NULL AND {part}
                   GROUP BY mmsi) m
               ON c.mmsi=m.mmsi AND (c.id=m.lo OR c.id=m.hi)
            WHERE m.lo <> m.hi
            ORDER BY c.mmsi, c.id""",
        (_iso(since), _iso(end), *pp))
    rows = await cur.fetchall()
    out: dict[int, tuple[float, float, float]] = {}
    first: dict[int, tuple[float, float, float]] = {}
    for r in rows:
        mmsi = int(r["mmsi"])
        vals = (float(r["draught_m"] or 0.0), float(r["cargo_bbl"] or 0.0), float(r["cargo_tonnes"] or 0.0))
        if mmsi not in first:
            first[mmsi] = vals
        else:
            f = first[mmsi]
            out[mmsi] = (vals[0] - f[0], vals[1] - f[1], vals[2] - f[2])
    return out


def classify_event(delta_draught_m: float, lat: float, lon: float, region: str | None) -> str | None:
    """'loading' / 'discharge' / None for a draught change at a location."""
    if abs(delta_draught_m) < MIN_DRAUGHT_DELTA_M:
        return None
    role = port_role(port_of(lat, lon))
    if delta_draught_m > 0:
        if role in ("export", "both") or (role is None and region in EXPORT_REGIONS):
            return "loading"
        return None
    if role in ("import", "both") or (role is None and region in IMPORT_REGIONS):
        return "discharge"
    return None


# --------------------------------------------------------------------------------------
# Main entry points
# --------------------------------------------------------------------------------------
async def compute_region_stats(db: Any, now: datetime | None = None) -> list[RegionStats]:
    """Aggregate the fleet into per-region :class:`RegionStats` (+ GLOBAL), store and return them."""
    now = now or utcnow()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    positions: list[Position] = await db.latest_positions(POSITION_MAX_AGE_HOURS)
    if not positions:
        # Nothing tracked yet (fresh install, feeds still connecting): do not store an all-zero snapshot,
        # it would read as a collapse in supply on water in the signal's 7-day change.
        log.debug("region stats skipped: no recent positions")
        return []
    cargo: dict[int, CargoEstimate] = await db.latest_cargo()
    floating = await floating_storage(db, positions, cargo, now)
    deltas = await cargo_deltas(db, now - timedelta(hours=EVENT_WINDOW_HOURS), now)

    accs: dict[str, _Acc] = {name: _Acc() for name in REGIONS}
    glob = _Acc()
    unassigned = 0
    for p in positions:
        region = region_of(p.lat, p.lon)
        acc = accs.get(region) if region else None
        if acc is None:
            unassigned += 1
        targets = (acc, glob) if acc is not None else (glob,)
        est = cargo.get(p.mmsi)
        state = est.state if est else "unknown"
        tonnes = est.cargo_tonnes if est and state in ("laden", "partial") else 0.0
        bbl = est.cargo_bbl if est and state in ("laden", "partial") else 0.0
        is_laden = state == "laden"
        underway = p.sog_kn is not None and p.sog_kn >= UNDERWAY_SOG_KN
        float_bbl = est.cargo_bbl if (est and p.mmsi in floating) else 0.0
        delta = deltas.get(p.mmsi)
        event = classify_event(delta[0], p.lat, p.lon, region) if delta else None
        event_bbl = abs(delta[1]) if delta else 0.0

        for a in targets:
            a.vessels += 1
            a.laden_tonnes += tonnes
            a.laden_bbl += bbl
            if is_laden:
                a.laden_vessels += 1
                if underway:
                    a.speed_sum += p.sog_kn
                    a.speed_n += 1
            a.floating_bbl += float_bbl
            if event == "loading":
                a.loadings += event_bbl
            elif event == "discharge":
                a.discharges += event_bbl

    rows = [acc.to_stats(name, now) for name, acc in accs.items()]
    rows.append(glob.to_stats(GLOBAL, now))
    try:
        await db.add_region_stats(rows)
    except Exception:  # noqa: BLE001
        log.exception("failed to store region stats")
    log.debug("region stats: %d vessels, %d regions, %d unassigned, %d floating", len(positions), len(accs),
              unassigned, len(floating))
    return rows


def _latest_per_region(rows: list[RegionStats]) -> dict[str, RegionStats]:
    latest: dict[str, RegionStats] = {}
    for r in rows:                      # oldest → newest, so later rows overwrite
        cur = latest.get(r.region)
        if cur is None or r.ts >= cur.ts:
            latest[r.region] = r
    return latest


async def fleet_summary(db: Any) -> dict[str, Any]:
    """Dashboard tiles: the latest GLOBAL row plus a per-region table and 24 h change figures.

    The latest per-region rows come from the two most recent runs; the 24 h deltas use the GLOBAL
    history fetched *by time* (``SUMMARY_WINDOW_HOURS``), so they work at any scheduler cadence
    (10 min live, 6 simulated hours in simulation) instead of depending on a row count.
    """
    rows = await db.region_stats(limit=(len(REGIONS) + 1) * 2)
    if not rows:
        rows = await compute_region_stats(db)
    latest = _latest_per_region(rows)
    g = latest.get(GLOBAL) or RegionStats(region=GLOBAL, ts=utcnow())

    # 24 h-ago GLOBAL row for deltas (closest row at or before now-24h).
    cutoff = g.ts - timedelta(hours=24)
    try:
        history: list[RegionStats] = await db.region_stats(region=GLOBAL, limit=100_000,
                                                           since=g.ts - timedelta(hours=SUMMARY_WINDOW_HOURS))
    except TypeError:  # older Database without the ``since`` parameter
        history = [r for r in await db.region_stats(region=GLOBAL, limit=5000)
                   if r.ts >= g.ts - timedelta(hours=SUMMARY_WINDOW_HOURS)]
    prev: RegionStats | None = None
    for r in history:
        if r.ts <= cutoff:
            prev = r
    regions_out = []
    for name in list(REGIONS) + [GLOBAL]:
        r = latest.get(name)
        if r is None:
            continue
        d = r.model_dump()
        d["is_export"] = name in EXPORT_REGIONS
        d["is_import"] = name in IMPORT_REGIONS
        regions_out.append(d)
    busiest = max((r for r in latest.values() if r.region != GLOBAL), key=lambda r: r.laden_bbl, default=None)
    return {
        "ts": g.ts,
        "vessels": g.vessels,
        "laden_vessels": g.laden_vessels,
        "laden_tonnes": g.laden_tonnes,
        "laden_bbl": g.laden_bbl,
        "laden_bbl_change_24h": round(g.laden_bbl - prev.laden_bbl, 1) if prev else None,
        "floating_storage_bbl": g.floating_storage_bbl,
        "floating_storage_change_24h": round(g.floating_storage_bbl - prev.floating_storage_bbl, 1) if prev else None,
        "loadings_bbl_per_day": g.loadings_bbl_per_day,
        "discharges_bbl_per_day": g.discharges_bbl_per_day,
        "net_flow_bbl_per_day": round(g.loadings_bbl_per_day - g.discharges_bbl_per_day, 1),
        "avg_laden_speed_kn": g.avg_laden_speed_kn,
        "busiest_region": busiest.region if busiest else None,
        "regions": regions_out,
        "history_points": len(history),
    }


__all__ = ["compute_region_stats", "fleet_summary", "floating_storage", "cargo_deltas", "classify_event",
           "stationary_since", "GLOBAL", "FLOATING_MIN_DAYS", "MOVING_MIN_SAMPLES", "MOVING_MIN_MINUTES"]
