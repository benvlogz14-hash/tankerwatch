"""AISHub REST connector (free for members who share their own AIS feed).

Polls ``https://data.aishub.net/ws.php?username=<u>&format=1&output=json&compress=0`` at
most once a minute (AISHub's minimum interval).  ``format=1`` is the human-readable encoding
(knots, degrees, metres, ``"MM-DD HH:MM"`` ETA); the parser nevertheless tolerates the raw
AIS encoding (tenths) in case the account is configured differently.

Response shape::

    [{"ERROR": false, "USERNAME": "...", "FORMAT": "HUMAN", "RECORDS": 2},
     [{"MMSI": 123, "TIME": "2024-01-01 12:00:00 GMT", "LONGITUDE": 4.1, "LATITUDE": 51.9,
       "COG": 180.0, "SOG": 11.5, "HEADING": 181, "NAVSTAT": 0, "IMO": 9000000, "NAME": "X",
       "CALLSIGN": "..", "TYPE": 80, "A": 200, "B": 50, "C": 20, "D": 22, "DRAUGHT": 14.2,
       "DEST": "ROTTERDAM", "ETA": "01-15 12:00"}, ...]]

or ``[{"ERROR": true, "ERROR_MESSAGE": "..."}]`` on failure.

Each record carries both the position and the static data, so the tanker filter is applied
per record; `TankerGate` is still used so an MMSI whose TYPE is temporarily 0 in one poll
is handled consistently with AISStream.  Bus topics: ``position``, ``static``.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, Optional

from ..bus import bus
from ..config import settings
from ..db import get_db
from ..models import Position, VesselStatic, utcnow
from .aisstream import HEADING_UNKNOWN, TankerGate, parse_aisstream_time
from .base import Connector
from .vessel_specs import enrich, is_tanker, oil_type

try:  # httpx is a hard dependency of the project, but keep the module importable regardless
    import httpx
except Exception:  # pragma: no cover - import guard  # noqa: BLE001
    httpx = None  # type: ignore[assignment]

log = logging.getLogger("tankerwatch.ingest.aishub")

AISHUB_URL = "https://data.aishub.net/ws.php"
MIN_POLL_SECONDS = 60.0

_ETA_RE = re.compile(r"^\s*(\d{1,2})[-/](\d{1,2})\s+(\d{1,2}):(\d{2})\s*$")


# --------------------------------------------------------------------------------------
# Parsing (pure)
# --------------------------------------------------------------------------------------
def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def _int(v: Any) -> Optional[int]:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _text(v: Any) -> str:
    return "" if v is None else str(v).replace("@", "").strip()


def parse_aishub_time(value: Any, default: Optional[datetime] = None) -> datetime:
    """``"2024-01-01 12:00:00 GMT"`` (or epoch seconds) -> aware UTC datetime."""
    if isinstance(value, str):
        value = re.sub(r"\s+(GMT|UTC)\s*$", " +0000 UTC", value.strip())
    return parse_aisstream_time(value, default)


def parse_aishub_eta(value: Any) -> Optional[str]:
    """Normalise ETA to ``"MM-DD HH:MM"``.

    Human-readable input is ``"01-15 12:00"``; raw AIS encoding is an int
    ``MMDDHHMM`` (month<<16 | day<<11 | hour<<6 | minute packed in 20 bits).
    """
    if value is None or value == "":
        return None
    if isinstance(value, str):
        m = _ETA_RE.match(value)
        if not m:
            return None
        month, day, hour, minute = (int(g) for g in m.groups())
    else:
        raw = _int(value)
        if raw is None or raw <= 0:
            return None
        month, day, hour, minute = (raw >> 16) & 0xF, (raw >> 11) & 0x1F, (raw >> 6) & 0x1F, raw & 0x3F
    if month == 0 and day == 0:
        return None
    hh = f"{hour:02d}" if hour < 24 else "--"
    mm = f"{minute:02d}" if minute < 60 else "--"
    return f"{month:02d}-{day:02d} {hh}:{mm}"


def parse_aishub_record(rec: dict[str, Any], source: str = "aishub"
                        ) -> tuple[Optional[Position], Optional[VesselStatic], Optional[float]]:
    """Convert one AISHub record into ``(position, static, current_draught_m)``.

    Any part that cannot be parsed is returned as None.  Values in raw AIS encoding
    (SOG/COG in tenths, draught in decimetres) are detected heuristically and rescaled.
    """
    mmsi = _int(rec.get("MMSI"))
    if not mmsi or mmsi <= 0:
        return None, None, None
    ts = parse_aishub_time(rec.get("TIME"))

    # ---- position ----
    position: Optional[Position] = None
    lat, lon = _num(rec.get("LATITUDE")), _num(rec.get("LONGITUDE"))
    if lat is not None and lon is not None:
        if (abs(lat) > 91 or abs(lon) > 181) and abs(lat) <= 91 * 600_000 and abs(lon) <= 181 * 600_000:
            lat, lon = lat / 600_000.0, lon / 600_000.0  # raw 1/10000-minute encoding
        if abs(lat) <= 90 and abs(lon) <= 180:  # 91 / 181 are AIS "not available" markers
            sog = _num(rec.get("SOG"))
            if sog is None or sog < 0:
                sog = 0.0
            if sog > 102.2:  # raw tenths (1023 = n/a) or n/a marker
                sog = 0.0 if sog in (102.3, 1023.0) else sog / 10.0
            cog = _num(rec.get("COG"))
            if cog is None or cog < 0:
                cog = 0.0
            if cog >= 360.0:
                cog = 0.0 if cog in (360.0, 3600.0) else (cog / 10.0) % 360.0
            heading = _num(rec.get("HEADING"))
            if heading is None or heading < 0 or heading >= HEADING_UNKNOWN:
                heading = None
            nav = _int(rec.get("NAVSTAT"))
            if nav is not None and not 0 <= nav <= 15:
                nav = None
            position = Position(mmsi=mmsi, ts=ts, lat=lat, lon=lon, sog_kn=round(sog, 2), cog_deg=round(cog, 1),
                                heading_deg=heading, nav_status=nav, draught_m=None, source=source)

    # ---- static ----
    a, b, c, d = (_num(rec.get(k)) or 0.0 for k in ("A", "B", "C", "D"))
    length = a + b if (a + b) > 0 else None
    beam = c + d if (c + d) > 0 else None
    imo = _int(rec.get("IMO"))
    if imo is not None and imo <= 0:
        imo = None
    ship_type = _int(rec.get("TYPE"))
    if ship_type is not None and ship_type <= 0:
        ship_type = None
    draught = _num(rec.get("DRAUGHT"))
    if draught is not None:
        if draught > 30:  # decimetres
            draught /= 10.0
        if draught <= 0 or draught > 30:
            draught = None
    static = VesselStatic(mmsi=mmsi, imo=imo, name=_text(rec.get("NAME")), ship_type=oil_type(ship_type, length, beam, draught),
                          length_m=length, beam_m=beam, destination=_text(rec.get("DEST")) or None,
                          eta=parse_aishub_eta(rec.get("ETA")), updated_at=ts)
    return position, static, draught


def parse_aishub_response(payload: Any) -> list[dict[str, Any]]:
    """Extract the record list from any of AISHub's response shapes; raise on API error."""
    if isinstance(payload, dict):
        if payload.get("ERROR"):
            raise RuntimeError(f"aishub error: {payload.get('ERROR_MESSAGE', 'unknown error')}")
        for k in ("RECORDS", "records", "data"):
            if isinstance(payload.get(k), list):
                return [r for r in payload[k] if isinstance(r, dict)]
        return []
    if isinstance(payload, list):
        if payload and isinstance(payload[0], dict) and "ERROR" in payload[0]:
            head = payload[0]
            if head.get("ERROR"):
                raise RuntimeError(f"aishub error: {head.get('ERROR_MESSAGE', 'unknown error')}")
            records = payload[1] if len(payload) > 1 and isinstance(payload[1], list) else []
            return [r for r in records if isinstance(r, dict)]
        return [r for r in payload if isinstance(r, dict)]
    return []


# --------------------------------------------------------------------------------------
# Connector
# --------------------------------------------------------------------------------------
class AISHubConnector(Connector):
    """Polls AISHub once a minute and persists/publishes tanker positions and statics."""

    name = "aishub"
    kind = "ais"
    requires_key = True
    key_names = ("aishub_username",)
    monthly_cost_usd = 0.0

    url: str = AISHUB_URL
    request_timeout: float = 45.0

    def __init__(self) -> None:
        super().__init__()
        self.gate = TankerGate(ttl_seconds=600.0)
        self.stats = {"polls": 0, "records": 0, "tanker_positions": 0, "statics": 0, "parse_errors": 0}
        self._last_poll_ts: dict[int, datetime] = {}  # dedupe: AISHub repeats unchanged records

    # ---- config ----
    def poll_seconds(self) -> float:
        try:
            v = float(settings.get("connectors.aishub.poll_seconds", MIN_POLL_SECONDS))
        except (TypeError, ValueError):
            v = MIN_POLL_SECONDS
        return max(v, MIN_POLL_SECONDS)

    def params(self, username: Optional[str] = None) -> dict[str, str]:
        return {"username": username if username is not None else settings.key("aishub_username"),
                "format": "1", "output": "json", "compress": "0"}

    # ---- processing (no network; unit-testable) ----
    async def process_records(self, records: list[dict[str, Any]], persist: bool = True) -> list[tuple[str, Any]]:
        """Run the tanker filter over a poll's records, persist, publish. Returns published events."""
        events: list[tuple[str, Any]] = []
        now = time.monotonic()
        statics: dict[int, VesselStatic] = {}
        positions: list[Position] = []
        for rec in records:
            self.stats["records"] += 1
            pos, static, draught = parse_aishub_record(rec)
            if static is None:
                self.stats["parse_errors"] += 1
                continue
            released = self.gate.on_static(static, draught, now)
            tanker = is_tanker(static.ship_type)
            if tanker:
                enriched = enrich(static)
                statics[static.mmsi] = enriched
                events.append(("static", enriched))
                positions.extend(released)
            if pos is not None:
                last = self._last_poll_ts.get(pos.mmsi)
                if last is not None and pos.ts <= last:
                    continue  # unchanged since the previous poll
                out = self.gate.on_position(pos, now)
                if out is not None:
                    self._last_poll_ts[pos.mmsi] = pos.ts
                    positions.append(out)
        events.extend(("position", p) for p in positions)
        self.stats["statics"] += len(statics)
        self.stats["tanker_positions"] += len(positions)
        if persist and (statics or positions):
            db = await get_db()
            for s in statics.values():
                await db.upsert_vessel(s)
            if positions:
                await db.add_positions(positions)
        for topic, data in events:
            await bus.publish(topic, data)
        if events:
            self.mark_live(len(events))
        self.gate.expire(now)
        return events

    # ---- network ----
    async def fetch(self, client: Any = None) -> list[dict[str, Any]]:
        """One HTTP poll; returns the parsed record list (raises on HTTP/API error)."""
        if httpx is None:  # pragma: no cover
            raise RuntimeError("httpx is not installed")
        own = client is None
        client = client or httpx.AsyncClient(timeout=self.request_timeout)
        try:
            resp = await client.get(self.url, params=self.params(),
                                    headers={"User-Agent": "TankerWatch/1.0"})
            resp.raise_for_status()
            try:
                payload = resp.json()
            except ValueError as e:
                raise RuntimeError(f"aishub returned non-JSON ({resp.text[:120]!r})") from e
            return parse_aishub_response(payload)
        finally:
            if own:
                await client.aclose()

    async def run(self) -> None:
        """Poll until stopped. Errors raise so the base class applies backoff."""
        if not settings.key("aishub_username"):
            raise RuntimeError("aishub username missing")
        if httpx is None:  # pragma: no cover
            raise RuntimeError("httpx is not installed")
        async with httpx.AsyncClient(timeout=self.request_timeout) as client:
            while not self._stop.is_set():
                started = time.monotonic()
                records = await self.fetch(client)
                self.stats["polls"] += 1
                events = await self.process_records(records)
                if not events and self.status.state != "live":
                    await self._set("connecting", f"polled {len(records)} records, no tankers yet")
                wait = max(self.poll_seconds() - (time.monotonic() - started), 1.0)
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=wait)
                except asyncio.TimeoutError:
                    pass

    async def test(self) -> tuple[bool, str]:
        """Single poll; reports record count and how many were tankers."""
        if not self.key_present():
            return False, "missing key: aishub_username"
        try:
            records = await self.fetch()
        except Exception as e:  # noqa: BLE001
            return False, f"{type(e).__name__}: {e}"
        tankers = sum(1 for r in records if is_tanker(_int(r.get("TYPE"))))
        return True, f"ok: {len(records)} records, {tankers} tankers"


CONNECTOR_CLASS = AISHubConnector

__all__ = ["AISHubConnector", "CONNECTOR_CLASS", "parse_aishub_record", "parse_aishub_response",
           "parse_aishub_time", "parse_aishub_eta", "AISHUB_URL", "MIN_POLL_SECONDS"]
