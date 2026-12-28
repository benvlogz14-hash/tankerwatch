"""Shared data models used by every TankerWatch module. Extend, never rename."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

#: Process-wide clock offset. Zero in live/hybrid mode. In simulation mode the simulator runs
#: ``speed_factor``x faster than the wall clock and moves this offset forward every tick, so
#: *everything* that calls :func:`utcnow` (position/price timestamps, region statistics, signals,
#: the bot's trading day, pruning) lives in the same simulated "now". Without it the fleet and
#: prices race days into the future while the analytics still compare against the wall clock.
_CLOCK_OFFSET: timedelta = timedelta(0)


def utcnow() -> datetime:
    """Current time, UTC, tz-aware. Includes the simulation clock offset (0 unless the simulator runs)."""
    return datetime.now(timezone.utc) + _CLOCK_OFFSET


def realnow() -> datetime:
    """Wall-clock UTC time, never offset (for uptime, log stamps, rate limits against real APIs)."""
    return datetime.now(timezone.utc)


def set_clock_offset(offset: timedelta | float | int | None) -> None:
    """Set the simulation clock offset (seconds or timedelta); ``None``/0 returns to wall-clock time."""
    global _CLOCK_OFFSET
    if offset is None:
        _CLOCK_OFFSET = timedelta(0)
    elif isinstance(offset, timedelta):
        _CLOCK_OFFSET = offset
    else:
        _CLOCK_OFFSET = timedelta(seconds=float(offset))


def clock_offset() -> timedelta:
    """Current simulation clock offset (``timedelta(0)`` when running on the wall clock)."""
    return _CLOCK_OFFSET


def read_cap() -> datetime:
    """Newest timestamp a *read* may return: the simulated/replay clock (:func:`utcnow`).

    ``db.py`` applies it to every "latest" query (``ts <= read_cap()``) so a simulator or a replay that
    has already written rows *ahead* of the clock (or a database holding history past a replay's clock)
    can never leak the future to analytics, the bot, the briefing or the UI. One cheap call per query.
    """
    return datetime.now(timezone.utc) + _CLOCK_OFFSET


def realnow_capped() -> datetime:
    """``min(realnow(), utcnow())``: the wall clock, but never past the simulated/replay clock.

    Consumers of :func:`realnow` that decide *what the user may see* (the news reader's "latest items",
    "as of" stamps, freshness checks against the wall clock) should use this instead, so a replay running
    in the past hides everything after its clock. Uptime, rate limits and log stamps keep :func:`realnow`.
    """
    real = datetime.now(timezone.utc)
    sim = real + _CLOCK_OFFSET
    return sim if sim < real else real


class VesselClass(str, Enum):
    VLCC = "VLCC"
    SUEZMAX = "SUEZMAX"
    AFRAMAX = "AFRAMAX"
    PANAMAX = "PANAMAX"
    LR2 = "LR2"
    LR1 = "LR1"
    MR = "MR"
    HANDY = "HANDY"
    UNKNOWN = "UNKNOWN"


class VesselStatic(BaseModel):
    mmsi: int
    imo: Optional[int] = None
    name: str = ""
    ship_type: Optional[int] = None  # AIS type code; 80-89 = tanker
    length_m: Optional[float] = None
    beam_m: Optional[float] = None
    design_draught_m: Optional[float] = None
    dwt_t: Optional[float] = None
    vessel_class: VesselClass = VesselClass.UNKNOWN
    destination: Optional[str] = None
    eta: Optional[str] = None
    flag: Optional[str] = None
    updated_at: datetime = Field(default_factory=utcnow)
    #: Provenance: names of fields that ``vessel_specs.enrich()`` filled from the class table (or estimated)
    #: rather than observed, e.g. ``["design_draught_m", "dwt_t"]``. Lets the cargo model discount
    #: guessed dimensions instead of treating every non-None value as measured.
    specs_filled: list[str] = Field(default_factory=list)


class Position(BaseModel):
    mmsi: int
    ts: datetime
    lat: float
    lon: float
    sog_kn: float = 0.0
    cog_deg: float = 0.0
    heading_deg: Optional[float] = None
    nav_status: Optional[int] = None
    draught_m: Optional[float] = None
    source: str = "unknown"


CargoState = Literal["laden", "ballast", "partial", "unknown"]


class CargoEstimate(BaseModel):
    mmsi: int
    ts: datetime
    draught_m: Optional[float] = None
    sog_kn: Optional[float] = None
    laden_fraction: float = Field(0.0, ge=0.0, le=1.0)
    cargo_tonnes: float = 0.0
    cargo_bbl: float = 0.0
    method: str = "none"
    confidence: float = Field(0.0, ge=0.0, le=1.0)
    state: CargoState = "unknown"


class Aircraft(BaseModel):
    icao24: str
    callsign: Optional[str] = None
    ts: datetime
    lat: float
    lon: float
    alt_m: Optional[float] = None
    velocity_ms: Optional[float] = None
    heading_deg: Optional[float] = None
    on_ground: bool = False
    source: str = "unknown"


class PricePoint(BaseModel):
    symbol: str  # CL=F, BZ=F, USO, BNO, WTI_SPOT, BRENT_SPOT
    ts: datetime
    open: Optional[float] = None
    high: Optional[float] = None
    low: Optional[float] = None
    close: float
    volume: Optional[float] = None
    source: str = "unknown"


Direction = Literal["long", "short", "flat"]


class Signal(BaseModel):
    ts: datetime
    name: str
    value: float
    zscore: Optional[float] = None
    direction: Direction = "flat"
    strength: float = Field(0.0, ge=0.0, le=1.0)
    components: dict[str, Any] = Field(default_factory=dict)
    explanation: str = ""


OrderSide = Literal["buy", "sell"]
OrderType = Literal["market", "limit"]
OrderStatus = Literal["new", "submitted", "filled", "partial", "cancelled", "rejected"]


class Order(BaseModel):
    id: str
    ts: datetime
    symbol: str
    side: OrderSide
    qty: float
    type: OrderType = "market"
    limit_price: Optional[float] = None
    status: OrderStatus = "new"
    broker: str = "paper"
    note: str = ""
    #: Named paper account ('bot' = the signal bot; 'jeffrey'/'donald' = the founders' practice desks).
    account: str = "bot"
    #: R5: ``json.dumps(briefing)`` of the pre-trade briefing the order was decided on (the "why" shown in
    #: the UI); ``None`` for orders placed without one (manual desk orders, legacy rows).
    briefing_json: Optional[str] = None
    #: Replay training mode: id of the replay session the order was placed in (``None`` outside a replay).
    #: ``db.upsert_order`` stamps the active replay automatically when the caller leaves it ``None``.
    replay_id: Optional[str] = None
    #: 'signal' | 'trim' | 'manual' | 'flatten' — why the order exists (R3 trims are tagged so the UI can show them).
    kind: Optional[str] = None


class Fill(BaseModel):
    order_id: str
    ts: datetime
    symbol: str
    side: OrderSide
    qty: float
    price: float
    commission: float = 0.0
    account: str = "bot"
    #: Replay session the fill belongs to (see :attr:`Order.replay_id`); scored by ``replay.score()``.
    replay_id: Optional[str] = None
    #: Timestamp of the price bar the fill was taken at (replay rule: the first stored bar strictly after
    #: the decision, never a price already shown). ``None`` for ordinary mark-at-submit paper fills.
    bar_ts: Optional[datetime] = None


class TradingPosition(BaseModel):
    symbol: str
    qty: float = 0.0
    avg_price: float = 0.0
    market_price: float = 0.0
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0


class Portfolio(BaseModel):
    ts: datetime
    cash: float
    equity: float
    positions: list[TradingPosition] = Field(default_factory=list)
    daily_pnl: float = 0.0
    max_drawdown: float = 0.0
    broker: str = "paper"
    bot_running: bool = False
    halted: bool = False
    halt_reason: str = ""
    account: str = "bot"
    #: True when the broker could not be read (transport error); equity/cash are placeholders and must
    #: not be fed to risk limits or written to the equity curve.
    stale: bool = False


ConnectorKind = Literal["ais", "flights", "prices", "weather", "broker", "sim", "ai", "news"]
ConnectorState = Literal["idle", "connecting", "live", "degraded", "error", "disabled"]


class ConnectorStatus(BaseModel):
    name: str
    kind: ConnectorKind
    state: ConnectorState = "idle"
    detail: str = ""
    last_message_at: Optional[datetime] = None
    messages: int = 0
    monthly_cost_usd: float = 0.0
    requires_key: bool = False
    key_present: bool = False


class RegionStats(BaseModel):
    region: str
    ts: datetime
    vessels: int = 0
    laden_vessels: int = 0
    laden_tonnes: float = 0.0
    laden_bbl: float = 0.0
    floating_storage_bbl: float = 0.0
    loadings_bbl_per_day: float = 0.0
    discharges_bbl_per_day: float = 0.0
    avg_laden_speed_kn: Optional[float] = None
