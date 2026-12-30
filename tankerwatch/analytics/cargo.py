"""Cargo estimation: draught + speed -> laden fraction, tonnes, barrels, confidence.

Physics (see SPEC.md "Physics / method")
-----------------------------------------
A tanker floats deeper the more it carries.  Displacement is

    Δ(T) = Cb · L · B · T · ρ          (ρ seawater = 1.025 t/m³, Cb 0.80–0.86 for tankers)

and the cargo on board is the extra displacement above the ballast condition, scaled so that
the summer (design) draught corresponds to ~97 % of deadweight being cargo (the rest is fuel,
water and stores).  Because Δ is linear in T for a wall-sided hull, that reduces to

    laden_fraction = clamp((T_obs − T_ballast) / (T_design − T_ballast), 0, 1)
    cargo_tonnes   = laden_fraction · cargo_share · DWT
    cargo_bbl      = cargo_tonnes · bbl_per_tonne          (7.33 bbl/t default, API-gravity dependent)

with T_ballast ≈ 0.42 · T_design for crude tankers.

AIS draught is typed in by the crew and is frequently stale, so the estimate carries a
confidence that decays with the age of the last draught change and drops when the vessel's
dimensions had to be guessed from its class.  Speed is a weak secondary cue: laden crude
tankers steam ~11.5–12.5 kn, ballast ~12.5–14 kn.  A logistic prior on speed gives a laden
probability that is used alone when draught is missing (``method='speed'``) and blended in as
a Bayesian prior when draught is present but uncertain (``method='fused'``).

Methods
-------
* ``draught`` — draught known, vessel stopped/slow (speed carries no information).
* ``fused``   — draught known and vessel underway; speed prior weighted by draught uncertainty.
* ``speed``   — no draught at all; speed prior only, confidence capped at 0.35.
* ``none``    — nothing to go on.

State: ``laden`` if fraction ≥ 0.75, ``ballast`` if ≤ 0.35, ``partial`` between, and
``unknown`` whenever confidence < 0.2.
"""
from __future__ import annotations

import asyncio
import logging
import math
from datetime import datetime, timedelta
from typing import Any, Optional

from ..bus import bus
from ..config import settings
from ..models import CargoEstimate, CargoState, Position, VesselClass, VesselStatic, utcnow

try:  # the replay engine marks the history it re-publishes (optional module: the engine works without it)
    from ..replay import current_id as _replay_current_id, is_replayed as _is_replayed
except Exception:  # noqa: BLE001 - pragma: no cover
    def _is_replayed(obj: Any) -> bool:  # type: ignore[misc]
        return False

    def _replay_current_id() -> str | None:  # type: ignore[misc]
        return None

log = logging.getLogger("tankerwatch.cargo")

# --------------------------------------------------------------------------------------
# Vessel class defaults (mirror of SPEC.md).  ingest/vessel_specs.py is the authoritative
# table when it exists; it is built in parallel, so we fall back to this copy.
# --------------------------------------------------------------------------------------
# ``ballast_draught_ratio`` = T_ballast / T_design: crude carriers ~0.42, product tankers sit a touch deeper
# (0.44–0.46).  vessel_specs.CLASS_TABLE overrides these when it loads.
_LOCAL_CLASS_TABLE: dict[VesselClass, dict[str, float]] = {
    VesselClass.VLCC:    {"length_m": 330.0, "beam_m": 60.0, "design_draught_m": 22.0, "dwt_t": 300_000.0, "cb": 0.84, "ballast_draught_ratio": 0.42},
    VesselClass.SUEZMAX: {"length_m": 274.0, "beam_m": 48.0, "design_draught_m": 17.0, "dwt_t": 157_000.0, "cb": 0.83, "ballast_draught_ratio": 0.42},
    VesselClass.AFRAMAX: {"length_m": 245.0, "beam_m": 42.0, "design_draught_m": 14.5, "dwt_t": 110_000.0, "cb": 0.82, "ballast_draught_ratio": 0.42},
    VesselClass.LR2:     {"length_m": 245.0, "beam_m": 42.0, "design_draught_m": 14.5, "dwt_t": 110_000.0, "cb": 0.82, "ballast_draught_ratio": 0.45},
    VesselClass.PANAMAX: {"length_m": 228.0, "beam_m": 32.0, "design_draught_m": 13.0, "dwt_t": 75_000.0, "cb": 0.82, "ballast_draught_ratio": 0.44},
    VesselClass.LR1:     {"length_m": 228.0, "beam_m": 32.0, "design_draught_m": 13.0, "dwt_t": 75_000.0, "cb": 0.82, "ballast_draught_ratio": 0.45},
    VesselClass.MR:      {"length_m": 183.0, "beam_m": 32.0, "design_draught_m": 12.0, "dwt_t": 50_000.0, "cb": 0.81, "ballast_draught_ratio": 0.46},
    VesselClass.HANDY:   {"length_m": 150.0, "beam_m": 27.0, "design_draught_m": 10.0, "dwt_t": 35_000.0, "cb": 0.80, "ballast_draught_ratio": 0.46},
    # A fleet-weighted "typical crude tanker" used when we know nothing: Aframax-ish.
    VesselClass.UNKNOWN: {"length_m": 245.0, "beam_m": 42.0, "design_draught_m": 14.5, "dwt_t": 110_000.0, "cb": 0.82, "ballast_draught_ratio": 0.42},
}

try:  # prefer the shared table when the specs module exists
    from ..ingest import vessel_specs as _specs  # type: ignore

    CLASS_TABLE: dict[VesselClass, dict[str, float]] = dict(_LOCAL_CLASS_TABLE)
    for _k, _v in getattr(_specs, "CLASS_TABLE", {}).items():
        try:
            _key = _k if isinstance(_k, VesselClass) else VesselClass(str(_k))
        except ValueError:
            continue
        merged = dict(_LOCAL_CLASS_TABLE.get(_key, _LOCAL_CLASS_TABLE[VesselClass.UNKNOWN]))
        merged.update({kk: float(vv) for kk, vv in dict(_v).items() if vv is not None and kk in merged})
        CLASS_TABLE[_key] = merged
    _ext_infer_class = getattr(_specs, "infer_class", None)
except Exception:  # noqa: BLE001 - module missing or broken: use the local copy
    CLASS_TABLE = dict(_LOCAL_CLASS_TABLE)
    _ext_infer_class = None

SEAWATER_DENSITY_DEFAULT = 1.025
BBL_PER_TONNE_DEFAULT = 7.33

# Speed prior (knots).  Midpoint between laden (~12) and ballast (~13.5) cruising speeds.
SPEED_MIDPOINT_KN = 12.75
SPEED_SCALE_KN = 0.6
SPEED_INFORMATIVE_KN = 3.0      # below this the vessel is manoeuvring/at anchor: speed says nothing
SPEED_MAX_CONFIDENCE = 0.35

LADEN_THRESHOLD = 0.75
BALLAST_THRESHOLD = 0.35
UNKNOWN_CONFIDENCE = 0.2
#: Confidence multiplier of a draught at/after ``stale_draught_hours``.  A stale-but-plausible AIS draught
#: is still far better evidence than a speed cue, so the floor is generous.
STALE_AGE_FLOOR = 0.6
#: Draught-derived fractions outside [BALLAST_THRESHOLD, LADEN_THRESHOLD] are physically unambiguous; the
#: speed prior may only move the fraction inside that band (see :func:`draught_ambiguity`).


# --------------------------------------------------------------------------------------
# Config helpers
# --------------------------------------------------------------------------------------
def _cfg(name: str, default: float) -> float:
    try:
        v = settings.get(f"cargo.{name}", default)
        return float(v) if v is not None else default
    except (TypeError, ValueError):
        return default


def cargo_params() -> dict[str, float]:
    """Current tunables from config (read on every call so Settings.save() takes effect)."""
    return {
        "bbl_per_tonne": _cfg("bbl_per_tonne", BBL_PER_TONNE_DEFAULT),
        "seawater_density": _cfg("seawater_density", SEAWATER_DENSITY_DEFAULT),
        # Fallback T_ballast/T_design for classes without a table entry; known classes use
        # CLASS_TABLE[cls]["ballast_draught_ratio"] (see :func:`ballast_ratio_for`).
        "ballast_draught_ratio": _cfg("ballast_draught_ratio", 0.42),
        "cargo_share_of_dwt": _cfg("cargo_share_of_dwt", 0.97),
        "stale_draught_hours": _cfg("stale_draught_hours", 72.0),
    }


def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if x < lo else hi if x > hi else x


# --------------------------------------------------------------------------------------
# Dimensions
# --------------------------------------------------------------------------------------
def infer_class(length_m: float | None, beam_m: float | None, dwt_t: float | None = None) -> VesselClass:
    """Infer the tanker class from DWT if known, else from length × beam.  Mirrors vessel_specs."""
    if _ext_infer_class is not None:
        try:
            r = _ext_infer_class(length_m, beam_m, dwt_t)
            if isinstance(r, VesselClass):
                return r
            return VesselClass(str(r))
        except Exception:  # noqa: BLE001
            pass
    if dwt_t:
        if dwt_t >= 200_000: return VesselClass.VLCC
        if dwt_t >= 125_000: return VesselClass.SUEZMAX
        if dwt_t >= 85_000: return VesselClass.AFRAMAX
        if dwt_t >= 60_000: return VesselClass.PANAMAX
        if dwt_t >= 40_000: return VesselClass.MR
        return VesselClass.HANDY
    if length_m and beam_m:
        if length_m >= 300 or beam_m >= 55: return VesselClass.VLCC
        if length_m >= 260 or beam_m >= 46: return VesselClass.SUEZMAX
        if length_m >= 235 or beam_m >= 40: return VesselClass.AFRAMAX
        if length_m >= 200: return VesselClass.PANAMAX
        if length_m >= 170: return VesselClass.MR
        return VesselClass.HANDY
    return VesselClass.UNKNOWN


def resolve_dims(static: VesselStatic | None) -> dict[str, Any]:
    """Fill in missing dimensions from the class table.

    Returns a dict with ``length_m, beam_m, design_draught_m, dwt_t, cb, ballast_draught_ratio,
    vessel_class`` and ``dims_quality`` in {1.0 (measured), 0.85 (class inferred from L×B), 0.7
    (class only), 0.5 (nothing known)} used to scale confidence.

    Provenance matters: live connectors pass every static through ``vessel_specs.enrich()``, which
    fills ``design_draught_m``/``dwt_t`` from the class table.  Such values are *guesses*, so a field
    listed in ``static.specs_filled`` — or equal to the class-table default when no provenance was
    stored — never earns the "measured" quality.
    """
    if static is None:
        static = VesselStatic(mmsi=0)
    vc = static.vessel_class if isinstance(static.vessel_class, VesselClass) else VesselClass(str(static.vessel_class))
    filled = set(getattr(static, "specs_filled", None) or [])
    quality = 0.7
    if vc == VesselClass.UNKNOWN:
        vc = infer_class(static.length_m, static.beam_m, static.dwt_t)
        quality = 0.85 if vc != VesselClass.UNKNOWN else 0.5
    elif "vessel_class" in filled:
        # class itself was inferred from L×B by enrich(): same footing as inferring it here
        quality = 0.85 if (static.length_m and static.beam_m) else 0.7
    row = CLASS_TABLE.get(vc, CLASS_TABLE[VesselClass.UNKNOWN])
    # Legacy rows (stored before provenance was recorded) that carry *exactly* the class-table values in
    # every populated dimension are table fills in disguise; a real ship matching one number is not.
    looks_table_filled = (not filled and vc != VesselClass.UNKNOWN and all(
        abs(float(v) - float(row[f])) < 1e-6
        for f, v in (("length_m", static.length_m), ("beam_m", static.beam_m),
                     ("design_draught_m", static.design_draught_m), ("dwt_t", static.dwt_t)) if v))

    def _measured(field: str, value: float | None) -> bool:
        """A value counts as measured only if present and not (known or apparently) table-filled."""
        if not value or field in filled or looks_table_filled:
            return False
        return True

    td_meas = _measured("design_draught_m", static.design_draught_m)
    dwt_meas = _measured("dwt_t", static.dwt_t)
    td = static.design_draught_m or row["design_draught_m"]
    dwt = static.dwt_t or row["dwt_t"]
    if td_meas and dwt_meas:
        quality = 1.0
    elif td_meas or dwt_meas:
        quality = max(quality, 0.85)
    elif vc != VesselClass.UNKNOWN and static.length_m and static.beam_m and not looks_table_filled \
            and "length_m" not in filled and "beam_m" not in filled:
        quality = max(quality, 0.85)   # real hull dimensions, class-table draught/DWT
    return {
        "length_m": static.length_m or row["length_m"],
        "beam_m": static.beam_m or row["beam_m"],
        "design_draught_m": float(td),
        "dwt_t": float(dwt),
        "cb": float(row.get("cb", 0.82)),
        "ballast_draught_ratio": ballast_ratio_for(vc),
        "vessel_class": vc,
        "dims_quality": quality,
    }


def ballast_ratio_for(vc: VesselClass) -> float:
    """T_ballast / T_design for a class: the class table's value, else the configured fallback (0.42)."""
    row = CLASS_TABLE.get(vc)
    if vc != VesselClass.UNKNOWN and row and row.get("ballast_draught_ratio"):
        return float(row["ballast_draught_ratio"])
    return float(cargo_params()["ballast_draught_ratio"])


def displacement_t(length_m: float, beam_m: float, draught_m: float, cb: float = 0.82,
                   rho: float | None = None) -> float:
    """Δ = Cb · L · B · T · ρ in tonnes."""
    rho = rho if rho is not None else cargo_params()["seawater_density"]
    return cb * length_m * beam_m * max(draught_m, 0.0) * rho


# --------------------------------------------------------------------------------------
# Component estimators
# --------------------------------------------------------------------------------------
def laden_fraction_from_draught(draught_m: float, design_draught_m: float, ballast_ratio: float | None = None) -> float:
    """clamp((T − T_ballast) / (T_design − T_ballast), 0, 1)."""
    ratio = ballast_ratio if ballast_ratio is not None else cargo_params()["ballast_draught_ratio"]
    tb = ratio * design_draught_m
    span = design_draught_m - tb
    if span <= 0:
        return 0.0
    return clamp((draught_m - tb) / span)


def draught_confidence(draught_age_hours: float | None, dims_quality: float, draught_m: float,
                       design_draught_m: float) -> float:
    """1.0 for a fresh draught with measured dims → ``STALE_AGE_FLOOR``·quality at ``stale_draught_hours``."""
    stale = max(cargo_params()["stale_draught_hours"], 1.0)
    if draught_age_hours is None:
        age_factor = 0.85           # unknown age: assume reasonably fresh but not certain
    else:
        age_factor = max(STALE_AGE_FLOOR, 1.0 - (1.0 - STALE_AGE_FLOOR) * (max(draught_age_hours, 0.0) / stale))
    conf = age_factor * dims_quality
    # Implausible draughts (typo, wrong units, wrong class) halve the confidence.
    if draught_m > 1.15 * design_draught_m or draught_m < 0.25 * design_draught_m:
        conf *= 0.5
    return clamp(conf)


def laden_probability_from_speed(sog_kn: float | None) -> float:
    """Logistic prior: P(laden | speed).  Slow = laden, fast = ballast.  0.5 when uninformative."""
    if sog_kn is None or sog_kn < SPEED_INFORMATIVE_KN:
        return 0.5
    z = (sog_kn - SPEED_MIDPOINT_KN) / SPEED_SCALE_KN
    z = max(min(z, 30.0), -30.0)
    return 1.0 / (1.0 + math.exp(z))


def speed_confidence(p_laden: float) -> float:
    """Confidence of the speed-only prior, ≤ 0.35, zero when P = 0.5."""
    return clamp(SPEED_MAX_CONFIDENCE * abs(2.0 * p_laden - 1.0), 0.0, SPEED_MAX_CONFIDENCE)


def draught_ambiguity(laden_fraction: float) -> float:
    """How much room the speed prior has to move a draught-derived fraction: 0 at a clear ballast or
    design draught (fraction 0 or 1), 1 at the midpoint; ``4·f·(1−f)`` in between."""
    f = clamp(laden_fraction)
    return 4.0 * f * (1.0 - f)


def classify_state(laden_fraction: float, confidence: float) -> CargoState:
    if confidence < UNKNOWN_CONFIDENCE:
        return "unknown"
    if laden_fraction >= LADEN_THRESHOLD:
        return "laden"
    if laden_fraction <= BALLAST_THRESHOLD:
        return "ballast"
    return "partial"


# --------------------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------------------
def estimate(static: VesselStatic, pos: Position, draught_age_hours: float | None = None) -> CargoEstimate:
    """Estimate the cargo on board from a position report (and the vessel's static data).

    ``draught_age_hours`` is how long ago the AIS draught last *changed*; None means unknown.
    """
    params = cargo_params()
    dims = resolve_dims(static)
    td = dims["design_draught_m"]
    dwt = dims["dwt_t"]
    cargo_cap = params["cargo_share_of_dwt"] * dwt

    draught = pos.draught_m if (pos.draught_m is not None and pos.draught_m > 0) else None
    sog = pos.sog_kn
    p_speed = laden_probability_from_speed(sog)
    conf_speed = speed_confidence(p_speed)
    speed_informative = sog is not None and sog >= SPEED_INFORMATIVE_KN

    if draught is not None:
        f_d = laden_fraction_from_draught(draught, td, dims["ballast_draught_ratio"])
        conf_d = draught_confidence(draught_age_hours, dims["dims_quality"], draught, td)
        if speed_informative and conf_speed > 0:
            # Bayesian-flavoured blend.  The speed prior gets weight only when the draught is doubtful
            # (stale / guessed dims) AND physically ambiguous: a hull sitting at its design draught or at
            # its ballast draught is laden/ballast whatever the speed says, so the speed term is scaled by
            # 4·f·(1−f), which is zero at either end.  Outside the ambiguous band the speed cue can still
            # raise or lower *confidence* (agreement term) but never the fraction.
            w_d = conf_d
            w_s = conf_speed * ((1.0 - conf_d) + 0.05) * draught_ambiguity(f_d)
            fraction = (w_d * f_d + w_s * p_speed) / (w_d + w_s)
            agreement = 1.0 - abs(f_d - p_speed)          # 1 = perfect agreement
            confidence = clamp(conf_d + (agreement - 0.5) * conf_speed, 0.05, 1.0)
            method = "fused"
        else:
            fraction, confidence, method = f_d, conf_d, "draught"
    elif speed_informative:
        fraction = p_speed
        confidence = clamp(conf_speed * (0.6 + 0.4 * dims["dims_quality"]), 0.0, SPEED_MAX_CONFIDENCE)
        method = "speed"
    else:
        fraction, confidence, method = 0.0, 0.0, "none"

    fraction = clamp(fraction)
    tonnes = fraction * cargo_cap
    return CargoEstimate(
        mmsi=pos.mmsi, ts=pos.ts, draught_m=draught, sog_kn=sog,
        laden_fraction=round(fraction, 4), cargo_tonnes=round(tonnes, 1),
        cargo_bbl=round(tonnes * params["bbl_per_tonne"], 1),
        method=method, confidence=round(clamp(confidence), 3),
        state=classify_state(fraction, confidence),
    )


class CargoEngine:
    """Bus-driven estimator: listens to 'position' and 'static', stores and publishes 'cargo'.

    * Keeps a cache of :class:`VesselStatic` fed by the 'static' topic, falling back to
      ``db.get_vessel`` (and a bare UNKNOWN-class record if the vessel is new).
    * Tracks the last known draught per MMSI and *when it last changed*; AIS draught persists
      across reports, so age = now − last change, not now − last report.
    * Rate-limits storage/publication to one estimate per vessel per
      ``min_interval`` (an hour) unless the cargo state flips or the draught changes.
    * On the first report of a vessel after a (re)start the draught memory is seeded from the stored
      cargo history (``ts`` of the last draught *change*), so a restart does not reset every vessel's
      draught age to zero.
    * Estimates are published on the bus immediately but written to SQLite in batches (one
      ``executemany`` + commit per ``flush_interval``/``flush_rows``), not one fsync per position.
    * **Replayed positions are never stored** (Donald, PR #20 thread, 06:47 UTC: every replay added ~4,940
      ``cargo`` rows, so the next replay's region statistics and signal differed). A position the replay engine
      re-publishes from stored history (``replay.is_replayed(pos)``) already has its cargo rows in history; the
      engine computes the estimate, keeps it in :meth:`latest` and publishes it on ``cargo`` (the map and the
      tracker follow the replay), rate-limited like a live one, but it never reaches :meth:`flush`. Its draught
      memory is kept apart (per replay id, empty at every replay start) so the live memory, and the next
      replay, are untouched.
    """

    FLUSH_INTERVAL_S = 2.0
    FLUSH_ROWS = 200
    SEED_HISTORY_ROWS = 400

    def __init__(self, db: Any | None = None, min_interval: timedelta = timedelta(hours=1),
                 static_cache_size: int = 50_000, flush_interval: float = FLUSH_INTERVAL_S,
                 flush_rows: int = FLUSH_ROWS) -> None:
        self._db = db
        self.min_interval = min_interval
        self._static_cache_size = static_cache_size
        self._static: dict[int, VesselStatic] = {}
        self._draught: dict[int, tuple[float, datetime]] = {}       # mmsi -> (draught_m, ts of last change)
        self._seeded: set[int] = set()                                # mmsis whose draught memory was seeded from the DB
        self._last_stored: dict[int, tuple[datetime, CargoState, float | None]] = {}
        self._latest: dict[int, CargoEstimate] = {}
        self._unsubs: list = []
        self._pending: list[CargoEstimate] = []
        self._flush_task: Any = None
        self.flush_interval = float(flush_interval)
        self.flush_rows = int(flush_rows)
        self.computed = 0
        self.stored = 0          # estimates queued for / written to the database
        self.flushed = 0         # rows actually written
        #: replayed positions: estimated and published, never stored (see the class docstring)
        self.replayed = 0
        self.replayed_published = 0
        self._replay_id: str | None = None                                    # replay the memories below belong to
        self._replay_draught: dict[int, tuple[float, datetime]] = {}          # draught memory of the running replay
        self._replay_last_published: dict[int, tuple[datetime, CargoState]] = {}

    # ---- lifecycle ----
    def subscribe(self) -> None:
        """Attach to the global bus (idempotent)."""
        if self._unsubs:
            return
        self._unsubs.append(bus.subscribe("position", self.on_position))
        self._unsubs.append(bus.subscribe("static", self.on_static))

    def unsubscribe(self) -> None:
        for u in self._unsubs:
            try:
                u()
            except Exception:  # noqa: BLE001
                pass
        self._unsubs.clear()

    async def start(self) -> None:
        self.subscribe()

    async def stop(self) -> None:
        self.unsubscribe()
        await self.flush()

    async def _get_db(self):
        if self._db is None:
            from ..db import get_db
            self._db = await get_db()
        return self._db

    # ---- handlers ----
    async def on_static(self, topic: str, static: VesselStatic) -> None:
        if not isinstance(static, VesselStatic):
            return
        if len(self._static) >= self._static_cache_size and static.mmsi not in self._static:
            self._static.pop(next(iter(self._static)))       # drop the oldest entry
        self._static[static.mmsi] = static

    async def static_for(self, mmsi: int) -> VesselStatic:
        s = self._static.get(mmsi)
        if s is None:
            try:
                db = await self._get_db()
                s = await db.get_vessel(mmsi)
            except Exception:  # noqa: BLE001
                log.debug("static lookup failed for %s", mmsi, exc_info=True)
                s = None
            if s is None:
                s = VesselStatic(mmsi=mmsi)
            self._static[mmsi] = s
        return s

    async def _seed_draught(self, mmsi: int) -> None:
        """First sight of ``mmsi`` in this process: recover (draught, ts of last change) from stored cargo rows."""
        if mmsi in self._seeded or mmsi in self._draught:
            return
        self._seeded.add(mmsi)
        try:
            db = await self._get_db()
            # history only: rows another replay computed (replay_id set) are not this process's past
            # (``db.replay_filter`` is builder A's predicate helper; an older db without it has no such rows)
            where, params = "", ()
            flt = getattr(db, "replay_filter", None)
            if callable(flt):
                try:
                    try:
                        frag, fparams = flt("replay_id", "cargo")   # table: "(1=1)" on a file without the column
                    except TypeError:
                        frag, fparams = flt("replay_id")
                    if frag:
                        where, params = f" AND ({frag})", tuple(fparams or ())
                except Exception:  # noqa: BLE001
                    where, params = "", ()
            cur = await db.conn.execute(
                "SELECT ts, draught_m FROM cargo WHERE mmsi=? AND draught_m IS NOT NULL" + where +
                " ORDER BY id DESC LIMIT ?", (mmsi, *params, self.SEED_HISTORY_ROWS))
            rows = await cur.fetchall()
        except Exception:  # noqa: BLE001
            log.debug("draught seed failed for %s", mmsi, exc_info=True)
            return
        if not rows:
            return
        newest = float(rows[0]["draught_m"])
        since_raw = rows[0]["ts"]
        for r in rows[1:]:
            if abs(float(r["draught_m"]) - newest) >= 0.05:
                break
            since_raw = r["ts"]
        try:
            since = datetime.fromisoformat(str(since_raw))
            if since.tzinfo is None:
                since = since.replace(tzinfo=utcnow().tzinfo)
        except ValueError:
            return
        self._draught[mmsi] = (newest, since)

    def _track_draught(self, pos: Position,
                       memory: dict[int, tuple[float, datetime]] | None = None) -> tuple[float | None, float | None]:
        """Update the per-vessel draught memory (the live one unless ``memory`` is given); return (draught_m, age_hours)."""
        mem = self._draught if memory is None else memory
        ts = pos.ts
        if pos.draught_m is not None and pos.draught_m > 0:
            prev = mem.get(pos.mmsi)
            if prev is None or abs(prev[0] - pos.draught_m) >= 0.05:
                mem[pos.mmsi] = (pos.draught_m, ts)
                return pos.draught_m, 0.0
            age = (ts - prev[1]).total_seconds() / 3600.0
            return prev[0], max(age, 0.0)
        prev = mem.get(pos.mmsi)
        if prev is None:
            return None, None
        return prev[0], max((ts - prev[1]).total_seconds() / 3600.0, 0.0)

    def _replay_memory(self) -> dict[int, tuple[float, datetime]]:
        """Draught memory of the running replay: empty at every replay start (a new id), so two replays over the
        same window see the same draught ages and the live memory never learns a historical draught."""
        rid = None
        try:
            rid = _replay_current_id()
        except Exception:  # noqa: BLE001
            rid = None
        if rid != self._replay_id:
            self._replay_id = rid
            self._replay_draught = {}
            self._replay_last_published = {}
        return self._replay_draught

    async def on_position(self, topic: str, pos: Position) -> CargoEstimate | None:
        """Compute an estimate for a position report; store + publish when the rate limit allows.

        A position the replay engine re-published from stored history is estimated and published (rate-limited
        the same way) but **never stored**: its cargo rows are already in history (Donald, 06:47 UTC)."""
        if not isinstance(pos, Position):
            return None
        replayed = False
        try:
            replayed = bool(_is_replayed(pos))
        except Exception:  # noqa: BLE001
            replayed = False
        static = await self.static_for(pos.mmsi)
        if replayed:
            return await self._on_replayed_position(static, pos)
        if pos.mmsi not in self._draught and pos.mmsi not in self._seeded:
            await self._seed_draught(pos.mmsi)
        draught, age = self._track_draught(pos)
        if draught is not None and (pos.draught_m is None or pos.draught_m <= 0):
            pos = pos.model_copy(update={"draught_m": draught})
        est = estimate(static, pos, age)
        self.computed += 1
        self._latest[pos.mmsi] = est

        last = self._last_stored.get(pos.mmsi)
        due = last is None or (est.ts - last[0]) >= self.min_interval or last[1:] != (est.state, est.draught_m)
        if not due:
            return est
        self._last_stored[pos.mmsi] = (est.ts, est.state, est.draught_m)
        self._pending.append(est)
        self.stored += 1
        if len(self._pending) >= self.flush_rows:
            await self.flush()
        else:
            self._schedule_flush()
        await bus.publish("cargo", est)
        return est

    async def _on_replayed_position(self, static: VesselStatic, pos: Position) -> CargoEstimate:
        """Replayed history: estimate with the replay's own draught memory, publish when due, store nothing."""
        memory = self._replay_memory()
        draught, age = self._track_draught(pos, memory)
        if draught is not None and (pos.draught_m is None or pos.draught_m <= 0):
            pos = pos.model_copy(update={"draught_m": draught})
        est = estimate(static, pos, age)
        self.computed += 1
        self.replayed += 1
        self._latest[pos.mmsi] = est
        last = self._replay_last_published.get(pos.mmsi)
        due = last is None or (est.ts - last[0]) >= self.min_interval or last[1] != est.state
        if due:
            self._replay_last_published[pos.mmsi] = (est.ts, est.state)
            self.replayed_published += 1
            await bus.publish("cargo", est)
        return est

    # ---- batched persistence ----
    def _schedule_flush(self) -> None:
        if self._flush_task is not None and not self._flush_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._flush_task = loop.create_task(self._flush_later(), name="cargo:flush")

    async def _flush_later(self) -> None:
        try:
            await asyncio.sleep(self.flush_interval)
        except asyncio.CancelledError:
            raise
        await self.flush()

    async def flush(self) -> int:
        """Write every buffered estimate in one transaction; returns the number of rows written."""
        if not self._pending:
            return 0
        batch, self._pending = self._pending, []
        try:
            db = await self._get_db()
            # Every buffered estimate came from a LIVE position (replayed ones are never stored, see on_position),
            # so the batch is history even when a replay has since taken the clock (Donald's finding 16).
            try:
                await db.add_cargo(batch, replay_id=None)
            except TypeError:                      # a db without the keyword stamps by the running replay
                await db.add_cargo(batch)
            self.flushed += len(batch)
        except Exception:  # noqa: BLE001
            log.exception("failed to store %d cargo estimates", len(batch))
            return 0
        return len(batch)

    @property
    def pending(self) -> int:
        return len(self._pending)

    # ---- queries ----
    def latest(self, mmsi: int) -> CargoEstimate | None:
        return self._latest.get(mmsi)

    def draught_age_hours(self, mmsi: int, now: datetime | None = None) -> float | None:
        prev = self._draught.get(mmsi)
        if prev is None:
            return None
        return max(((now or utcnow()) - prev[1]).total_seconds() / 3600.0, 0.0)


async def summary(db: Any) -> dict[str, Any]:
    """Fleet-wide cargo summary for /api/cargo/summary and the dashboard tiles."""
    latest = await db.latest_cargo()
    vessels = {v.mmsi: v for v in await db.list_vessels()}
    out: dict[str, Any] = {
        "ts": utcnow(), "vessels": len(latest), "total_laden_bbl": 0.0, "total_laden_tonnes": 0.0,
        "laden_vessels": 0, "ballast_vessels": 0, "partial_vessels": 0, "unknown_vessels": 0,
        "avg_confidence": 0.0, "by_class": {}, "by_method": {},
    }
    conf_sum = 0.0
    for mmsi, est in latest.items():
        out[f"{est.state}_vessels"] += 1
        conf_sum += est.confidence
        if est.state in ("laden", "partial"):
            out["total_laden_bbl"] += est.cargo_bbl
            out["total_laden_tonnes"] += est.cargo_tonnes
        vc = resolve_dims(vessels.get(mmsi))["vessel_class"].value
        bc = out["by_class"].setdefault(vc, {"vessels": 0, "laden": 0, "ballast": 0, "partial": 0, "unknown": 0,
                                             "cargo_bbl": 0.0})
        bc["vessels"] += 1
        bc[est.state] += 1
        if est.state in ("laden", "partial"):
            bc["cargo_bbl"] += est.cargo_bbl
        out["by_method"][est.method] = out["by_method"].get(est.method, 0) + 1
    if latest:
        out["avg_confidence"] = round(conf_sum / len(latest), 3)
    out["total_laden_bbl"] = round(out["total_laden_bbl"], 1)
    out["total_laden_tonnes"] = round(out["total_laden_tonnes"], 1)
    for bc in out["by_class"].values():
        bc["cargo_bbl"] = round(bc["cargo_bbl"], 1)
    return out


__all__ = [
    "CLASS_TABLE", "estimate", "CargoEngine", "summary", "resolve_dims", "infer_class", "displacement_t",
    "laden_fraction_from_draught", "laden_probability_from_speed", "draught_confidence", "speed_confidence",
    "draught_ambiguity", "ballast_ratio_for", "classify_state", "cargo_params", "clamp", "STALE_AGE_FLOOR",
]
