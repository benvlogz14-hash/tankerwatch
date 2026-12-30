"""Static tanker class table and vessel-spec enrichment.

The AIS static message gives us (at best) length, beam, maximum static draught and
a coarse ship-type code.  Deadweight is never broadcast.  This module turns those
scraps into a usable `VesselStatic`:

* `CLASS_TABLE` — typical dimensions / DWT / block coefficient per tanker class.
* `infer_class()` — DWT first (the authoritative cue), else L x B bands.
* `enrich()` — fills missing dims, design draught, DWT and class from the table and
  returns a *new* `VesselStatic` (the input is never mutated).
* `is_tanker()` / `tanker_cargo_hint()` — AIS type-code helpers.

Everything here is pure, synchronous and import-safe (no I/O).
"""
from __future__ import annotations

from typing import Literal, Optional

from ..models import VesselClass, VesselStatic, utcnow

# --------------------------------------------------------------------------------------
# Class table
# --------------------------------------------------------------------------------------
# length_m / beam_m / design_draught_m / dwt_t per SPEC.md; cb = block coefficient used in
# the displacement formula (Delta = Cb * L * B * T * rho); ballast_draught_ratio = typical
# T_ballast / T_design (crude carriers ~0.42; product tankers sit a touch deeper in ballast).
# dwt_min / dwt_max are the inference bands (tonnes) used by `infer_class`.
CLASS_TABLE: dict[VesselClass, dict] = {
    VesselClass.VLCC: {
        "length_m": 330.0, "beam_m": 60.0, "design_draught_m": 22.0, "dwt_t": 300_000.0,
        "cb": 0.86, "ballast_draught_ratio": 0.42, "dwt_min": 200_000.0, "dwt_max": 550_000.0,
        "cargo": "crude",
    },
    VesselClass.SUEZMAX: {
        "length_m": 274.0, "beam_m": 48.0, "design_draught_m": 17.0, "dwt_t": 157_000.0,
        "cb": 0.84, "ballast_draught_ratio": 0.42, "dwt_min": 125_000.0, "dwt_max": 200_000.0,
        "cargo": "crude",
    },
    VesselClass.AFRAMAX: {
        "length_m": 245.0, "beam_m": 42.0, "design_draught_m": 14.5, "dwt_t": 110_000.0,
        "cb": 0.83, "ballast_draught_ratio": 0.42, "dwt_min": 80_000.0, "dwt_max": 125_000.0,
        "cargo": "crude",
    },
    VesselClass.LR2: {
        # Same hull envelope as an Aframax but coated for clean products.  Only reachable by
        # explicit class assignment (e.g. Datalastic "LR2") or via `tanker_cargo_hint`.
        "length_m": 245.0, "beam_m": 42.0, "design_draught_m": 14.5, "dwt_t": 110_000.0,
        "cb": 0.83, "ballast_draught_ratio": 0.45, "dwt_min": 80_000.0, "dwt_max": 125_000.0,
        "cargo": "product",
    },
    VesselClass.PANAMAX: {
        "length_m": 228.0, "beam_m": 32.0, "design_draught_m": 13.0, "dwt_t": 75_000.0,
        "cb": 0.82, "ballast_draught_ratio": 0.44, "dwt_min": 60_000.0, "dwt_max": 80_000.0,
        "cargo": "crude",
    },
    VesselClass.LR1: {
        "length_m": 228.0, "beam_m": 32.0, "design_draught_m": 13.0, "dwt_t": 75_000.0,
        "cb": 0.82, "ballast_draught_ratio": 0.45, "dwt_min": 60_000.0, "dwt_max": 80_000.0,
        "cargo": "product",
    },
    VesselClass.MR: {
        "length_m": 183.0, "beam_m": 32.0, "design_draught_m": 12.0, "dwt_t": 50_000.0,
        "cb": 0.81, "ballast_draught_ratio": 0.46, "dwt_min": 40_000.0, "dwt_max": 60_000.0,
        "cargo": "product",
    },
    VesselClass.HANDY: {
        "length_m": 150.0, "beam_m": 27.0, "design_draught_m": 10.0, "dwt_t": 35_000.0,
        "cb": 0.80, "ballast_draught_ratio": 0.46, "dwt_min": 10_000.0, "dwt_max": 40_000.0,
        "cargo": "product",
    },
}

# Order in which classes are tried for inference (largest first).  LR2/LR1 share hulls with
# AFRAMAX/PANAMAX and are not inferred from dimensions alone.
_INFER_ORDER: tuple[VesselClass, ...] = (
    VesselClass.VLCC, VesselClass.SUEZMAX, VesselClass.AFRAMAX, VesselClass.PANAMAX,
    VesselClass.MR, VesselClass.HANDY,
)

# L x B bands (metres).  Lower bounds are inclusive; a vessel falls into the first band whose
# minimum length it meets.  Beam is used as a tie-breaker where lengths overlap
# (e.g. a 230 m hull with a 42 m beam is a short Aframax, not a Panamax).
_LB_BANDS: tuple[tuple[VesselClass, float, float], ...] = (
    # (class, min_length_m, min_beam_m)
    (VesselClass.VLCC, 300.0, 52.0),
    (VesselClass.SUEZMAX, 260.0, 44.0),
    (VesselClass.AFRAMAX, 225.0, 38.0),
    (VesselClass.PANAMAX, 200.0, 0.0),
    (VesselClass.MR, 165.0, 0.0),
    (VesselClass.HANDY, 100.0, 0.0),
)

# Smallest hull we will accept as an oil tanker when inferring from dimensions (metres).
MIN_TANKER_LENGTH_M = 60.0

# The deepest an LNG carrier sails (metres), with some room: 12.9 was the deepest real one in the US tracks of 2022.
GAS_MAX_DRAUGHT_M = 13.7

CargoHint = Literal["crude", "product", "unknown"]


# --------------------------------------------------------------------------------------
# AIS type-code helpers
# --------------------------------------------------------------------------------------
def is_tanker(ship_type: Optional[int]) -> bool:
    """True when the AIS ship-type code is in the tanker block (80-89).

    80 = tanker (all), 81-84 = hazard categories A-D, 85-88 reserved, 89 = no additional info.
    `None`/garbage returns False.
    """
    try:
        t = int(ship_type)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    return 80 <= t <= 89


def oil_type(ship_type: Optional[int], length_m: Optional[float], beam_m: Optional[float], draught_m: Optional[float]) -> Optional[int]:
    """The AIS type, but 0 ("not a tanker for us") for a liquefied gas (LNG) carrier.

    Gas carriers send the same type code as oil tankers and are as long as a VLCC, so they used to count as half-full Suezmaxes
    (about 480,000 barrels each). They are told apart by shape: long and slim, and never deep in the water. In the US tracks of 2022 every
    LNG carrier at six LNG terminals had this shape. A few oil tankers have it too, but loaded they sit deeper than any gas carrier, so
    a deep ship always counts as oil. Such a tanker is missing only while it is empty.
    """
    length, beam = _pos(length_m), _pos(beam_m)
    if not is_tanker(ship_type) or length is None or beam is None or (_pos(draught_m) or 0.0) > GAS_MAX_DRAUGHT_M:
        return ship_type
    return 0 if (length >= 280 and beam <= 55) or (length >= 262 and beam < 44) else ship_type


def tanker_cargo_hint(ship_type: Optional[int], vessel_class: VesselClass = VesselClass.UNKNOWN,
                      dwt_t: Optional[float] = None) -> CargoHint:
    """Best-effort crude-vs-product hint.

    AIS type codes do not distinguish crude from clean products reliably, so the hint is
    layered: an explicit product class (LR1/LR2/MR/HANDY) wins; otherwise the IMO hazard
    sub-code is used (81 = category A/X, typically crude & dirty; 82-84 = lighter products);
    otherwise large hulls (>= 80k DWT) are assumed crude and small ones product.
    """
    if vessel_class in (VesselClass.LR1, VesselClass.LR2, VesselClass.MR, VesselClass.HANDY):
        return "product"
    if vessel_class in (VesselClass.VLCC, VesselClass.SUEZMAX):
        return "crude"
    if not is_tanker(ship_type):
        return "unknown"
    t = int(ship_type)  # type: ignore[arg-type]
    if t == 81:
        return "crude"
    if t in (82, 83, 84):
        return "product"
    if dwt_t is not None:
        return "crude" if dwt_t >= 80_000 else "product"
    if vessel_class in (VesselClass.AFRAMAX, VesselClass.PANAMAX):
        return "crude"
    return "unknown"


# --------------------------------------------------------------------------------------
# Class inference
# --------------------------------------------------------------------------------------
def _pos(x: Optional[float]) -> Optional[float]:
    """Coerce to a positive float or None (AIS uses 0 for 'not available')."""
    try:
        v = float(x)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if v != v or v <= 0:  # NaN or non-positive
        return None
    return v


def infer_class(length_m: Optional[float], beam_m: Optional[float],
                dwt_t: Optional[float] = None) -> VesselClass:
    """Infer the tanker class.

    Deadweight is authoritative when present: the class whose [dwt_min, dwt_max) band
    contains it is returned (bands are contiguous from 10k to 550k tonnes).  Without DWT,
    the L x B bands in `_LB_BANDS` are used.  Hulls shorter than `MIN_TANKER_LENGTH_M` or
    with no usable dimensions return `VesselClass.UNKNOWN`.
    """
    dwt = _pos(dwt_t)
    if dwt is not None:
        for cls in _INFER_ORDER:
            row = CLASS_TABLE[cls]
            if row["dwt_min"] <= dwt < row["dwt_max"]:
                return cls
        if dwt >= CLASS_TABLE[VesselClass.VLCC]["dwt_max"]:
            return VesselClass.VLCC  # ULCC: treat as a VLCC for physics purposes
        return VesselClass.UNKNOWN  # < 10k DWT: coastal/bunker tanker, not a trading unit

    length = _pos(length_m)
    beam = _pos(beam_m)
    if length is None:
        return VesselClass.UNKNOWN
    if length < MIN_TANKER_LENGTH_M:
        return VesselClass.UNKNOWN
    for cls, min_len, min_beam in _LB_BANDS:
        if length >= min_len and (beam is None or beam >= min_beam or min_beam == 0.0):
            return cls
        # Length qualifies but beam is too narrow for this class: fall through to the next.
    return VesselClass.UNKNOWN


def class_specs(vessel_class: VesselClass) -> Optional[dict]:
    """Return the CLASS_TABLE row for a class (None for UNKNOWN)."""
    return CLASS_TABLE.get(vessel_class)


def ballast_draught(vessel_class: VesselClass, design_draught_m: Optional[float] = None) -> Optional[float]:
    """Typical ballast draught (m) for a class, scaled from the given/typical design draught."""
    row = CLASS_TABLE.get(vessel_class)
    if row is None:
        return None
    td = _pos(design_draught_m) or row["design_draught_m"]
    return round(td * row["ballast_draught_ratio"], 2)


# --------------------------------------------------------------------------------------
# Enrichment
# --------------------------------------------------------------------------------------
def _estimate_dwt_from_dims(length: float, beam: float, draught: float, cb: float) -> float:
    """Rough DWT from hull envelope: displacement at design draught minus ~16% lightship."""
    displacement = cb * length * beam * draught * 1.025
    return round(displacement * 0.84, -2)


def enrich(static: VesselStatic) -> VesselStatic:
    """Return a new VesselStatic with missing dims / DWT / design draught / class filled in.

    Rules (never overwrite a real observed value):
    1. Class: keep an explicit non-UNKNOWN class; otherwise infer from DWT, then L x B.
    2. If the class is known, fill `length_m`, `beam_m`, `design_draught_m`, `dwt_t` from
       the class table where they are missing.  When L, B and draught are all observed but
       DWT is not, DWT is estimated from the hull envelope and clamped to the class band so
       an unusually short VLCC does not become a Suezmax by accident.
    3. If the class is still UNKNOWN nothing is invented; the copy is returned as-is.
    The returned object's `updated_at` is refreshed only when something changed, and every field that
    was filled from the table (or estimated) is recorded in ``specs_filled`` so downstream consumers
    (``analytics.cargo.resolve_dims``) can discount guessed dimensions instead of trusting them as
    measured. Fields already listed in the input's ``specs_filled`` stay listed.
    """
    data = static.model_dump()
    length = _pos(data.get("length_m"))
    beam = _pos(data.get("beam_m"))
    draught = _pos(data.get("design_draught_m"))
    dwt = _pos(data.get("dwt_t"))
    cls = static.vessel_class if isinstance(static.vessel_class, VesselClass) else VesselClass(static.vessel_class)
    filled: list[str] = [str(x) for x in (data.get("specs_filled") or [])]

    def _mark(field: str) -> None:
        if field not in filled:
            filled.append(field)

    if cls == VesselClass.UNKNOWN:
        cls = infer_class(length, beam, dwt)
        if cls != VesselClass.UNKNOWN:
            _mark("vessel_class")

    changed = cls != static.vessel_class
    row = CLASS_TABLE.get(cls)
    if row is not None:
        if length is None:
            length, changed = row["length_m"], True
            _mark("length_m")
        if beam is None:
            beam, changed = row["beam_m"], True
            _mark("beam_m")
        if draught is None:
            draught, changed = row["design_draught_m"], True
            _mark("design_draught_m")
        if dwt is None:
            observed_dims = all(_pos(data.get(k)) for k in ("length_m", "beam_m", "design_draught_m"))
            if observed_dims:
                est = _estimate_dwt_from_dims(length, beam, draught, row["cb"])
                dwt = min(max(est, row["dwt_min"]), row["dwt_max"] - 1.0)
            else:
                dwt = row["dwt_t"]
            changed = True
            _mark("dwt_t")

    data.update(length_m=length, beam_m=beam, design_draught_m=draught, dwt_t=dwt, vessel_class=cls,
                specs_filled=filled)
    if changed:
        data["updated_at"] = utcnow()
    return VesselStatic(**data)


__all__ = [
    "CLASS_TABLE", "MIN_TANKER_LENGTH_M", "CargoHint", "infer_class", "enrich", "is_tanker", "oil_type",
    "tanker_cargo_hint", "class_specs", "ballast_draught",
]
