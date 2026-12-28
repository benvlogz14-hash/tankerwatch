"""ADS-B aircraft feed: OpenSky Network (free, optional OAuth2) + adsb.lol (free, no key).

Both sources are polled on a timer, parsed into :class:`~tankerwatch.models.Aircraft`
records, de-duplicated by ICAO24 hex address, upserted into the database and published on
the event bus as one batched ``'aircraft'`` message per poll. Each poll also records the
total aircraft count (``db.record_aircraft_count``) which feeds the jet-fuel demand proxy.

Budget notes
------------
* OpenSky anonymous: 400 credits/day; one ``/states/all`` call for the whole world costs
  4 credits, i.e. 100 calls/day, so anonymous polling is spaced ``86400 * 4 / 400 = 864 s``
  apart (the interval is *derived* from the budget, see ``OPENSKY_ANON_INTERVAL_S``). The
  request meter is persisted in kv (``flights:opensky_meter``) so a restart does not reset the
  quota. With an OAuth2 client (``keys.opensky_client_id`` / ``keys.opensky_client_secret``)
  the budget is 4000+/day and we poll every 60 s.
* adsb.lol has no published hard limit; we poll a fixed list of hub points (default 12,
  radius 250 nm) each cycle.

No network access happens at import time.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

import httpx

from ..bus import bus
from ..config import settings
from ..db import get_db
from ..models import Aircraft, utcnow
from .base import Connector

log = logging.getLogger("tankerwatch.ingest.flights")

OPENSKY_STATES_URL = "https://opensky-network.org/api/states/all"
OPENSKY_TOKEN_URL = "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token"
ADSBLOL_POINT_URL = "https://api.adsb.lol/v2/point/{lat}/{lon}/{radius_nm}"

OPENSKY_AUTH_INTERVAL_S = 60.0
OPENSKY_ANON_DAILY_CREDITS = 400
OPENSKY_CREDITS_PER_CALL = 4
#: Anonymous spacing derived from the budget: 400 credits/day at 4 credits per world call = 100 calls/day
#: = one call every 864 s, so the quota lasts the whole day instead of running dry after ~8 hours.
OPENSKY_ANON_INTERVAL_S = 86400.0 * OPENSKY_CREDITS_PER_CALL / OPENSKY_ANON_DAILY_CREDITS
OPENSKY_METER_KV = "flights:opensky_meter"
ADSBLOL_DEFAULT_RADIUS_NM = 250
HTTP_TIMEOUT_S = 25.0

# Default adsb.lol sample points: busy hubs / regions relevant to jet-fuel demand.
# (name, lat, lon)
DEFAULT_HUBS: tuple[tuple[str, float, float], ...] = (
    ("New York / US NE", 40.64, -73.78),
    ("Chicago / US Midwest", 41.97, -87.90),
    ("Dallas / US South", 32.90, -97.04),
    ("Los Angeles / US West", 33.94, -118.41),
    ("Houston / US Gulf", 29.98, -95.34),
    ("London / NW Europe", 51.47, -0.46),
    ("Frankfurt / C Europe", 50.04, 8.57),
    ("Istanbul / E Med", 41.26, 28.74),
    ("Dubai / Gulf", 25.25, 55.36),
    ("Delhi / S Asia", 28.57, 77.10),
    ("Singapore / SE Asia", 1.36, 103.99),
    ("Tokyo / NE Asia", 35.55, 139.78),
    ("Shanghai / E China", 31.14, 121.81),
    ("Sao Paulo / S America", -23.43, -46.47),
)

FT_TO_M = 0.3048
KN_TO_MS = 0.514444


class RequestMeter:
    """In-memory HTTP request counter with a rolling 24 h window and a lifetime total.

    Shared by the free-tier connectors so that every ``status.detail`` can show a
    ``req/day`` figure against the provider's budget.
    """

    def __init__(self, daily_budget: Optional[int] = None) -> None:
        self.total = 0
        self.daily_budget = daily_budget
        self._window: deque[float] = deque()

    def hit(self, n: int = 1, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        for _ in range(n):
            self._window.append(now)
        self.total += n
        self._trim(now)

    def _trim(self, now: float) -> None:
        cutoff = now - 86400.0
        while self._window and self._window[0] < cutoff:
            self._window.popleft()

    def per_day(self, now: Optional[float] = None) -> int:
        self._trim(time.time() if now is None else now)
        return len(self._window)

    def remaining(self, now: Optional[float] = None) -> Optional[int]:
        if self.daily_budget is None:
            return None
        return max(0, self.daily_budget - self.per_day(now))

    def exhausted(self, now: Optional[float] = None) -> bool:
        rem = self.remaining(now)
        return rem is not None and rem <= 0

    def summary(self) -> str:
        if self.daily_budget is None:
            return f"{self.per_day()} req/day"
        return f"{self.per_day()}/{self.daily_budget} req/day"

    # --- persistence (so a restart does not reset a provider's daily quota) ---
    def dump(self, now: Optional[float] = None) -> str:
        self._trim(time.time() if now is None else now)
        return json.dumps({"total": self.total, "window": [round(t, 1) for t in self._window]})

    def load(self, raw: Optional[str], now: Optional[float] = None) -> None:
        if not raw:
            return
        try:
            d = json.loads(raw)
            window = [float(t) for t in d.get("window", [])]
            self.total = max(self.total, int(d.get("total", 0)))
        except (TypeError, ValueError, AttributeError):
            return
        now = time.time() if now is None else now
        merged = sorted(list(self._window) + [t for t in window if t <= now + 60])
        self._window = deque(merged)
        self._trim(now)


# ----------------------------------------------------------------------------- parsing

def _f(v: Any) -> Optional[float]:
    """Coerce a JSON scalar to float, returning None for null / non-numeric."""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _valid_latlon(lat: Optional[float], lon: Optional[float]) -> bool:
    return lat is not None and lon is not None and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0


def parse_opensky_states(payload: dict[str, Any], ts: Optional[datetime] = None) -> list[Aircraft]:
    """Parse an OpenSky ``/states/all`` response into Aircraft records.

    State vector indices: 0 icao24, 1 callsign, 3 time_position, 4 last_contact, 5 lon, 6 lat,
    7 baro_altitude (m), 8 on_ground, 9 velocity (m/s), 10 true_track (deg). Rows without a
    position are skipped.
    """
    out: list[Aircraft] = []
    states = (payload or {}).get("states") or []
    default_ts = ts or _ts_from_epoch((payload or {}).get("time")) or utcnow()
    for st in states:
        if not isinstance(st, (list, tuple)) or len(st) < 11:
            continue
        lon, lat = _f(st[5]), _f(st[6])
        if not _valid_latlon(lat, lon):
            continue
        icao = str(st[0] or "").strip().lower()
        if not icao:
            continue
        callsign = (st[1] or "").strip() or None
        row_ts = _ts_from_epoch(st[3] if len(st) > 3 else None) or _ts_from_epoch(st[4] if len(st) > 4 else None) or default_ts
        out.append(Aircraft(
            icao24=icao, callsign=callsign, ts=row_ts, lat=lat, lon=lon,  # type: ignore[arg-type]
            alt_m=_f(st[7]), velocity_ms=_f(st[9]), heading_deg=_f(st[10]),
            on_ground=bool(st[8]), source="opensky",
        ))
    return out


def parse_adsblol(payload: dict[str, Any], ts: Optional[datetime] = None) -> list[Aircraft]:
    """Parse an adsb.lol ``/v2/point`` response ``{"ac":[...]}`` into Aircraft records.

    adsb.lol uses readsb field names: ``hex``, ``flight``, ``lat``, ``lon``, ``alt_baro``
    (feet, or the string ``"ground"``), ``gs`` (knots), ``track`` (deg). Units are converted
    to metres and m/s.
    """
    out: list[Aircraft] = []
    default_ts = ts or _ts_from_epoch((payload or {}).get("now"), millis=True) or utcnow()
    for ac in (payload or {}).get("ac") or []:
        if not isinstance(ac, dict):
            continue
        lat, lon = _f(ac.get("lat")), _f(ac.get("lon"))
        if not _valid_latlon(lat, lon):
            continue
        icao = str(ac.get("hex") or "").strip().lower()
        if not icao:
            continue
        alt_raw = ac.get("alt_baro")
        on_ground = isinstance(alt_raw, str) and alt_raw.lower() == "ground"
        alt_ft = None if on_ground else _f(alt_raw)
        if alt_ft is None and not on_ground:
            alt_ft = _f(ac.get("alt_geom"))
        gs_kn = _f(ac.get("gs"))
        callsign = str(ac.get("flight") or "").strip() or None
        out.append(Aircraft(
            icao24=icao, callsign=callsign, ts=default_ts, lat=lat, lon=lon,  # type: ignore[arg-type]
            alt_m=None if alt_ft is None else round(alt_ft * FT_TO_M, 1),
            velocity_ms=None if gs_kn is None else round(gs_kn * KN_TO_MS, 2),
            heading_deg=_f(ac.get("track")), on_ground=on_ground, source="adsblol",
        ))
    return out


def dedupe_aircraft(rows: Iterable[Aircraft]) -> list[Aircraft]:
    """Collapse duplicates by ``icao24``, keeping the most recent timestamp.

    On an exact timestamp tie the first-seen record wins, so callers should pass their
    preferred source first.
    """
    best: dict[str, Aircraft] = {}
    for a in rows:
        cur = best.get(a.icao24)
        if cur is None or a.ts > cur.ts:
            best[a.icao24] = a
    return list(best.values())


def _ts_from_epoch(v: Any, millis: bool = False) -> Optional[datetime]:
    f = _f(v)
    if f is None or f <= 0:
        return None
    if millis:
        f /= 1000.0
    try:
        return datetime.fromtimestamp(f, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


# ----------------------------------------------------------------------------- connector

class FlightsConnector(Connector):
    """Polls OpenSky and/or adsb.lol for live aircraft positions.

    Config (``connectors.flights``):
      * ``sources``: list containing ``'opensky'`` and/or ``'adsblol'`` (default both)
      * ``poll_seconds``: base loop interval (default 60)
      * ``adsblol_points``: list of ``[lat, lon]`` hub points (default :data:`DEFAULT_HUBS`)
      * ``adsblol_radius_nm``: search radius per point (default 250)
    Keys (optional): ``opensky_client_id`` / ``opensky_client_secret`` for the higher budget.
    """

    name = "flights"
    kind = "flights"
    requires_key = False
    key_names = ("opensky_client_id", "opensky_client_secret")
    monthly_cost_usd = 0.0

    def __init__(self) -> None:
        super().__init__()
        self.opensky_meter = RequestMeter(daily_budget=OPENSKY_ANON_DAILY_CREDITS // OPENSKY_CREDITS_PER_CALL)
        self.adsblol_meter = RequestMeter(daily_budget=None)
        self.requests = RequestMeter(daily_budget=None)   # all requests, all sources
        self._token: Optional[str] = None
        self._token_expires_at: float = 0.0
        self._next_opensky_at: float = 0.0
        self._meter_loaded = False
        self.last_count: int = 0
        self.last_poll_at: Optional[datetime] = None

    # --- config helpers ---
    @property
    def sources(self) -> list[str]:
        src = settings.get("connectors.flights.sources", ["opensky", "adsblol"]) or []
        if isinstance(src, str):
            src = [s.strip() for s in src.split(",") if s.strip()]
        return [str(s).lower() for s in src]

    @property
    def poll_seconds(self) -> float:
        try:
            return max(10.0, float(settings.get("connectors.flights.poll_seconds", 60)))
        except (TypeError, ValueError):
            return 60.0

    def opensky_authenticated(self) -> bool:
        return settings.has_key("opensky_client_id", "opensky_client_secret")

    def opensky_interval(self) -> float:
        """60 s with OAuth credentials; anonymous: the budget-derived ``OPENSKY_ANON_INTERVAL_S`` (864 s)."""
        return OPENSKY_AUTH_INTERVAL_S if self.opensky_authenticated() else OPENSKY_ANON_INTERVAL_S

    async def load_meter(self, db) -> None:
        """Restore the OpenSky request window from kv (once per process)."""
        if self._meter_loaded:
            return
        self._meter_loaded = True
        try:
            self.opensky_meter.load(await db.get_kv(OPENSKY_METER_KV))
        except Exception as e:  # noqa: BLE001
            log.debug("opensky meter restore failed: %s", e)

    async def save_meter(self, db) -> None:
        try:
            await db.set_kv(OPENSKY_METER_KV, self.opensky_meter.dump())
        except Exception as e:  # noqa: BLE001
            log.debug("opensky meter persist failed: %s", e)

    def hub_points(self) -> list[tuple[float, float]]:
        pts = settings.get("connectors.flights.adsblol_points")
        out: list[tuple[float, float]] = []
        if isinstance(pts, list):
            for p in pts:
                try:
                    if isinstance(p, dict):
                        lat, lon = float(p["lat"]), float(p["lon"])
                    else:
                        lat, lon = float(p[0]), float(p[1])
                except (KeyError, IndexError, TypeError, ValueError):
                    continue
                if _valid_latlon(lat, lon):
                    out.append((lat, lon))
        if not out:
            out = [(lat, lon) for _, lat, lon in DEFAULT_HUBS]
        return out

    def hub_radius_nm(self) -> int:
        try:
            return int(settings.get("connectors.flights.adsblol_radius_nm", ADSBLOL_DEFAULT_RADIUS_NM))
        except (TypeError, ValueError):
            return ADSBLOL_DEFAULT_RADIUS_NM

    def key_present(self) -> bool:  # anonymous access is fine; keys only raise the budget
        return True

    # --- HTTP ---
    async def _get_json(self, client: httpx.AsyncClient, url: str, *, headers: Optional[dict[str, str]] = None,
                        params: Optional[dict[str, Any]] = None, meter: Optional[RequestMeter] = None) -> Any:
        """GET and decode JSON, counting the request. Tests monkeypatch this method."""
        self.requests.hit()
        if meter is not None:
            meter.hit()
        r = await client.get(url, headers=headers, params=params, timeout=HTTP_TIMEOUT_S)
        r.raise_for_status()
        return r.json()

    async def _opensky_token(self, client: httpx.AsyncClient) -> Optional[str]:
        """Fetch (and cache) an OAuth2 client-credentials token; None when anonymous."""
        if not self.opensky_authenticated():
            return None
        if self._token and time.time() < self._token_expires_at - 30:
            return self._token
        data = {"grant_type": "client_credentials",
                "client_id": settings.key("opensky_client_id"),
                "client_secret": settings.key("opensky_client_secret")}
        self.requests.hit()
        r = await client.post(OPENSKY_TOKEN_URL, data=data, timeout=HTTP_TIMEOUT_S)
        r.raise_for_status()
        body = r.json()
        self._token = str(body.get("access_token") or "")
        self._token_expires_at = time.time() + float(body.get("expires_in") or 1800)
        return self._token or None

    async def fetch_opensky(self, client: httpx.AsyncClient) -> list[Aircraft]:
        """One world-wide ``/states/all`` call (skipped when the anonymous budget is spent)."""
        if not self.opensky_authenticated() and self.opensky_meter.exhausted():
            log.info("opensky anonymous budget exhausted for today; skipping")
            return []
        headers: dict[str, str] = {}
        try:
            token = await self._opensky_token(client)
        except Exception as e:  # noqa: BLE001 - fall back to anonymous
            log.warning("opensky token fetch failed (%s); using anonymous access", e)
            token = None
        if token:
            headers["Authorization"] = f"Bearer {token}"
        payload = await self._get_json(client, OPENSKY_STATES_URL, headers=headers, meter=self.opensky_meter)
        return parse_opensky_states(payload)

    async def fetch_adsblol(self, client: httpx.AsyncClient) -> list[Aircraft]:
        """Query every hub point; one failing point does not fail the batch."""
        rows: list[Aircraft] = []
        radius = self.hub_radius_nm()
        ok = 0
        for lat, lon in self.hub_points():
            url = ADSBLOL_POINT_URL.format(lat=f"{lat:.4f}", lon=f"{lon:.4f}", radius_nm=radius)
            try:
                payload = await self._get_json(client, url, meter=self.adsblol_meter)
            except Exception as e:  # noqa: BLE001
                log.debug("adsb.lol point %.2f,%.2f failed: %s", lat, lon, e)
                continue
            ok += 1
            rows.extend(parse_adsblol(payload))
        if ok == 0 and self.hub_points():
            raise RuntimeError("adsb.lol: every hub point request failed")
        return rows

    # --- one poll cycle ---
    async def poll(self, client: Optional[httpx.AsyncClient] = None, db=None) -> list[Aircraft]:
        """Fetch all enabled sources, dedupe, persist, publish. Returns the merged batch."""
        own_client = client is None
        client = client or httpx.AsyncClient(headers={"User-Agent": "TankerWatch/0.1 (+ads-b feed)"})
        try:
            batch: list[Aircraft] = []
            srcs = self.sources
            errors: list[str] = []
            now_m = time.monotonic()
            db = db or await get_db()
            if "opensky" in srcs and now_m >= self._next_opensky_at:
                await self.load_meter(db)
                hits_before = self.opensky_meter.total
                try:
                    batch.extend(await self.fetch_opensky(client))
                    self._next_opensky_at = now_m + self.opensky_interval()
                except Exception as e:  # noqa: BLE001
                    errors.append(f"opensky: {type(e).__name__}")
                    log.warning("opensky fetch failed: %s", e)
                    self._next_opensky_at = now_m + self.opensky_interval()
                if self.opensky_meter.total != hits_before:
                    await self.save_meter(db)
            if "adsblol" in srcs:
                try:
                    batch.extend(await self.fetch_adsblol(client))
                except Exception as e:  # noqa: BLE001
                    errors.append(f"adsblol: {type(e).__name__}")
                    log.warning("adsb.lol fetch failed: %s", e)
            if errors and not batch:
                raise RuntimeError("; ".join(errors))
            merged = dedupe_aircraft(batch)
            now = utcnow()
            if merged:
                await db.upsert_aircraft(merged)
            await db.record_aircraft_count(now, len(merged))
            self.last_count = len(merged)
            self.last_poll_at = now
            if merged:
                self.mark_live(len(merged))
                await bus.publish("aircraft", merged)
            self.status.detail = self._detail(errors)
            await bus.publish("status", self.status)
            return merged
        finally:
            if own_client:
                await client.aclose()

    def _detail(self, errors: Optional[list[str]] = None) -> str:
        parts = [f"{self.last_count} aircraft", f"{self.requests.per_day()} req/day"]
        if "opensky" in self.sources:
            mode = "auth" if self.opensky_authenticated() else "anon"
            parts.append(f"opensky[{mode}] {self.opensky_meter.summary()}")
        if "adsblol" in self.sources:
            parts.append(f"adsb.lol {self.adsblol_meter.summary()}")
        if errors:
            parts.append("errors: " + ", ".join(errors))
        return " · ".join(parts)

    # --- lifecycle ---
    async def run(self) -> None:
        async with httpx.AsyncClient(headers={"User-Agent": "TankerWatch/0.1 (+ads-b feed)"}) as client:
            while not self._stop.is_set():
                await self.poll(client)
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=self.poll_seconds)
                except asyncio.TimeoutError:
                    pass

    async def test(self) -> tuple[bool, str]:
        """Hit the cheapest endpoint for the first configured source and report."""
        srcs = self.sources or ["adsblol"]
        try:
            async with httpx.AsyncClient(headers={"User-Agent": "TankerWatch/0.1"}) as client:
                if "adsblol" in srcs:
                    lat, lon = self.hub_points()[0]
                    payload = await self._get_json(client, ADSBLOL_POINT_URL.format(lat=lat, lon=lon, radius_nm=50),
                                                   meter=self.adsblol_meter)
                    n = len(parse_adsblol(payload))
                    return True, f"adsb.lol OK: {n} aircraft near {lat:.1f},{lon:.1f}"
                rows = await self.fetch_opensky(client)
                mode = "authenticated" if self.opensky_authenticated() else "anonymous"
                return True, f"OpenSky OK ({mode}): {len(rows)} aircraft"
        except Exception as e:  # noqa: BLE001
            return False, f"{type(e).__name__}: {e}"


CONNECTOR_CLASS = FlightsConnector
