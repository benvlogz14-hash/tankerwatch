"""Shared data models used by every TankerWatch module. Extend, never rename."""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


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


class Fill(BaseModel):
    order_id: str
    ts: datetime
    symbol: str
    side: OrderSide
    qty: float
    price: float
    commission: float = 0.0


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


ConnectorKind = Literal["ais", "flights", "prices", "weather", "broker", "sim", "ai"]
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
