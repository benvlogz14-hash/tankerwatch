"""Datalastic REST connector (paid, optional; disabled by default).

Datalastic sells vessel particulars and position history.  TankerWatch uses two endpoints:

* ``GET https://api.datalastic.com/api/v0/vessel_pro?api-key=K&mmsi=M`` — particulars
  (deadweight, length, breadth, draught, type, flag, IMO ...) used to *enrich* the static
  record of tankers that AIS alone cannot size.
* ``GET https://api.datalastic.com/api/v0/vessel_history?api-key=K&mmsi=M&days=D`` — past
  positions, used to backfill a track for a vessel we only just started seeing.

Every call costs money, so all requests go through a `DailyBudget` persisted in the KV table
(``connectors.datalastic.max_calls_per_day``, default 200).  `run()` is a slow enrichment
loop over tankers whose ``dwt_t`` is still unknown, sleeping between calls.

Bus topics: ``static`` (enriched records), ``position`` (history backfill).
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any, Optional

from ..bus import bus
from ..config import redact_secrets, settings
from ..db import get_db
from ..models import Position, VesselClass, VesselStatic, utcnow
from .base import Connector
from .vessel_specs import enrich, infer_class, is_tanker

try:
    import httpx
except Exception:  # pragma: no cover - import guard  # noqa: BLE001
    httpx = None  # type: ignore[assignment]

log = logging.getLogger("tankerwatch.ingest.datalastic")

DATALASTIC_BASE = "https://api.datalastic.com/api/v0"
DEFAULT_MAX_CALLS_PER_DAY = 200
DEFAULT_SLEEP_SECONDS = 15.0
IDLE_SLEEP_SECONDS = 600.0

# Datalastic "type_specific" strings that map directly onto our classes.
_TYPE_SPECIFIC_CLASS: dict[str, VesselClass] = {
    "vlcc": VesselClass.VLCC, "ulcc": VesselClass.VLCC, "suezmax": VesselClass.SUEZMAX,
    "aframax": VesselClass.AFRAMAX, "lr2": VesselClass.LR2, "lr1": VesselClass.LR1,
    "panamax": VesselClass.PANAMAX, "mr": VesselClass.MR, "handysize": VesselClass.HANDY, "handy": VesselClass.HANDY,
}


# --------------------------------------------------------------------------------------
# Helpers (pure)
# --------------------------------------------------------------------------------------
def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if (f != f or f <= 0) else f


def _int(v: Any) -> Optional[int]:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _first(d: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in d and d[k] not in (None, "", 0, "0"):
            return d[k]
    return None


def _utc_day(now: Optional[datetime] = None) -> str:
    return (now or utcnow()).astimezone(timezone.utc).strftime("%Y-%m-%d")


def static_from_vessel_pro(data: dict[str, Any], mmsi: Optional[int] = None,
                           base: Optional[VesselStatic] = None) -> VesselStatic:
    """Build a VesselStatic from a Datalastic ``vessel_pro`` payload (the ``data`` object).

    Observed AIS values in `base` are kept where Datalastic has nothing; Datalastic wins
    for particulars it is authoritative on (DWT, length, breadth, draught_max, IMO, flag).
    The result is passed through `enrich()` so class/dims are always consistent.
    """
    d = data.get("data", data) if isinstance(data, dict) else {}
    if not isinstance(d, dict):
        d = {}
    mmsi = _int(_first(d, "mmsi")) or mmsi or (base.mmsi if base else None)
    if not mmsi:
        raise ValueError("vessel_pro payload has no MMSI")
    b = base.model_dump() if base else {}
    dwt = _num(_first(d, "deadweight", "dwt"))
    length = _num(_first(d, "length", "length_m"))
    beam = _num(_first(d, "breadth", "beam", "width"))
    draught_max = _num(_first(d, "draught_max", "max_draught", "draught"))
    type_code = _int(_first(d, "type_code", "ais_type"))
    type_text = str(_first(d, "type_specific", "type") or "").strip()
    cls = VesselClass.UNKNOWN
    for token, vc in _TYPE_SPECIFIC_CLASS.items():
        if token in type_text.lower().replace(" ", "").replace("-", ""):
            cls = vc
            break
    if cls == VesselClass.UNKNOWN:
        cls = infer_class(length or b.get("length_m"), beam or b.get("beam_m"), dwt)
    if type_code is None and ("tanker" in type_text.lower() or cls != VesselClass.UNKNOWN):
        type_code = b.get("ship_type") if is_tanker(b.get("ship_type")) else 80
    static = VesselStatic(
        mmsi=mmsi,
        imo=_int(_first(d, "imo")) or b.get("imo"),
        name=str(_first(d, "name") or b.get("name") or "").strip(),
        ship_type=type_code if type_code is not None else b.get("ship_type"),
        length_m=length or b.get("length_m"),
        beam_m=beam or b.get("beam_m"),
        design_draught_m=draught_max or b.get("design_draught_m"),
        dwt_t=dwt or b.get("dwt_t"),
        vessel_class=cls if cls != VesselClass.UNKNOWN else VesselClass(b.get("vessel_class") or "UNKNOWN"),
        destination=str(_first(d, "destination") or b.get("destination") or "") or None,
        eta=str(_first(d, "eta", "eta_UTC") or b.get("eta") or "") or None,
        flag=str(_first(d, "country_iso", "flag") or b.get("flag") or "") or None,
        updated_at=utcnow(),
    )
    return enrich(static)


def positions_from_history(data: dict[str, Any], mmsi: Optional[int] = None,
                           source: str = "datalastic") -> list[Position]:
    """Convert a Datalastic ``vessel_history`` payload into Positions (oldest first)."""
    d = data.get("data", data) if isinstance(data, dict) else {}
    if not isinstance(d, dict):
        return []
    mmsi = _int(d.get("mmsi")) or mmsi
    if not mmsi:
        return []
    out: list[Position] = []
    for p in d.get("positions") or []:
        if not isinstance(p, dict):
            continue
        lat, lon = _coord(p.get("lat")), _coord(p.get("lon"))
        if lat is None or lon is None or abs(lat) > 90 or abs(lon) > 180:
            continue
        ts = None
        epoch = p.get("last_position_epoch") or p.get("timestamp")
        try:
            if epoch is not None:
                ts = datetime.fromtimestamp(float(epoch), tz=timezone.utc)
        except (TypeError, ValueError, OSError, OverflowError):
            ts = None
        if ts is None:
            s = p.get("last_position_UTC") or p.get("time")
            try:
                ts = datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None
                if ts is not None and ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
            except ValueError:
                ts = None
        if ts is None:
            continue
        heading = _coord(p.get("heading"))
        if heading is not None and (heading < 0 or heading >= 511):
            heading = None
        nav = _int(p.get("navigation_status"))
        out.append(Position(mmsi=mmsi, ts=ts, lat=lat, lon=lon, sog_kn=max(_coord(p.get("speed")) or 0.0, 0.0),
                            cog_deg=(_coord(p.get("course")) or 0.0) % 360.0, heading_deg=heading,
                            nav_status=nav if nav is not None and 0 <= nav <= 15 else None,
                            draught_m=_num(p.get("draught")), source=source))
    out.sort(key=lambda x: x.ts)
    return out


def _coord(v: Any) -> Optional[float]:
    """Like _num but allows zero/negative (coordinates, headings, speeds)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


# --------------------------------------------------------------------------------------
# Budget
# --------------------------------------------------------------------------------------
class DailyBudget:
    """Counts API calls per UTC day; persisted in the KV table so restarts do not reset it."""

    KV_PREFIX = "datalastic:calls:"

    def __init__(self, max_per_day: int = DEFAULT_MAX_CALLS_PER_DAY):
        self.max_per_day = max(int(max_per_day), 0)
        self._day: Optional[str] = None
        self._count = 0
        self._loaded = False

    async def load(self, db: Any = None) -> None:
        db = db or await get_db()
        day = _utc_day()
        raw = await db.get_kv(self.KV_PREFIX + day, "0")
        self._day, self._count, self._loaded = day, int(raw or 0), True

    def _roll(self) -> None:
        day = _utc_day()
        if self._day != day:
            self._day, self._count = day, 0

    @property
    def used(self) -> int:
        self._roll()
        return self._count

    @property
    def remaining(self) -> int:
        return max(self.max_per_day - self.used, 0)

    def allow(self) -> bool:
        return self.remaining > 0

    async def consume(self, db: Any = None, n: int = 1) -> None:
        self._roll()
        self._count += n
        try:
            db = db or await get_db()
            await db.set_kv(self.KV_PREFIX + (self._day or _utc_day()), str(self._count))
        except Exception:  # noqa: BLE001 - budget persistence must never break ingestion
            log.debug("could not persist datalastic budget", exc_info=True)


class BudgetExhausted(RuntimeError):
    """Raised when the daily Datalastic call budget is used up."""


# --------------------------------------------------------------------------------------
# API functions
# --------------------------------------------------------------------------------------
async def _get(path: str, params: dict[str, Any], *, client: Any = None, budget: Optional[DailyBudget] = None,
               timeout: float = 30.0, base_url: str = DATALASTIC_BASE) -> dict[str, Any]:
    if httpx is None:  # pragma: no cover
        raise RuntimeError("httpx is not installed")
    key = settings.key("datalastic")
    if not key:
        raise RuntimeError("datalastic API key missing")
    if budget is not None and not budget.allow():
        raise BudgetExhausted(f"datalastic daily budget of {budget.max_per_day} calls reached")
    own = client is None
    client = client or httpx.AsyncClient(timeout=timeout)
    try:
        resp = await client.get(f"{base_url}/{path}", params={"api-key": key, **params},
                                headers={"User-Agent": "TankerWatch/1.0"})
        if budget is not None:
            await budget.consume()
        if resp.status_code == 429:
            raise RuntimeError("datalastic rate limit (HTTP 429)")
        if resp.status_code in (401, 403):
            raise RuntimeError(f"datalastic rejected the API key (HTTP {resp.status_code})")
        if resp.status_code == 404:
            return {}
        if resp.status_code >= 400:
            # raise_for_status() would embed the full URL incl. ?api-key=… in the message; keep the key out.
            raise RuntimeError(f"datalastic HTTP {resp.status_code} for /{path}")
        payload = resp.json()
        if isinstance(payload, dict) and payload.get("error"):
            raise RuntimeError(f"datalastic error: {payload['error']}")
        return payload if isinstance(payload, dict) else {"data": payload}
    finally:
        if own:
            await client.aclose()


async def get_vessel_pro(mmsi: int, *, client: Any = None, budget: Optional[DailyBudget] = None) -> dict[str, Any]:
    """Fetch vessel particulars for `mmsi`. Returns the ``data`` object ({} when unknown)."""
    payload = await _get("vessel_pro", {"mmsi": int(mmsi)}, client=client, budget=budget)
    data = payload.get("data", payload)
    return data if isinstance(data, dict) else {}


async def fetch_history(mmsi: int, days: int = 7, *, client: Any = None,
                        budget: Optional[DailyBudget] = None) -> list[Position]:
    """Fetch up to `days` days of past positions for `mmsi` (oldest first)."""
    days = max(1, min(int(days), 365))
    payload = await _get("vessel_history", {"mmsi": int(mmsi), "days": days}, client=client, budget=budget)
    return positions_from_history(payload, mmsi=int(mmsi))


# --------------------------------------------------------------------------------------
# Connector
# --------------------------------------------------------------------------------------
class DatalasticConnector(Connector):
    """Budgeted enrichment loop: fills DWT/dims for tankers that AIS could not size."""

    name = "datalastic"
    kind = "ais"
    requires_key = True
    key_names = ("datalastic",)
    monthly_cost_usd = 49.0

    def __init__(self) -> None:
        super().__init__()
        self.budget = DailyBudget(self.max_calls_per_day())
        self.stats = {"calls": 0, "enriched": 0, "not_found": 0, "history_positions": 0, "errors": 0}
        self._attempted: dict[int, float] = {}  # mmsi -> monotonic time of last attempt

    def enabled(self) -> bool:  # disabled unless explicitly turned on
        return bool(settings.get("connectors.datalastic.enabled", False))

    @staticmethod
    def max_calls_per_day() -> int:
        try:
            return max(int(settings.get("connectors.datalastic.max_calls_per_day", DEFAULT_MAX_CALLS_PER_DAY)), 0)
        except (TypeError, ValueError):
            return DEFAULT_MAX_CALLS_PER_DAY

    @staticmethod
    def sleep_seconds() -> float:
        try:
            return max(float(settings.get("connectors.datalastic.sleep_seconds", DEFAULT_SLEEP_SECONDS)), 1.0)
        except (TypeError, ValueError):
            return DEFAULT_SLEEP_SECONDS

    # ---- API wrappers (budgeted) ----
    async def get_vessel_pro(self, mmsi: int, client: Any = None) -> dict[str, Any]:
        self.stats["calls"] += 1
        return await get_vessel_pro(mmsi, client=client, budget=self.budget)

    async def fetch_history(self, mmsi: int, days: int = 7, client: Any = None) -> list[Position]:
        self.stats["calls"] += 1
        return await fetch_history(mmsi, days, client=client, budget=self.budget)

    # ---- enrichment ----
    async def candidates(self, db: Any = None, limit: int = 50) -> list[VesselStatic]:
        """Tankers in the DB with unknown deadweight, not attempted in the last 24 h."""
        db = db or await get_db()
        vessels = await db.list_vessels(limit=5000)
        now = time.monotonic()
        out = [v for v in vessels
               if (v.dwt_t is None or v.vessel_class == VesselClass.UNKNOWN)
               and (is_tanker(v.ship_type) or v.vessel_class != VesselClass.UNKNOWN)
               and now - self._attempted.get(v.mmsi, -1e12) > 86_400]
        return out[:limit]

    async def enrich_vessel(self, static: VesselStatic, client: Any = None, db: Any = None) -> Optional[VesselStatic]:
        """One budgeted vessel_pro call; upserts + publishes the enriched static. None if not found."""
        self._attempted[static.mmsi] = time.monotonic()
        data = await self.get_vessel_pro(static.mmsi, client=client)
        if not data:
            self.stats["not_found"] += 1
            return None
        enriched = static_from_vessel_pro(data, mmsi=static.mmsi, base=static)
        db = db or await get_db()
        await db.upsert_vessel(enriched)
        await bus.publish("static", enriched)
        self.stats["enriched"] += 1
        self.mark_live()
        return enriched

    async def backfill_history(self, mmsi: int, days: int = 7, client: Any = None, db: Any = None) -> int:
        """Fetch history and persist/publish positions. Returns number stored."""
        positions = await self.fetch_history(mmsi, days, client=client)
        if not positions:
            return 0
        db = db or await get_db()
        await db.add_positions(positions)
        for p in positions:
            await bus.publish("position", p)
        self.stats["history_positions"] += len(positions)
        self.mark_live(len(positions))
        return len(positions)

    async def run(self) -> None:
        """Enrichment loop: one vessel_pro call, sleep, repeat; idle when nothing/budget left."""
        if not settings.key("datalastic"):
            raise RuntimeError("datalastic API key missing")
        if httpx is None:  # pragma: no cover
            raise RuntimeError("httpx is not installed")
        db = await get_db()
        self.budget.max_per_day = self.max_calls_per_day()
        await self.budget.load(db)
        async with httpx.AsyncClient(timeout=30.0) as client:
            while not self._stop.is_set():
                if not self.budget.allow():
                    await self._set("live" if self.status.messages else "idle",
                                    f"daily budget used ({self.budget.used}/{self.budget.max_per_day}); waiting")
                    await self._sleep(IDLE_SLEEP_SECONDS)
                    continue
                todo = await self.candidates(db)
                if not todo:
                    await self._set("live" if self.status.messages else "idle",
                                    f"nothing to enrich; {self.budget.remaining} calls left today")
                    await self._sleep(IDLE_SLEEP_SECONDS)
                    continue
                for v in todo:
                    if self._stop.is_set() or not self.budget.allow():
                        break
                    try:
                        await self.enrich_vessel(v, client=client, db=db)
                    except BudgetExhausted:
                        break
                    except Exception as e:  # noqa: BLE001
                        self.stats["errors"] += 1
                        if "rejected the API key" in str(e):
                            raise
                        log.warning("datalastic enrich %s failed: %s", v.mmsi, e)
                    await self._sleep(self.sleep_seconds())

    async def _sleep(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    async def test(self) -> tuple[bool, str]:
        """One vessel_pro call for a well-known VLCC MMSI (counts against the budget)."""
        if not self.key_present():
            return False, "missing API key: datalastic"
        try:
            await self.budget.load()
            data = await self.get_vessel_pro(477995900)  # arbitrary real tanker MMSI
        except Exception as e:  # noqa: BLE001
            return False, redact_secrets(f"{type(e).__name__}: {e}")
        name = data.get("name") or "?"
        return True, f"ok: vessel_pro -> {name} (dwt {data.get('deadweight') or '?'}); {self.budget.remaining} calls left today"


CONNECTOR_CLASS = DatalasticConnector

__all__ = ["DatalasticConnector", "CONNECTOR_CLASS", "DailyBudget", "BudgetExhausted", "get_vessel_pro",
           "fetch_history", "static_from_vessel_pro", "positions_from_history", "DATALASTIC_BASE"]
