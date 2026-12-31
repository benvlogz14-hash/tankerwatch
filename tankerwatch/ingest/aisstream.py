"""AISStream.io websocket connector (free, API key required).

Protocol: open ``wss://stream.aisstream.io/v0/stream``, send one JSON subscription

    {"APIKey": key, "BoundingBoxes": [[[-90,-180],[90,180]]],
     "FilterMessageTypes": ["PositionReport", "ShipStaticData"]}

and then receive one JSON object per AIS message::

    {"MessageType": "PositionReport",
     "MetaData": {"MMSI": 123, "ShipName": "X", "latitude": 1.0, "longitude": 2.0,
                  "time_utc": "2024-01-01 12:00:00.123456789 +0000 UTC"},
     "Message": {"PositionReport": {"Sog": 12.1, "Cog": 180.0, "TrueHeading": 511, "NavigationalStatus": 0}}}

    {"MessageType": "ShipStaticData", "MetaData": {...},
     "Message": {"ShipStaticData": {"ImoNumber": 9000000, "Type": 80, "Dimension": {"A":..,"B":..,"C":..,"D":..},
                 "MaximumStaticDraught": 14.2, "Destination": "ROTTERDAM",
                 "Eta": {"Month": 1, "Day": 15, "Hour": 12, "Minute": 0}, "Name": "X"}}}

Only tankers (AIS type 80-89) are persisted/published.  Because the position report of a
ship usually arrives before its static report, positions for MMSIs of unknown type are
buffered (last position per MMSI, up to 10 minutes) and released once the type is known.

DB writes are batched (every 2 s or 200 rows).  Bus topics: ``position``, ``static``.

Every position goes on the bus, so the map moves with each message, but only a thinned track is
stored (`TrackThinner`): the world feed averages about 300 messages a second, and storing them all
would grow the database by hundreds of MB a day and slow every map request.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from ..bus import bus
from ..config import settings
from ..db import get_db
from ..models import Position, VesselStatic, utcnow
from ..analytics.gas_count import PierWatch
from ..analytics.wednesday import AREAS
from ..trading.pulse import PLACES
from .base import Connector
from .heard import HeardCount
from .vessel_specs import enrich, is_tanker
from .vessel_specs import oil_type

log = logging.getLogger("tankerwatch.ingest.aisstream")

AISSTREAM_URL = "wss://stream.aisstream.io/v0/stream"
WORLD_BOX: list[list[list[float]]] = [[[-90.0, -180.0], [90.0, 180.0]]]
MESSAGE_TYPES = ["PositionReport", "ShipStaticData"]

HEADING_UNKNOWN = 511
SOG_UNAVAILABLE = 102.3
COG_UNAVAILABLE = 360.0

# "2024-01-01 12:00:00.123456789 +0000 UTC"  (Go time.Time String() format)
_GO_TIME_RE = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})[ T](?P<time>\d{2}:\d{2}:\d{2})(?:\.(?P<frac>\d+))?"
    r"\s*(?P<tz>[+-]\d{2}:?\d{2}|Z)?(?:\s+\w+)?\s*$")


# --------------------------------------------------------------------------------------
# Parsing helpers (pure)
# --------------------------------------------------------------------------------------
def parse_aisstream_time(value: Any, default: Optional[datetime] = None) -> datetime:
    """Parse AISStream's Go-style timestamp into an aware UTC datetime.

    Accepts ``"2024-01-01 12:00:00.123456789 +0000 UTC"`` (nanoseconds are truncated to
    microseconds), plain ISO-8601 strings, and epoch seconds/milliseconds.  Anything
    unparseable returns ``default`` (or now).
    """
    fallback = default or utcnow()
    if value is None:
        return fallback
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e11:  # milliseconds
            ts /= 1000.0
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return fallback
    s = str(value).strip()
    if not s:
        return fallback
    m = _GO_TIME_RE.match(s)
    if m:
        frac = (m.group("frac") or "")[:6].ljust(6, "0")
        tz = m.group("tz") or "+0000"
        if tz == "Z":
            tz = "+0000"
        tz = tz.replace(":", "")
        try:
            dt = datetime.strptime(f"{m.group('date')} {m.group('time')}.{frac} {tz}", "%Y-%m-%d %H:%M:%S.%f %z")
            return dt.astimezone(timezone.utc)
        except ValueError:
            pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return fallback


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def _int(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _clean_text(v: Any) -> str:
    """AIS strings are padded with '@' and spaces."""
    if v is None:
        return ""
    return str(v).replace("@", "").strip()


def parse_eta(eta: Any) -> Optional[str]:
    """AIS ETA {Month, Day, Hour, Minute} -> ``"MM-DD HH:MM"`` (None when all zero/absent)."""
    if not isinstance(eta, dict):
        return None
    month, day = _int(eta.get("Month")) or 0, _int(eta.get("Day")) or 0
    hour, minute = _int(eta.get("Hour")) or 0, _int(eta.get("Minute")) or 0
    if month == 0 and day == 0:
        return None
    hh = f"{hour:02d}" if 0 <= hour < 24 else "--"
    mm = f"{minute:02d}" if 0 <= minute < 60 else "--"
    return f"{month:02d}-{day:02d} {hh}:{mm}"


def parse_position_report(msg: dict[str, Any], source: str = "aisstream") -> Optional[Position]:
    """Convert an AISStream PositionReport envelope into a `Position` (None if unusable)."""
    meta = msg.get("MetaData") or {}
    body = (msg.get("Message") or {}).get("PositionReport") or {}
    mmsi = _int(meta.get("MMSI")) or _int(body.get("UserID"))
    if not mmsi or mmsi <= 0:
        return None
    lat = _num(meta.get("latitude", body.get("Latitude")))
    lon = _num(meta.get("longitude", body.get("Longitude")))
    if lat is None or lon is None or abs(lat) > 90 or abs(lon) > 180:
        return None
    sog = _num(body.get("Sog"))
    if sog is None or sog < 0 or sog >= SOG_UNAVAILABLE:
        sog = 0.0
    cog = _num(body.get("Cog"))
    if cog is None or cog < 0 or cog >= COG_UNAVAILABLE:
        cog = 0.0
    heading = _num(body.get("TrueHeading"))
    if heading is None or heading >= HEADING_UNKNOWN or heading < 0:
        heading = None
    nav = _int(body.get("NavigationalStatus"))
    if nav is not None and not 0 <= nav <= 15:
        nav = None
    return Position(mmsi=mmsi, ts=parse_aisstream_time(meta.get("time_utc")), lat=lat, lon=lon,
                    sog_kn=round(sog, 2), cog_deg=round(cog, 1), heading_deg=heading, nav_status=nav,
                    draught_m=None, source=source)


def parse_ship_static(msg: dict[str, Any]) -> tuple[Optional[VesselStatic], Optional[float]]:
    """Convert an AISStream ShipStaticData envelope.

    Returns ``(static, current_draught_m)``.  AIS "MaximumStaticDraught" is the *current*
    manually-entered draught, not the design draught, so it is returned separately and the
    caller attaches it to subsequent positions.  `design_draught_m` is left for `enrich()`.
    """
    meta = msg.get("MetaData") or {}
    body = (msg.get("Message") or {}).get("ShipStaticData") or {}
    mmsi = _int(meta.get("MMSI")) or _int(body.get("UserID"))
    if not mmsi or mmsi <= 0:
        return None, None
    dim = body.get("Dimension") or {}
    a, b, c, d = (_num(dim.get(k)) or 0.0 for k in ("A", "B", "C", "D"))
    length = a + b if (a + b) > 0 else None
    beam = c + d if (c + d) > 0 else None
    imo = _int(body.get("ImoNumber"))
    if imo is not None and imo <= 0:
        imo = None
    draught = _num(body.get("MaximumStaticDraught"))
    if draught is not None and (draught <= 0 or draught > 30):
        draught = None
    name = _clean_text(body.get("Name")) or _clean_text(meta.get("ShipName"))
    dest = _clean_text(body.get("Destination")) or None
    static = VesselStatic(mmsi=mmsi, imo=imo, name=name, ship_type=oil_type(_int(body.get("Type")), length, beam, draught),
                          length_m=length, beam_m=beam, dwt_t=None, destination=dest,
                          eta=parse_eta(body.get("Eta")), updated_at=parse_aisstream_time(meta.get("time_utc")))
    return static, draught


def bounding_boxes_from_config(value: Any) -> list[list[list[float]]]:
    """Translate the ``connectors.aisstream.bounding_boxes`` setting into AISStream boxes.

    ``"world"`` / empty -> the whole globe; otherwise a list of ``[[lat1,lon1],[lat2,lon2]]``
    pairs is validated and returned.  Malformed entries are skipped; if nothing survives the
    world box is used so the stream never silently subscribes to nothing.
    """
    if not value or (isinstance(value, str) and value.strip().lower() == "world"):
        return [list(map(list, WORLD_BOX[0]))]
    boxes: list[list[list[float]]] = []
    if isinstance(value, (list, tuple)):
        for box in value:
            try:
                (lat1, lon1), (lat2, lon2) = box  # type: ignore[misc]
                lat1, lon1, lat2, lon2 = float(lat1), float(lon1), float(lat2), float(lon2)
            except (TypeError, ValueError):
                continue
            if max(abs(lat1), abs(lat2)) > 90 or max(abs(lon1), abs(lon2)) > 180:
                continue
            boxes.append([[min(lat1, lat2), min(lon1, lon2)], [max(lat1, lat2), max(lon1, lon2)]])
    return boxes or [list(map(list, WORLD_BOX[0]))]


# --------------------------------------------------------------------------------------
# Tanker gate: type-aware buffering shared with AISHub
# --------------------------------------------------------------------------------------
class TankerGate:
    """Decides which positions to emit, remembering each MMSI's AIS type.

    * Known tanker (type 80-89): positions pass straight through.
    * Known non-tanker: positions are dropped.
    * Unknown type: the *last* position per MMSI is buffered for up to `ttl_seconds`
      (default 10 min); when the static report arrives and says "tanker", the buffered
      position is released; "not a tanker" discards it.
    Also keeps the last reported current draught per tanker so it can be attached to
    position reports (AIS positions carry no draught).
    """

    def __init__(self, ttl_seconds: float = 600.0, max_pending: int = 50_000, max_types: int = 500_000):
        self.ttl = ttl_seconds
        self.max_pending = max_pending
        self.max_types = max_types
        self.types: dict[int, int] = {}
        self.pending: dict[int, tuple[Position, float]] = {}
        self.draught: dict[int, float] = {}
        self.dropped = 0

    def is_known_tanker(self, mmsi: int) -> bool:
        return is_tanker(self.types.get(mmsi))

    def on_static(self, static: VesselStatic, current_draught_m: Optional[float] = None,
                  now: Optional[float] = None) -> list[Position]:
        """Record the type; return any buffered positions now known to belong to a tanker."""
        now = time.monotonic() if now is None else now
        if static.ship_type is not None:
            if len(self.types) >= self.max_types and static.mmsi not in self.types:
                # Forget an arbitrary old entry (dict preserves insertion order -> oldest first).
                self.types.pop(next(iter(self.types)))
            self.types[static.mmsi] = int(static.ship_type)
        tanker = is_tanker(static.ship_type)
        if tanker and current_draught_m is not None:
            self.draught[static.mmsi] = current_draught_m
        released: list[Position] = []
        if static.ship_type is not None:
            buffered = self.pending.pop(static.mmsi, None)
            if buffered and tanker:
                pos, seen = buffered
                if now - seen <= self.ttl:
                    released.append(self._with_draught(pos))
        return released

    def on_position(self, pos: Position, now: Optional[float] = None) -> Optional[Position]:
        """Return the position to emit (possibly draught-enriched) or None to hold/drop it."""
        now = time.monotonic() if now is None else now
        t = self.types.get(pos.mmsi)
        if t is not None:
            return self._with_draught(pos) if is_tanker(t) else None
        if len(self.pending) >= self.max_pending and pos.mmsi not in self.pending:
            self.expire(now)
            if len(self.pending) >= self.max_pending:
                self.pending.pop(next(iter(self.pending)))
                self.dropped += 1
        self.pending[pos.mmsi] = (pos, now)
        return None

    def expire(self, now: Optional[float] = None) -> int:
        """Drop buffered positions older than the TTL; returns how many were dropped."""
        now = time.monotonic() if now is None else now
        stale = [m for m, (_, seen) in self.pending.items() if now - seen > self.ttl]
        for m in stale:
            del self.pending[m]
        self.dropped += len(stale)
        return len(stale)

    def _with_draught(self, pos: Position) -> Position:
        if pos.draught_m is None and pos.mmsi in self.draught:
            return pos.model_copy(update={"draught_m": self.draught[pos.mmsi]})
        return pos


class TrackThinner:
    """Decides which positions are worth storing: one per ship every `moving` seconds under way and every
    `resting` seconds at rest (50 minutes, so no clock hour stays empty), and always at once when the ship stops, sets off, or changes its draught
    (loading or discharging) or its navigational status. Measured in the ship's own time stamps.
    A ship at anchor swings at up to about a knot, so it only counts as setting off from `START_KN`."""

    STOP_KN = 0.5
    START_KN = 1.5

    def __init__(self, moving: float = 900.0, resting: float = 3000.0) -> None:
        self.moving = moving
        self.resting = resting
        self._last: dict[int, tuple[datetime, tuple[bool, Optional[float], Optional[int]]]] = {}

    def keep(self, pos: Position) -> bool:
        last = self._last.get(pos.mmsi)
        was_moving = last is not None and last[1][0]
        state = (pos.sog_kn >= (self.STOP_KN if was_moving else self.START_KN), pos.draught_m, pos.nav_status)
        if last is not None and last[1] == state:
            gap = (pos.ts - last[0]).total_seconds()
            if 0 <= gap < (self.moving if state[0] else self.resting):
                return False
        self._last[pos.mmsi] = (pos.ts, state)
        return True


# --------------------------------------------------------------------------------------
# Connector
# --------------------------------------------------------------------------------------
class AISStreamConnector(Connector):
    """Streams worldwide AIS from aisstream.io and keeps only tankers."""

    name = "aisstream"
    kind = "ais"
    requires_key = True
    key_names = ("aisstream",)
    monthly_cost_usd = 0.0

    url: str = AISSTREAM_URL
    flush_seconds: float = 2.0
    flush_rows: int = 200
    recv_timeout: float = 90.0     # AISStream goes quiet only when something is wrong
    pending_ttl: float = 600.0

    def __init__(self) -> None:
        super().__init__()
        self.gate = TankerGate(ttl_seconds=self.pending_ttl)
        self.thinner = TrackThinner()
        self.heard = HeardCount({name: p.box for name, p in PLACES.items()} | AREAS)
        self.piers = PierWatch()
        self._pos_batch: list[Position] = []
        self._static_batch: dict[int, VesselStatic] = {}
        self._last_flush = time.monotonic()
        self._flush_lock = asyncio.Lock()
        self.stats = {"received": 0, "positions": 0, "statics": 0, "tanker_positions": 0, "parse_errors": 0}

    # ---- subscription ----
    def subscription(self, key: Optional[str] = None) -> dict[str, Any]:
        """Build the JSON subscription message sent right after connecting."""
        boxes = bounding_boxes_from_config(settings.get("connectors.aisstream.bounding_boxes", "world"))
        return {"APIKey": key if key is not None else settings.key("aisstream"),
                "BoundingBoxes": boxes, "FilterMessageTypes": list(MESSAGE_TYPES)}

    # ---- message handling (no network; unit-testable) ----
    async def handle(self, obj: Any, persist: bool = True) -> list[tuple[str, Any]]:
        """Process one decoded AISStream message.

        Returns the list of ``(topic, model)`` events published on the bus.  With
        ``persist=True`` the models are also queued for the batched DB write.
        """
        events: list[tuple[str, Any]] = []
        if not isinstance(obj, dict):
            return events
        if "error" in obj and "MessageType" not in obj:
            raise RuntimeError(f"aisstream error: {obj.get('error')}")
        self.stats["received"] += 1
        mtype = obj.get("MessageType")
        now = time.monotonic()
        if mtype == "PositionReport":
            pos = parse_position_report(obj)
            if pos is None:
                self.stats["parse_errors"] += 1
                return events
            self.stats["positions"] += 1
            if persist:
                self.heard.add(pos.mmsi, pos.lat, pos.lon, pos.ts)       # every kind of ship, before the tanker gate
                self.piers.add(pos.mmsi, pos.lat, pos.lon, pos.sog_kn, pos.ts)     # gas carriers, which the gate throws away
            out = self.gate.on_position(pos, now)
            if out is not None:
                events.append(("position", out))
        elif mtype == "ShipStaticData":
            static, draught = parse_ship_static(obj)
            if static is None:
                self.stats["parse_errors"] += 1
                return events
            self.stats["statics"] += 1
            self.piers.size(static.mmsi, static.length_m, static.beam_m)
            released = self.gate.on_static(static, draught, now)
            if is_tanker(static.ship_type):
                static = enrich(static)
                events.append(("static", static))
                events.extend(("position", p) for p in released)
        else:
            return events

        for topic, data in events:
            if topic == "position":
                self.stats["tanker_positions"] += 1
                if persist and self.thinner.keep(data):
                    self._pos_batch.append(data)
            elif topic == "static" and persist:
                self._static_batch[data.mmsi] = data
            await bus.publish(topic, data)
        if events:
            self.mark_live(len(events))
        if persist and len(self._pos_batch) >= self.flush_rows:
            await self.flush()
        return events

    async def handle_raw(self, raw: str | bytes, persist: bool = True) -> list[tuple[str, Any]]:
        """Decode a raw websocket frame and hand it to `handle`."""
        try:
            obj = json.loads(raw)
        except (TypeError, ValueError):
            self.stats["parse_errors"] += 1
            return []
        return await self.handle(obj, persist=persist)

    async def flush(self) -> int:
        """Write queued positions/statics to the database. Returns rows written."""
        async with self._flush_lock:
            positions, self._pos_batch = self._pos_batch, []
            statics, self._static_batch = self._static_batch, {}
            self._last_flush = time.monotonic()
            db = await get_db()
            for s in statics.values():
                await db.upsert_vessel(s)
            if positions:
                await db.add_positions(positions)
            await self.heard.store(db)
            await self.piers.store(db)
            return len(positions) + len(statics)

    async def _flusher(self) -> None:
        """Background task: periodic flush + buffer expiry until stopped."""
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.flush_seconds)
            except asyncio.TimeoutError:
                pass
            try:
                await self.flush()
            except Exception:  # noqa: BLE001
                log.exception("aisstream flush failed")
            self.gate.expire()

    # ---- websocket plumbing ----
    async def _connect(self):
        import websockets  # local import: optional at import time, required at run time

        return await websockets.connect(self.url, ping_interval=20, ping_timeout=20, close_timeout=5,
                                        max_size=4 * 1024 * 1024, open_timeout=20)

    async def _recv_loop(self, ws, deadline: Optional[float], persist: bool) -> int:
        """Receive frames until stop/deadline. Returns the number of frames received."""
        n = 0
        while not self._stop.is_set():
            timeout = self.recv_timeout
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                timeout = min(timeout, remaining)
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
            except asyncio.TimeoutError:
                if deadline is not None and time.monotonic() >= deadline:
                    break
                raise RuntimeError(f"no AIS messages for {self.recv_timeout:.0f}s") from None
            n += 1
            await self.handle_raw(raw, persist=persist)
        return n

    async def run(self) -> None:
        """Connect, subscribe, stream until stopped. Raises on failure so the base class backs off."""
        key = settings.key("aisstream")
        if not key:
            raise RuntimeError("aisstream API key missing")
        ws = await self._connect()
        flusher = asyncio.create_task(self._flusher(), name="aisstream:flusher")
        try:
            await ws.send(json.dumps(self.subscription(key)))
            await self._set("connecting", "subscribed, waiting for first message…")
            await self._recv_loop(ws, deadline=None, persist=True)
        finally:
            flusher.cancel()
            try:
                await flusher
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            try:
                await self.flush()
            except Exception:  # noqa: BLE001
                log.exception("aisstream final flush failed")
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass

    async def test(self) -> tuple[bool, str]:
        """Open the stream for ~5 seconds and report how many messages arrived."""
        if not self.key_present():
            return False, "missing API key: aisstream"
        key = settings.key("aisstream")
        probe = AISStreamConnector.__new__(AISStreamConnector)
        Connector.__init__(probe)
        probe.gate = TankerGate(ttl_seconds=self.pending_ttl)
        probe._pos_batch, probe._static_batch = [], {}
        probe._flush_lock = asyncio.Lock()
        probe.stats = dict.fromkeys(self.stats, 0)
        probe.url = self.url
        try:
            ws = await asyncio.wait_for(probe._connect(), timeout=20)
        except Exception as e:  # noqa: BLE001
            return False, f"connect failed: {type(e).__name__}: {e}"
        try:
            await ws.send(json.dumps(probe.subscription(key)))
            n = await probe._recv_loop(ws, deadline=time.monotonic() + 5.0, persist=False)
        except Exception as e:  # noqa: BLE001
            return False, f"{type(e).__name__}: {e}"
        finally:
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass
        tankers = probe.stats["tanker_positions"]
        if n == 0:
            return False, "connected but received no messages in 5s (check key / bounding boxes)"
        return True, f"ok: {n} messages in 5s ({probe.stats['positions']} positions, {probe.stats['statics']} statics, {tankers} tanker fixes)"


CONNECTOR_CLASS = AISStreamConnector

__all__ = ["AISStreamConnector", "CONNECTOR_CLASS", "TankerGate", "TrackThinner", "parse_aisstream_time", "parse_position_report",
           "parse_ship_static", "parse_eta", "bounding_boxes_from_config", "AISSTREAM_URL", "WORLD_BOX"]
