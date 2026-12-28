"""Sea-state feed: Open-Meteo marine + forecast APIs (free, no key).

Heavy seas slow tankers regardless of cargo, so the cargo engine needs to know when a low
speed-over-ground is weather, not load. Rather than query per vessel, this connector samples
a coarse grid of ~15 ocean points covering the analytics regions (Persian Gulf, Arabian Sea,
Red Sea, Gulf of Mexico, Caribbean, N/S Atlantic, Med, North Sea, Indian Ocean, Malacca,
S/E China Sea, Pacific NW, Pacific S) every ``poll_seconds`` (default 30 min).

* Marine: ``https://marine-api.open-meteo.com/v1/marine`` -> ``wave_height``, ``wind_wave_height``
* Forecast: ``https://api.open-meteo.com/v1/forecast`` -> ``wind_speed_10m`` (requested in m/s)

Open-Meteo accepts comma-separated latitude/longitude lists, so one poll is two requests.
The latest grid is kept in memory (module level, so analytics can call
:func:`get_conditions` without holding the connector) and snapshotted into the ``kv`` table
as JSON under ``'weather:latest'`` so it survives restarts.

No network access happens at import time.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from ..bus import bus
from ..config import settings
from ..db import get_db
from ..models import utcnow
from .base import Connector
from .flights import RequestMeter

log = logging.getLogger("tankerwatch.ingest.weather")

MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
KV_KEY = "weather:latest"
HTTP_TIMEOUT_S = 30.0

# (name, lat, lon) — open-water points, one per analytics region (plus a few fillers).
SAMPLE_POINTS: tuple[tuple[str, float, float], ...] = (
    ("Persian Gulf", 26.5, 52.5),
    ("Arabian Sea", 18.0, 62.0),
    ("Red Sea", 20.0, 38.5),
    ("Gulf of Mexico", 26.0, -90.0),
    ("Caribbean", 15.0, -70.0),
    ("North Atlantic", 42.0, -35.0),
    ("South Atlantic (W Africa)", 0.0, 2.0),
    ("Mediterranean", 36.0, 16.0),
    ("North Sea", 57.0, 2.5),
    ("Indian Ocean", -10.0, 75.0),
    ("Malacca Strait", 3.0, 100.5),
    ("South China Sea", 12.0, 114.0),
    ("East China Sea", 29.0, 126.0),
    ("Pacific NW", 38.0, 160.0),
    ("Pacific S", -20.0, -140.0),
    ("Bay of Bengal", 12.0, 88.0),
)

KMH_TO_MS = 1.0 / 3.6
KN_TO_MS = 0.514444

# Module-level latest grid: {"ts": iso, "points": [{name, lat, lon, wave_height_m, wind_wave_height_m,
#                                                    wind_speed_ms, sample_ts}]}
_LATEST: dict[str, Any] = {"ts": None, "points": []}


# ----------------------------------------------------------------------------- helpers

def _f(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def _parse_time(s: Any) -> Optional[datetime]:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _pick_hour(hourly: dict[str, Any], var: str, now: Optional[datetime] = None) -> tuple[Optional[float], Optional[datetime]]:
    """Return the value of ``var`` for the hour closest to ``now`` (preferring the last non-null
    value at or before now; else the first non-null after it)."""
    times = hourly.get("time") or []
    vals = hourly.get(var) or []
    now = now or utcnow()
    best_before: tuple[Optional[float], Optional[datetime]] = (None, None)
    first_after: tuple[Optional[float], Optional[datetime]] = (None, None)
    for t, v in zip(times, vals):
        fv = _f(v)
        if fv is None:
            continue
        ts = _parse_time(t)
        if ts is None:
            continue
        if ts <= now:
            best_before = (fv, ts)
        elif first_after[0] is None:
            first_after = (fv, ts)
    return best_before if best_before[0] is not None else first_after


def _as_list(payload: Any) -> list[dict[str, Any]]:
    """Open-Meteo returns a dict for one location and a list for many; normalise to a list."""
    if isinstance(payload, list):
        return [p for p in payload if isinstance(p, dict)]
    if isinstance(payload, dict):
        if payload.get("error"):
            raise ValueError(f"open-meteo error: {payload.get('reason') or payload}")
        return [payload]
    return []


def _wind_to_ms(value: Optional[float], unit: Optional[str]) -> Optional[float]:
    if value is None:
        return None
    u = (unit or "").lower()
    if u in ("m/s", "ms", "m s-1"):
        return value
    if u in ("km/h", "kmh"):
        return value * KMH_TO_MS
    if u in ("kn", "knots", "kt"):
        return value * KN_TO_MS
    if u in ("mp/h", "mph"):
        return value * 0.44704
    return value * KMH_TO_MS  # Open-Meteo default is km/h


def parse_marine(payload: Any, now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """Parse a marine response into ``[{lat, lon, wave_height_m, wind_wave_height_m, sample_ts}]``."""
    out: list[dict[str, Any]] = []
    for loc in _as_list(payload):
        lat, lon = _f(loc.get("latitude")), _f(loc.get("longitude"))
        if lat is None or lon is None:
            continue
        hourly = loc.get("hourly") or {}
        wave, ts = _pick_hour(hourly, "wave_height", now)
        wwave, _ = _pick_hour(hourly, "wind_wave_height", now)
        out.append({"lat": lat, "lon": lon, "wave_height_m": wave, "wind_wave_height_m": wwave,
                    "sample_ts": ts.isoformat() if ts else None})
    return out


def parse_forecast(payload: Any, now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """Parse a forecast response into ``[{lat, lon, wind_speed_ms, sample_ts}]`` (unit-normalised)."""
    out: list[dict[str, Any]] = []
    for loc in _as_list(payload):
        lat, lon = _f(loc.get("latitude")), _f(loc.get("longitude"))
        if lat is None or lon is None:
            continue
        hourly = loc.get("hourly") or {}
        unit = (loc.get("hourly_units") or {}).get("wind_speed_10m")
        wind, ts = _pick_hour(hourly, "wind_speed_10m", now)
        out.append({"lat": lat, "lon": lon, "wind_speed_ms": _wind_to_ms(wind, unit),
                    "sample_ts": ts.isoformat() if ts else None})
    return out


def merge_grid(marine: list[dict[str, Any]], forecast: list[dict[str, Any]],
               points: tuple[tuple[str, float, float], ...] = SAMPLE_POINTS,
               ts: Optional[datetime] = None) -> dict[str, Any]:
    """Join marine + wind results onto the sample points (nearest match, within 2 degrees)."""
    def nearest(rows: list[dict[str, Any]], lat: float, lon: float) -> Optional[dict[str, Any]]:
        best, bd = None, 1e9
        for r in rows:
            d = haversine_km(lat, lon, r["lat"], r["lon"])
            if d < bd:
                best, bd = r, d
        return best if best is not None and bd <= 250.0 else None

    out_pts = []
    for name, lat, lon in points:
        m = nearest(marine, lat, lon) or {}
        w = nearest(forecast, lat, lon) or {}
        out_pts.append({
            "name": name, "lat": lat, "lon": lon,
            "wave_height_m": m.get("wave_height_m"),
            "wind_wave_height_m": m.get("wind_wave_height_m"),
            "wind_speed_ms": w.get("wind_speed_ms"),
            "sample_ts": m.get("sample_ts") or w.get("sample_ts"),
        })
    return {"ts": (ts or utcnow()).isoformat(), "points": out_pts}


def set_latest(grid: dict[str, Any]) -> None:
    """Replace the in-memory grid (used by the connector and by tests)."""
    _LATEST["ts"] = grid.get("ts")
    _LATEST["points"] = list(grid.get("points") or [])


def latest_grid() -> dict[str, Any]:
    return {"ts": _LATEST["ts"], "points": list(_LATEST["points"])}


def get_conditions(lat: float, lon: float) -> dict[str, Any]:
    """Nearest-sample sea state for a position.

    Returns ``{wave_height_m, wind_speed_ms, wind_wave_height_m, sample, distance_km, ts, available}``.
    When no grid has been loaded yet, ``available`` is False and the numeric fields are None.
    """
    pts = _LATEST["points"]
    if not pts:
        return {"wave_height_m": None, "wind_speed_ms": None, "wind_wave_height_m": None,
                "sample": None, "distance_km": None, "ts": None, "available": False}
    best, bd = None, float("inf")
    for p in pts:
        d = haversine_km(lat, lon, p["lat"], p["lon"])
        if d < bd:
            best, bd = p, d
    assert best is not None
    return {"wave_height_m": best.get("wave_height_m"), "wind_speed_ms": best.get("wind_speed_ms"),
            "wind_wave_height_m": best.get("wind_wave_height_m"), "sample": best.get("name"),
            "distance_km": round(bd, 1), "ts": _LATEST["ts"],
            "available": best.get("wave_height_m") is not None or best.get("wind_speed_ms") is not None}


def sea_state_factor(wave_height_m: Optional[float], wind_speed_ms: Optional[float] = None) -> float:
    """Weight (0.4..1.0) for how much a *speed* cue should count toward a cargo estimate.

    Calm (<1.5 m significant wave height) -> 1.0. Tankers lose roughly 1 kn per metre of
    significant wave height above ~2 m, so by 4 m seas a slow SOG says little about cargo
    (factor 0.6) and in 6 m+ seas almost nothing (0.4). Strong wind (>15 m/s) shaves a
    further 10 %.
    """
    f = 1.0
    if wave_height_m is not None:
        if wave_height_m > 1.5:
            f -= min(0.6, (wave_height_m - 1.5) * 0.15)
    if wind_speed_ms is not None and wind_speed_ms > 15.0:
        f -= 0.1
    return max(0.4, min(1.0, f))


async def load_latest(db=None) -> dict[str, Any]:
    """Hydrate the in-memory grid from the kv snapshot (call once at startup)."""
    db = db or await get_db()
    raw = await db.get_kv(KV_KEY)
    if raw:
        try:
            set_latest(json.loads(raw))
        except (ValueError, TypeError):
            log.warning("weather:latest snapshot unreadable; ignoring")
    return latest_grid()


# ----------------------------------------------------------------------------- connector

class WeatherConnector(Connector):
    """Samples Open-Meteo marine + wind on a coarse ocean grid."""

    name = "weather"
    kind = "weather"
    requires_key = False
    key_names = ()
    monthly_cost_usd = 0.0

    def __init__(self, points: tuple[tuple[str, float, float], ...] = SAMPLE_POINTS) -> None:
        super().__init__()
        self.points = points
        self.requests = RequestMeter(daily_budget=None)
        self.last_poll_at: Optional[datetime] = None
        self.last_errors: list[str] = []

    @property
    def poll_seconds(self) -> float:
        try:
            return max(300.0, float(settings.get("connectors.weather.poll_seconds", 1800)))
        except (TypeError, ValueError):
            return 1800.0

    async def _get_json(self, client: httpx.AsyncClient, url: str, *, params: Optional[dict[str, Any]] = None) -> Any:
        """GET + JSON decode with request accounting. Tests monkeypatch this method."""
        self.requests.hit()
        r = await client.get(url, params=params, timeout=HTTP_TIMEOUT_S)
        r.raise_for_status()
        return r.json()

    def _coord_params(self) -> dict[str, str]:
        return {"latitude": ",".join(f"{lat:.3f}" for _, lat, _ in self.points),
                "longitude": ",".join(f"{lon:.3f}" for _, _, lon in self.points)}

    async def fetch_marine(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        params = {**self._coord_params(), "hourly": "wave_height,wind_wave_height", "forecast_days": 1,
                  "timezone": "UTC"}
        return parse_marine(await self._get_json(client, MARINE_URL, params=params))

    async def fetch_wind(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        params = {**self._coord_params(), "hourly": "wind_speed_10m", "forecast_days": 1,
                  "wind_speed_unit": "ms", "timezone": "UTC"}
        return parse_forecast(await self._get_json(client, FORECAST_URL, params=params))

    async def poll(self, client: Optional[httpx.AsyncClient] = None, db=None) -> dict[str, Any]:
        """Fetch both endpoints, merge onto the grid, update memory + kv, publish status."""
        own = client is None
        client = client or httpx.AsyncClient(headers={"User-Agent": "TankerWatch/0.1"})
        errors: list[str] = []
        marine: list[dict[str, Any]] = []
        wind: list[dict[str, Any]] = []
        try:
            try:
                marine = await self.fetch_marine(client)
            except Exception as e:  # noqa: BLE001
                errors.append(f"marine: {type(e).__name__}")
                log.warning("open-meteo marine failed: %s", e)
            try:
                wind = await self.fetch_wind(client)
            except Exception as e:  # noqa: BLE001
                errors.append(f"wind: {type(e).__name__}")
                log.warning("open-meteo forecast failed: %s", e)
            if not marine and not wind:
                raise RuntimeError("; ".join(errors) or "open-meteo returned no locations")
            grid = merge_grid(marine, wind, self.points)
            set_latest(grid)
            db = db or await get_db()
            await db.set_kv(KV_KEY, json.dumps(grid))
            self.last_poll_at = utcnow()
            self.last_errors = errors
            self.mark_live(len(grid["points"]))
            self.status.detail = self._detail(grid, errors)
            await bus.publish("status", self.status)
            return grid
        finally:
            if own:
                await client.aclose()

    def _detail(self, grid: dict[str, Any], errors: Optional[list[str]] = None) -> str:
        waves = [p["wave_height_m"] for p in grid["points"] if p.get("wave_height_m") is not None]
        parts = [f"{len(grid['points'])} samples", f"{self.requests.per_day()} req/day"]
        if waves:
            worst = max(grid["points"], key=lambda p: p.get("wave_height_m") or -1)
            parts.append(f"max wave {max(waves):.1f} m ({worst['name']})")
        if errors:
            parts.append("errors: " + ", ".join(errors))
        return " · ".join(parts)

    def get_conditions(self, lat: float, lon: float) -> dict[str, Any]:
        """Instance alias of the module-level :func:`get_conditions`."""
        return get_conditions(lat, lon)

    async def run(self) -> None:
        await load_latest()
        async with httpx.AsyncClient(headers={"User-Agent": "TankerWatch/0.1"}) as client:
            while not self._stop.is_set():
                await self.poll(client)
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=self.poll_seconds)
                except asyncio.TimeoutError:
                    pass

    async def test(self) -> tuple[bool, str]:
        """One marine call for a single point (Persian Gulf)."""
        name, lat, lon = self.points[0]
        try:
            async with httpx.AsyncClient(headers={"User-Agent": "TankerWatch/0.1"}) as client:
                payload = await self._get_json(client, MARINE_URL, params={
                    "latitude": lat, "longitude": lon, "hourly": "wave_height", "forecast_days": 1, "timezone": "UTC"})
            rows = parse_marine(payload)
            if not rows or rows[0].get("wave_height_m") is None:
                return False, "open-meteo returned no wave data"
            return True, f"Open-Meteo OK: {name} wave {rows[0]['wave_height_m']:.1f} m"
        except Exception as e:  # noqa: BLE001
            return False, f"{type(e).__name__}: {e}"


CONNECTOR_CLASS = WeatherConnector
