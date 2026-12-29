"""FastAPI application: REST API, ``/ws`` live stream and static ``web/`` front-end.

``create_app()`` builds the app; the module-level ``app`` is what ``uvicorn`` and ``app.py`` use.
The lifespan opens the SQLite database, starts the :class:`~tankerwatch.scheduler.Scheduler`
and tears both down on shutdown.

All analytics/trading imports happen lazily inside route handlers so the API boots even while
those modules are missing; such routes answer ``503 {"error": ..., "detail": ...}`` instead.

WebSocket protocol (``/ws``): every frame is ``{"topic": str, "data": ...}``. High-volume topics
(``position``, ``aircraft``, ``cargo``) are coalesced for up to one second and delivered as a
JSON array in ``data``; all other topics (``price``, ``signal``, ``status``, ``log``, ``order``,
``fill``, ``static``) are forwarded individually. The first frame is ``{"topic": "hello", ...}``.
"""
from __future__ import annotations

import asyncio
import contextlib
import importlib
import json
import logging
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .bus import bus
from .config import ROOT, TRADABLE_ALLOWED, redact_secrets, settings
from .db import Database, _iso, get_db
from .models import Order, clock_offset, read_cap, realnow, utcnow
from .scheduler import Scheduler

log = logging.getLogger("tankerwatch.api")

WEB_DIR = ROOT / "web"
WS_TOPICS = {"position", "static", "cargo", "aircraft", "price", "signal", "order", "fill", "status", "log",
             # Donald's screens (Addendum 2/3): replay clock + scoreboard, research-run events, briefing updates
             "sim", "research", "briefing", "halt"}
WS_BATCHED = {"position", "aircraft", "cargo"}

#: Optional routers (Donald's screens), included when importable; see ``create_app``.
OPTIONAL_ROUTERS: tuple[str, ...] = ("tankerwatch.api_markets", "tankerwatch.api_compare", "tankerwatch.api_voyages",
                                     "tankerwatch.api_news", "tankerwatch.api_briefing", "tankerwatch.api_voice",
                                     "tankerwatch.api_research", "tankerwatch.api_replay", "tankerwatch.api_sim",
                                     "tankerwatch.api_race")
WS_BATCH_SECONDS = 1.0
WS_MAX_BATCH = 5000
MASK_CHAR = "•"


# --------------------------------------------------------------------------- helpers
def dump(obj: Any) -> Any:
    """Recursively convert pydantic models / datetimes into JSON-safe structures."""
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json")
    if isinstance(obj, dict):
        return {str(k): dump(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [dump(v) for v in obj]
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    return obj


def unavailable(what: str, exc: Exception | None = None) -> JSONResponse:
    """503 JSON used when an optional module (analytics/trading) is not available yet."""
    detail = redact_secrets(f"{type(exc).__name__}: {exc}") if exc else "module not available"
    return JSONResponse(status_code=503, content={"error": f"{what} unavailable", "detail": detail})


# Hosts the UI is served on. The API has no authentication (it is a localhost desktop app), so a
# browser tab on another origin must not be able to drive it: state-changing HTTP requests and the
# WebSocket are accepted only when the Host header is one of ours and the Origin (when a browser
# sends one) matches it.  TestClient uses ``testserver``.
LOCAL_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "[::1]", "::1", "0.0.0.0", "testserver"})


def _host_allowed(host: str) -> bool:
    host = (host or "").strip().lower()
    if not host:
        return False
    if host.startswith("["):                       # [::1]:8000
        name = host.split("]")[0] + "]"
    else:
        name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    configured = str(settings.get("app.host", "127.0.0.1") or "").lower()
    return name in LOCAL_HOSTNAMES or (bool(configured) and name == configured)


def _origin_allowed(origin: str, host: str) -> bool:
    """Origin must point at an allowed host (scheme-agnostic); ``null``/foreign origins are refused."""
    o = (origin or "").strip().lower()
    if not o or o == "null":
        return False
    rest = o.split("://", 1)[1] if "://" in o else o
    rest = rest.split("/", 1)[0]
    return _host_allowed(rest)


class OriginGuard:
    """Pure-ASGI middleware: 403 for cross-site state changes.

    * every HTTP request needs an acceptable ``Host`` (DNS-rebinding guard);
    * non-GET/HEAD/OPTIONS HTTP requests and WebSocket handshakes that carry an ``Origin`` must have one
      that matches an allowed host (CSRF guard; browsers always send Origin on cross-site POST/PUT/WS);
    * requests without an Origin (curl, same-origin GET) pass the Host check only.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        host = headers.get("host", "")
        reason = None
        if not _host_allowed(host):
            reason = f"host '{host}' is not a local host"
        else:
            method = scope.get("method", "GET").upper() if scope["type"] == "http" else "WEBSOCKET"
            origin = headers.get("origin")
            if origin is not None and method not in ("GET", "HEAD", "OPTIONS") and not _origin_allowed(origin, host):
                reason = f"origin '{origin}' may not change state on this host"
        if reason is None:
            await self.app(scope, receive, send)
            return
        log.warning("blocked cross-site request: %s", reason)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4403})
            return
        body = json.dumps({"error": "forbidden", "detail": reason}).encode()
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


def lazy(module: str) -> Any:
    """Import ``tankerwatch.<module>`` at call time (raises ImportError if missing)."""
    return importlib.import_module(f"tankerwatch.{module}")


async def _count(db: Database, sql: str, params: tuple = ()) -> int:
    cur = await db.conn.execute(sql, params)
    row = await cur.fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def _scrub_config_update(update: dict[str, Any]) -> dict[str, Any]:
    """Drop masked key values so a round-tripped GET body never overwrites real secrets.

    A key value that is not a string (an object, list or boolean) is a malformed body: it is refused with 422
    *before* ``str()`` could turn it into a Python repr that validate_shape would then accept and save over the
    real secret. (A bare JSON number is kept as its text, which is what the user typed.)
    """
    out = dict(update)
    keys = out.get("keys")
    if keys is not None and not isinstance(keys, dict):
        raise HTTPException(422, "config rejected: keys must be a mapping of name -> string")
    if isinstance(keys, dict):
        cleaned = {}
        for k, v in keys.items():
            if v is None:
                continue
            if isinstance(v, bool) or not isinstance(v, (str, int, float)):
                raise HTTPException(422, f"config rejected: keys.{k} must be a string, got {type(v).__name__}")
            s = str(v)
            if MASK_CHAR in s:
                continue
            cleaned[str(k)] = s.strip()
        out["keys"] = cleaned
    # never let the API toggle live trading without the typed acknowledgement
    trading = out.get("trading")
    if isinstance(trading, dict) and trading.get("live_enabled") and trading.get("live_ack") != "I UNDERSTAND" \
            and settings.get("trading.live_ack") != "I UNDERSTAND":
        trading["live_enabled"] = False
    return out


#: The acknowledgement POST /api/trading/reset_halt requires in its body (R4: a founder resets, UI button + confirm).
RESET_HALT_CONFIRM = "RESET"
def effective_instrument(bot: Any = None) -> str:
    """The cash oil fund the bot really trades (R1): ``TradingBot.instrument`` when a bot exists, else the
    configured ``trading.instrument`` with a futures symbol (``CL=F``, ``BZ=F``, ...) folded back to USO exactly
    as the bot does, so ``/api/status`` never reports an instrument nobody trades."""
    if bot is not None:
        with contextlib.suppress(Exception):
            return str(bot.instrument)
    from .trading.broker import TRADABLE_DEFAULT, is_future
    raw = str(settings.get("trading.instrument", TRADABLE_DEFAULT[0]) or TRADABLE_DEFAULT[0]).upper()
    return TRADABLE_DEFAULT[0] if is_future(raw) else raw


class OrderRequest(BaseModel):
    symbol: str = Field(default_factory=lambda: str(settings.get("trading.instrument", "USO")))
    side: str = Field(pattern="^(buy|sell)$")
    #: ``allow_inf_nan=False``: a NaN quantity or limit passes every ``<=`` / ``>`` comparison in check_rules and a NaN
    #: limit is stored as NULL, which used to poison PaperBroker.mark() for the whole process after a restart.
    qty: float = Field(gt=0, allow_inf_nan=False)
    type: str = Field(default="market", pattern="^(market|limit)$")
    limit_price: Optional[float] = Field(default=None, gt=0, allow_inf_nan=False)
    #: Named paper account ('bot' | 'jeffrey' | 'donald' | ...). Anything but 'bot' is paper-only.
    account: str = Field(default="bot", min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")
    #: Where the order came from; 'dashboard' (the Paper Desk card) forces the paper broker.
    origin: Optional[str] = Field(default=None, max_length=32)
    #: Only 'paper' may be named here (Paper Desk contract); the live broker is chosen in config, never per order.
    broker: Optional[str] = Field(default=None, max_length=16)


def hidden_during_replay() -> bool:
    """True while the read cap is earlier than the real clock (a replay is active, or the simulated clock is
    offset back). Then the ``vessels`` statics' *latest* fields (destination, ETA) are today's values, not the
    clock's, and are hidden (Donald's finding 7)."""
    try:
        from . import replay
        if replay.active() is not None:
            return True
    except Exception:  # noqa: BLE001
        pass
    # a deliberate set-back (research, the CLI leak check); the plain simulator lags real time by seconds, not hours
    return clock_offset() < -timedelta(hours=1)


def active_replay_id() -> Optional[str]:
    """``replay.current_id()`` or ``None``; never raises (the replay router is optional)."""
    try:
        from .replay import current_id
        return current_id()
    except Exception:  # noqa: BLE001
        return None


#: Vessel 'latest' fields that come from the statics row (today's values) and are hidden during a replay.
VESSEL_LATEST_FIELDS: tuple[str, ...] = ("destination", "eta")


def paper_only(req: "OrderRequest") -> bool:
    """The paper-only rule: dashboard orders and every non-bot account always trade on paper."""
    return (req.origin or "").strip().lower() == "dashboard" or req.account.strip().lower() != "bot" \
        or (req.broker or "").strip().lower() == "paper"


# --------------------------------------------------------------------------- app factory
def create_app() -> FastAPI:
    """Build the TankerWatch FastAPI application (routes + static files + lifespan)."""

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        db = await (await get_db()).connect()  # reconnects if a previous lifespan closed it
        app.state.db = db
        app.state.started_at = utcnow()
        sched = Scheduler(db)
        app.state.scheduler = sched
        app.state.paper_broker = None      # standalone PaperBroker when trading.broker is not 'paper'
        app.state.paper_unsub = None
        try:
            await sched.start()
            try:  # research sweep controller publishes on the bus from a worker thread
                from .research import control as research_control
                research_control.bind(bus, asyncio.get_running_loop(), data_dir=settings.get("app.data_dir"))
            except Exception as e:  # pragma: no cover
                log.warning("research controller not bound: %s", e)
        except Exception:  # noqa: BLE001 - the API must come up even if a connector misbehaves
            log.exception("scheduler failed to start")
        try:
            yield
        finally:
            with contextlib.suppress(Exception):
                await sched.stop()
            if app.state.paper_unsub is not None:
                with contextlib.suppress(Exception):
                    app.state.paper_unsub()
            with contextlib.suppress(Exception):
                await db.close()

    app = FastAPI(title="TankerWatch", version=__version__, lifespan=lifespan,
                  docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)
    app.add_middleware(OriginGuard)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default handler echoes the offending ``input``; a NaN/Infinity body (which the order model now
        # refuses) is not JSON-encodable, so the 422 would turn into a 500. Report the problem, never the raw value.
        detail = [{k: v for k, v in err.items() if k in ("type", "loc", "msg")} for err in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": detail})

    try:  # Simulation controls (/api/sim speed|pause|status) + WS topic 'sim'
        from . import api_sim
        api_sim.install(app)
    except Exception as e:  # pragma: no cover
        log.warning("api_sim not installed: %s", e)

    def db_of(request: Request) -> Database:
        return request.app.state.db

    def sched_of(request: Request) -> Scheduler:
        return request.app.state.scheduler

    # ------------------------------------------------------------------ status
    @app.get("/api/status")
    async def api_status(request: Request) -> Any:
        db, sched = db_of(request), sched_of(request)
        since = (utcnow() - timedelta(hours=48)).isoformat()
        # While a replay runs every count is of the rows at or before the replay clock: a COUNT(*) over the whole
        # table would say how much history lies past the clock (BR-6). Outside a replay the counts are the table sizes.
        cap = _blind_upto()
        upto = " AND ts<=?" if cap is not None else ""
        capp: tuple = (_iso(cap),) if cap is not None else ()

        def capped(table: str) -> tuple[str, tuple]:
            return (f"SELECT COUNT(*) FROM {table} WHERE ts<=?", capp) if cap is not None else (f"SELECT COUNT(*) FROM {table}", ())
        counts = {
            "vessels": await _count(db, "SELECT COUNT(*) FROM vessels"),
            "positions_48h": await _count(db, f"SELECT COUNT(*) FROM positions WHERE ts>=?{upto}", (since, *capp)),
            "tracked_vessels_48h": await _count(db, f"SELECT COUNT(DISTINCT mmsi) FROM positions WHERE ts>=?{upto}", (since, *capp)),
            "cargo_estimates": await _count(db, *capped("cargo")),
            "aircraft": await _count(db, *capped("aircraft")),
            "prices": await _count(db, *capped("prices")),
            "signals": await _count(db, *capped("signals")),
            "orders": await _count(db, *capped("orders")),
            "fills": await _count(db, *capped("fills")),
            "region_stats": await _count(db, *capped("region_stats")),
        }
        bot_info: dict[str, Any] = {"available": sched.bot is not None, "running": False, "halted": False,
                                    "halt_reason": "", "broker": settings.get("trading.broker", "paper"),
                                    "instrument": effective_instrument(sched.bot),
                                    "configured_instrument": str(settings.get("trading.instrument", "USO") or "USO"),
                                    "live_enabled": bool(settings.get("trading.live_enabled", False))
                                    and settings.get("trading.live_ack") == "I UNDERSTAND"}
        # The ceilings *in effect* (R3): config values above 1.0 are clamped to 1.0 wherever they are read.
        with contextlib.suppress(Exception):
            from .trading.risk import clamp_pct
            bot_info["max_gross_pct"] = clamp_pct(settings.get("trading.max_gross_pct", 1.0), "trading.max_gross_pct")
            bot_info["max_notional_pct"] = clamp_pct(settings.get("trading.max_notional_pct", 1.0),
                                                     "trading.max_notional_pct")
        if sched.bot is not None:
            bot_info["running"] = bool(getattr(sched.bot, "running", False))
            bot_info["halted"] = bool(getattr(sched.bot, "halted", False))
            bot_info["halt_reason"] = str(getattr(sched.bot, "halt_reason", "") or "")
            with contextlib.suppress(Exception):
                pf = await sched.bot.portfolio()
                bot_info["equity"] = pf.equity
                bot_info["cash"] = pf.cash
                bot_info["daily_pnl"] = pf.daily_pnl
        off = clock_offset().total_seconds()
        return {
            "app": "TankerWatch", "version": __version__, "ts": utcnow().isoformat(),
            "real_ts": realnow().isoformat(), "clock_offset_s": round(off, 1), "simulated_clock": abs(off) > 60,
            "data_mode": sched.data_mode, "uptime_s": round(sched.uptime_seconds(), 1),
            "connectors": dump(_blind_statuses(await sched.statuses())),
            "budget": sched.budget(),
            "bot": bot_info,
            "counts": counts,
            "scheduler": sched.summary(),
        }

    # ----------------------------------------------------------------- vessels
    def _blind_upto() -> Any:
        """``read_cap()`` while the app clock is behind real time (a replay), else ``None``: display reads of the
        trading ledger pass it so orders and fills placed after the replay clock stay out of sight (docs/REPLAY.md).
        The broker's own rebuild never uses it."""
        return read_cap() if (hidden_during_replay() or clock_offset() < timedelta(0)) else None

    def _blind_statuses(statuses: list[Any]) -> list[Any]:
        """Connector statuses with ``last_message_at`` capped at the clock while a replay runs: the simulator's or a
        live feed's last-message stamp is the present, which the trader must not see (BR-6)."""
        cap = _blind_upto()
        if cap is None:
            return statuses
        out = []
        for st in statuses:
            lm = getattr(st, "last_message_at", None)
            if lm is not None and lm > cap:
                st = st.model_copy(update={"last_message_at": cap})
            out.append(st)
        return out

    def _blind_statics(v: Any) -> Any:
        """Vessel statics are reference data and deliberately uncapped (docs/REPLAY.md), but ``destination``, ``eta``
        and ``updated_at`` describe the voyage *now*: while the app clock is behind real time (a replay) they are
        hidden / capped so the Tracker never shows where a ship is heading after the replay clock."""
        if v is None or not hidden_during_replay():      # Donald's (12): never blank 420 ships for a few seconds of sim lag
            return v
        cap = read_cap()
        return v.model_copy(update={"destination": None, "eta": None, "updated_at": min(v.updated_at, cap)})

    async def _vessel_rows(db: Database, max_age_hours: float = 48) -> list[dict[str, Any]]:
        positions = await db.latest_positions(max_age_hours=max_age_hours)
        statics = {v.mmsi: _blind_statics(v) for v in await db.list_vessels(limit=20000)}
        cargo = await db.latest_cargo()
        hidden = hidden_during_replay()        # finding 7: destination / ETA are today's values, not the clock's
        rows = []
        for p in positions:
            v = statics.get(p.mmsi)
            c = cargo.get(p.mmsi)
            rows.append({
                "mmsi": p.mmsi,
                "name": (v.name if v else "") or "",
                "imo": v.imo if v else None,
                "flag": v.flag if v else None,
                "vessel_class": v.vessel_class.value if v else "UNKNOWN",
                "dwt_t": v.dwt_t if v else None,
                "length_m": v.length_m if v else None,
                "beam_m": v.beam_m if v else None,
                "design_draught_m": v.design_draught_m if v else None,
                "destination": v.destination if v and not hidden else None,
                "eta": v.eta if v and not hidden else None,
                "ts": p.ts.isoformat(), "lat": p.lat, "lon": p.lon, "sog_kn": p.sog_kn, "cog_deg": p.cog_deg,
                "heading_deg": p.heading_deg, "nav_status": p.nav_status, "draught_m": p.draught_m, "source": p.source,
                "state": c.state if c else "unknown",
                "laden_fraction": c.laden_fraction if c else None,
                "cargo_tonnes": c.cargo_tonnes if c else None,
                "cargo_bbl": c.cargo_bbl if c else None,
                "confidence": c.confidence if c else None,
                "method": c.method if c else None,
                "hidden_during_replay": hidden,
            })
        return rows

    @app.get("/api/vessels")
    async def api_vessels(request: Request,
                          state: Optional[str] = None,
                          cls: Optional[str] = None,
                          q: Optional[str] = None,
                          limit: int = Query(2000, ge=1, le=50000),
                          max_age_hours: float = Query(48, gt=0)) -> Any:
        rows = await _vessel_rows(db_of(request), max_age_hours)
        if state:
            wanted = {s.strip().lower() for s in state.split(",") if s.strip()}
            rows = [r for r in rows if r["state"] in wanted]
        if cls:
            wanted = {s.strip().upper() for s in cls.split(",") if s.strip()}
            rows = [r for r in rows if r["vessel_class"] in wanted]
        if q:
            needle = q.strip().lower()
            rows = [r for r in rows if needle in r["name"].lower() or needle in str(r["mmsi"])]
        rows.sort(key=lambda r: (-(r["cargo_bbl"] or 0.0), r["name"] or "~", r["mmsi"]))
        return rows[:limit]

    @app.get("/api/vessels/{mmsi}")
    async def api_vessel(request: Request, mmsi: int) -> Any:
        db = db_of(request)
        static = _blind_statics(await db.get_vessel(mmsi))
        # newest position as of the (replay) clock: never a fix after read_cap() (docs/REPLAY.md)
        cur = await db.conn.execute("SELECT * FROM positions WHERE mmsi=? AND ts<=? ORDER BY ts DESC, id DESC LIMIT 1",
                                    (mmsi, _iso(read_cap())))
        r = await cur.fetchone()
        pos = db._row_pos(r) if r else None
        cargo = (await db.latest_cargo()).get(mmsi)
        if static is None and pos is None:
            raise HTTPException(404, f"vessel {mmsi} not found")
        region = None
        if pos is not None:
            with contextlib.suppress(Exception):
                region = lazy("analytics.regions").region_of(pos.lat, pos.lon)
        hidden = hidden_during_replay()
        static_out = dump(static)
        if hidden and isinstance(static_out, dict):
            # finding 7: destination / ETA on the statics row are today's values; a trader at the replay clock
            # must not see them
            for k in VESSEL_LATEST_FIELDS:
                if k in static_out:
                    static_out[k] = None
        return {"mmsi": mmsi, "static": static_out, "position": dump(pos), "cargo": dump(cargo), "region": region,
                "hidden_during_replay": hidden}

    @app.get("/api/vessels/{mmsi}/track")
    async def api_vessel_track(request: Request, mmsi: int,
                               hours: float = Query(24 * 14, gt=0, le=24 * 365),
                               limit: int = Query(5000, ge=1, le=100000)) -> Any:
        return dump(await db_of(request).track(mmsi, hours=hours, limit=limit))

    @app.get("/api/vessels/{mmsi}/cargo")
    async def api_vessel_cargo(request: Request, mmsi: int, limit: int = Query(2000, ge=1, le=100000)) -> Any:
        return dump(await db_of(request).cargo_history(mmsi, limit=limit))

    @app.get("/api/vessels/{mmsi}/legs")
    async def api_vessel_legs(request: Request, mmsi: int,
                              hours: float = Query(24 * 30, gt=0, le=24 * 365)) -> Any:
        """Tracker screen payload: the vessel's voyage legs (``analytics.voyages.legs_payload``) over the last
        ``hours``; 404 when the vessel has never been seen."""
        try:
            payload = await lazy("analytics.voyages").legs_payload(db_of(request), mmsi, hours)
        except ImportError as e:
            return unavailable("voyage legs", e)
        if payload is None:
            raise HTTPException(404, f"vessel {mmsi} not found")
        return dump(payload)

    # ---------------------------------------------------------------- aircraft
    @app.get("/api/aircraft")
    async def api_aircraft(request: Request, max_age_minutes: float = Query(30, gt=0),
                           limit: int = Query(5000, ge=1, le=100000)) -> Any:
        if clock_offset():
            # Simulated clock: the simulator re-emits aircraft every few *real* seconds, which is hours of
            # simulated time, so express the freshness window in real minutes (speed_factor = sim min / real s).
            max_age_minutes *= 60.0 * float(settings.get("connectors.simulator.speed_factor", 60.0) or 60.0)
        rows = await db_of(request).list_aircraft(max_age_minutes=max_age_minutes)
        return dump(rows[:limit])

    # ------------------------------------------------------------------- cargo
    @app.get("/api/cargo/summary")
    async def api_cargo_summary(request: Request) -> Any:
        db = db_of(request)
        cargo = await db.latest_cargo()
        recent = {p.mmsi for p in await db.latest_positions(max_age_hours=48)}
        items = [c for m, c in cargo.items() if not recent or m in recent]
        by_state = Counter(c.state for c in items)
        laden = [c for c in items if c.state in ("laden", "partial")]
        summary: dict[str, Any] = {
            "ts": utcnow().isoformat(),
            "vessels_with_estimate": len(items),
            "by_state": {s: by_state.get(s, 0) for s in ("laden", "ballast", "partial", "unknown")},
            "laden_bbl": round(sum(c.cargo_bbl for c in laden), 0),
            "laden_tonnes": round(sum(c.cargo_tonnes for c in laden), 0),
            "avg_confidence": round(sum(c.confidence for c in items) / len(items), 3) if items else 0.0,
            "avg_laden_fraction": round(sum(c.laden_fraction for c in items) / len(items), 3) if items else 0.0,
        }
        try:
            extra = await lazy("analytics.fleet").fleet_summary(db)
            if isinstance(extra, dict):
                summary["fleet"] = dump(extra)
                # Dashboard KPI tiles read these at the top level (web/app.js renderKpis); keep the
                # per-vessel aggregates above authoritative and fill in the fleet-level figures.
                for k in ("vessels", "laden_vessels", "floating_storage_bbl", "floating_storage_change_24h",
                          "loadings_bbl_per_day", "discharges_bbl_per_day", "net_flow_bbl_per_day",
                          "avg_laden_speed_kn", "laden_bbl_change_24h", "busiest_region"):
                    if k in extra and k not in summary:
                        summary[k] = dump(extra[k])
        except Exception as e:  # noqa: BLE001
            summary["fleet"] = None
            summary["fleet_detail"] = f"{type(e).__name__}: {e}"
        return summary

    @app.get("/api/fleet/regions")
    async def api_fleet_regions(request: Request, history_days: int = Query(30, ge=1, le=365)) -> Any:
        db = db_of(request)
        rows = await db.region_stats(limit=20000)
        latest: dict[str, Any] = {}
        for r in rows:  # rows ascending by ts → last wins
            latest[r.region] = r
        cutoff = utcnow() - timedelta(days=history_days)
        history = [r for r in rows if r.region == "GLOBAL" and r.ts >= cutoff]
        names: list[str] = []
        with contextlib.suppress(Exception):
            names = sorted(lazy("analytics.regions").REGIONS.keys())
        return {
            "latest": dump(sorted(latest.values(), key=lambda r: (r.region != "GLOBAL", -r.laden_bbl))),
            "history": dump(history),
            "regions": names or sorted(latest.keys()),
        }

    # ------------------------------------------------------------------ prices
    @app.get("/api/prices")
    async def api_prices(request: Request, symbol: Optional[str] = None,
                         limit: int = Query(500, ge=1, le=20000)) -> Any:
        db = db_of(request)
        sym = symbol or str(settings.get("trading.instrument", "CL=F"))
        points = await db.prices(sym, limit=limit)
        configured = list(settings.get("connectors.prices.symbols", ["CL=F", "BZ=F", "USO", "BNO"]) or [])
        if sym not in configured:
            configured.append(sym)
        latest_all = {}
        for s in configured:
            lp = await db.latest_price(s)
            latest_all[s] = dump(lp) if lp else None
        change = None
        if len(points) >= 2 and points[-2].close:
            change = round((points[-1].close - points[-2].close) / points[-2].close * 100.0, 3)
        return {"symbol": sym, "latest": dump(points[-1]) if points else None, "change_pct": change,
                "points": dump(points), "symbols": latest_all}

    # ----------------------------------------------------------------- signals
    @app.get("/api/signals")
    async def api_signals(request: Request, name: Optional[str] = None,
                          limit: int = Query(200, ge=1, le=10000)) -> Any:
        hist = await db_of(request).signals(name=name, limit=limit)
        return {"latest": dump(hist[-1]) if hist else None, "history": dump(hist),
                "weights": settings.get("signals.weights", {})}

    @app.post("/api/signals/recompute")
    @app.post("/api/signals/compute")   # alias used by web/app.js "Recompute" button
    async def api_signals_recompute(request: Request) -> Any:
        sig = await sched_of(request).recompute_signal()
        if sig is None:
            return unavailable("signals")
        return dump(sig)

    @app.get("/api/signals/backtest")
    async def api_signals_backtest(request: Request, days: int = Query(60, ge=2, le=3650)) -> Any:
        try:
            mod = lazy("analytics.signals")
        except Exception as e:  # noqa: BLE001
            return unavailable("backtest", e)
        try:
            return dump(await mod.backtest(db_of(request), days=days))
        except Exception as e:  # noqa: BLE001
            log.exception("backtest failed")
            return JSONResponse(status_code=500, content={"error": "backtest failed", "detail": f"{type(e).__name__}: {e}"})

    @app.get("/api/signals/features")
    async def api_signals_features(request: Request) -> Any:
        db = db_of(request)
        sigs = await db.signals(limit=1)
        latest = sigs[-1] if sigs else None
        glob = await db.region_stats("GLOBAL", limit=1)
        out: dict[str, Any] = {
            "ts": utcnow().isoformat(),
            "components": dump(latest.components) if latest else {},
            "weights": settings.get("signals.weights", {}),
            "signal": dump(latest),
            "global_region": dump(glob[-1]) if glob else None,
            "jet_fuel": None,
        }
        with contextlib.suppress(Exception):
            out["jet_fuel"] = dump(await lazy("analytics.jetfuel").jet_fuel_proxy(db))
        return out

    # ----------------------------------------------------------------- trading
    def bot_or_none(request: Request) -> Any:
        sched = sched_of(request)
        if sched.bot is None:
            sched._ensure_bot()
        return sched.bot

    def _is_paper(broker: Any) -> bool:
        return broker is not None and getattr(broker, "name", "") == "paper" and hasattr(broker, "accounts")

    def _ensure_price_feed(request: Request, pb: Any) -> None:
        """Keep ``pb`` marked from the ``price`` bus topic whatever the bot does.

        The bot's own ``on_price`` subscription is removed by ``bot.stop()``, so without this the founders' books
        would fill at, and be valued with, the mark from the moment the bot was stopped.
        """
        state = request.app.state
        if getattr(state, "paper_feed_target", None) is pb:
            return
        old = getattr(state, "paper_unsub", None)
        if old is not None:
            with contextlib.suppress(Exception):
                old()

        async def _on_price(topic: str, price: Any) -> None:
            close = getattr(price, "close", None)
            if close is not None:
                with contextlib.suppress(Exception):
                    await pb.mark(str(price.symbol), float(close), ts=getattr(price, "ts", None))

        state.paper_feed_target = pb
        state.paper_unsub = bus.subscribe("price", _on_price)

    async def _prime_mark(request: Request, pb: Any, symbol: str) -> None:
        """Seed ``pb``'s mark for ``symbol`` from the last stored price of the symbol that prices it
        (``CL=F`` for ``MCL=F``, which no feed publishes on its own) so market orders fill now."""
        if pb.marks.get(symbol) is not None:
            return
        base = lazy("trading.broker").price_symbol(symbol)
        lp = await db_of(request).latest_price(base)
        if lp is not None:
            await pb.mark(base, float(lp.close))

    def _is_paper_shadow(request: Request, pb: Any) -> bool:
        """True when ``pb`` is the standalone paper book (``trading.broker`` is a live venue): its ``bot``
        account is a paper shadow the live bot never trades."""
        bot = bot_or_none(request)
        return getattr(bot, "broker", None) is not pb

    async def paper_broker_of(request: Request) -> Any:
        """The PaperBroker that holds the named accounts.

        When ``trading.broker`` is ``paper`` it is the bot's own broker (so the ``bot`` account is the bot's
        book). Otherwise a standalone PaperBroker is created once, replayed from the database and fed marks
        from the ``price`` bus topic, so dashboard / founders' orders stay on paper while the bot is live.
        """
        bot = bot_or_none(request)
        broker = getattr(bot, "broker", None) if bot is not None else None
        if _is_paper(broker):
            if not getattr(bot, "_connected", True):
                with contextlib.suppress(Exception):
                    await bot.connect()
            _ensure_price_feed(request, broker)
            return broker
        state = request.app.state
        pb = getattr(state, "paper_broker", None)
        if pb is None:
            try:
                paper_mod = lazy("trading.paper")
            except Exception as e:  # noqa: BLE001
                raise ImportError(f"paper broker unavailable: {e}") from e
            pb = paper_mod.PaperBroker(db_of(request), float(settings.get("trading.starting_cash", 100_000.0)),
                                       accounts=settings.get("trading.paper_accounts") or None)
            await pb.connect()
            for sym in {str(settings.get("trading.instrument", "CL=F")), "CL=F", "BZ=F", "USO", "BNO"}:
                await _prime_mark(request, pb, sym)
            state.paper_broker = pb
        _ensure_price_feed(request, pb)
        return pb

    AccountQ = Query("bot", min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")
    ReplayQ = Query("", max_length=64, pattern=r"^[A-Za-z0-9_-]*$",
                    description="a replay id to read that replay's book; empty = the active book")

    def _book_kw(replay_id: str) -> dict:
        """Keyword for the ledger readers: a named replay's partition, else the active book (default)."""
        return {"replay_id": replay_id} if replay_id else {}

    @app.get("/api/trading/portfolio")
    async def api_portfolio(request: Request, account: str = AccountQ) -> Any:
        bot = bot_or_none(request)
        if bot is None:
            return unavailable("trading")
        try:
            if account.lower() == "bot":
                out = dump(await bot.portfolio())
                out["zero_halted"] = bool(getattr(bot, "zero_halted", False))
                out["replay_id"] = active_replay_id()       # finding 3: the replay book while a replay runs
                return out
            pb = await paper_broker_of(request)
            out = dump(await pb.portfolio(account.lower()))
            out["zero_halted"] = bool(getattr(pb, "zero_halted", False))
            out["replay_id"] = active_replay_id()
            return out
        except Exception as e:  # noqa: BLE001
            return unavailable("portfolio", e)

    def _order_kind(row: dict[str, Any]) -> str:
        """``trim`` | ``signal`` | ``manual`` | ``other`` from the model field when present, else from the note."""
        kind = row.get("kind")
        if kind:
            return str(kind)
        note = str(row.get("note") or "").lower()
        if note.startswith("trim"):
            return "trim"
        if note.startswith("signal"):
            return "signal"
        if note.startswith("manual"):
            return "manual"
        return "other"

    @app.get("/api/trading/orders")
    async def api_orders(request: Request, limit: int = Query(500, ge=1, le=10000), account: str = AccountQ,
                         replay_id: str = ReplayQ) -> Any:
        """Orders of one account, newest first, with ``kind`` (``trim`` = R3 auto-trim, ``signal``, ``manual``),
        ``trim`` and ``flatten`` flags and ``has_briefing`` (R5: the stored briefing is in ``briefing_json``).
        ``replay_id`` reads a finished replay's book (its ledger is partitioned away from the practice book)."""
        rows = dump(await db_of(request).orders(limit=limit, account=account.lower(), upto=_blind_upto(),
                                                **_book_kw(replay_id)))
        for row in rows:
            row["kind"] = _order_kind(row)
            row["trim"] = row["kind"] == "trim"
            row["flatten"] = "flatten" in str(row.get("note") or "").lower()
            row["has_briefing"] = bool(row.get("briefing_json"))
        return rows

    @app.get("/api/trading/fills")
    async def api_fills(request: Request, limit: int = Query(2000, ge=1, le=100000), account: str = AccountQ,
                        replay_id: str = ReplayQ) -> Any:
        """Fills of one account, oldest first. ``replay_id`` reads a finished replay's book (Jeffrey's rehearsal 1:
        without it the replay's fills were unreachable once the replay handed the clock back)."""
        return dump(await db_of(request).fills(limit=limit, account=account.lower(), upto=_blind_upto(),
                                               **_book_kw(replay_id)))

    @app.get("/api/trading/equity")
    async def api_equity(request: Request, limit: int = Query(5000, ge=1, le=100000), account: str = AccountQ) -> Any:
        return dump(await db_of(request).equity_curve(limit=limit, account=account.lower()))

    @app.get("/api/trading/accounts")
    async def api_accounts(request: Request) -> Any:
        """Every paper account with equity, cash, day P&L and open-position count (the Paper Desk selector)."""
        if bot_or_none(request) is None:
            return unavailable("trading")
        try:
            pb = await paper_broker_of(request)
            rows = await pb.accounts()
        except Exception as e:  # noqa: BLE001
            return unavailable("accounts", e)
        bot = bot_or_none(request)
        shadow = _is_paper_shadow(request, pb)
        rid = active_replay_id()
        for row in rows:
            row.setdefault("replay_id", rid)            # finding 3: the active book (replay's while one runs)
            row["is_bot"] = row["account"] == "bot" and not shadow
            if row["account"] == "bot" and shadow:
                # trading.broker is a live venue: this paper 'bot' book is not the live bot's book. Dashboard
                # orders for 'bot' land in 'bot-paper' (see api_manual_order), so this row normally stays flat.
                row["paper_shadow"] = True
                row["note"] = f"paper shadow; the bot trades on {getattr(getattr(bot, 'broker', None), 'name', settings.get('trading.broker', 'paper'))}"
            if row["is_bot"] and bot is not None:
                row["bot_running"] = bool(getattr(bot, "running", False))
                row["halted"] = bool(getattr(bot, "halted", False))
        return dump(rows)

    @app.post("/api/trading/bot/{action}")
    async def api_bot_action(request: Request, action: str) -> Any:
        """``start`` / ``stop`` the strategy loop; ``reset`` wipes the **paper** account (orders, fills,
        equity curve, risk state; refused for a live broker); ``unhalt`` (alias ``reset-risk``) clears the
        drawdown kill switch and re-arms the risk manager without touching the account."""
        if action not in ("start", "stop", "reset", "unhalt", "reset-risk"):
            raise HTTPException(404, "unknown action; use start|stop|reset|unhalt")
        bot = bot_or_none(request)
        if bot is None:
            return unavailable("trading")
        db = db_of(request)
        try:
            if action == "start":
                await bot.start()
            elif action == "stop":
                await bot.stop()
            elif action in ("unhalt", "reset-risk"):
                if hasattr(bot, "reset"):
                    r = bot.reset()
                    if asyncio.iscoroutine(r):
                        await r
                else:
                    raise HTTPException(503, "bot has no risk reset")
            else:  # reset = paper account reset
                broker_name = str(getattr(getattr(bot, "broker", None), "name", settings.get("trading.broker", "paper")))
                if broker_name != "paper":
                    raise HTTPException(422, f"account reset is only available for the paper broker (current: {broker_name}); "
                                             "use 'unhalt' to clear the kill switch")
                if hasattr(bot, "reset_paper"):
                    await bot.reset_paper()
                else:
                    if getattr(bot, "running", False):
                        await bot.stop()
                    for table in ("orders", "fills", "equity_curve"):
                        await db.conn.execute(f"DELETE FROM {table}")
                    await db.conn.commit()
        except HTTPException:
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("bot %s failed", action)
            return JSONResponse(status_code=500, content={"error": f"bot {action} failed", "detail": redact_secrets(f"{type(e).__name__}: {e}")})
        status = sched_of(request).bot_status()
        await bus.publish("status", status)
        return {"ok": True, "action": action, "running": bool(getattr(bot, "running", False)),
                "halted": bool(getattr(bot, "halted", False)), "status": dump(status)}

    @app.post("/api/trading/order")
    async def api_manual_order(request: Request, req: OrderRequest) -> Any:
        """Manual order. PAPER-ONLY RULE: ``origin == 'dashboard'`` or ``account != 'bot'`` always fills on the
        paper broker whatever ``trading.broker`` is, and the response carries ``broker: 'paper'``. Naming a live
        broker in the body is refused (422): the live broker is chosen in config, never per order.

        Orders for the bot's own book (and every order on a live venue) go through ``bot.submit`` so the risk
        gate applies exactly as for signal-driven orders: kill switch, daily-loss and notional limits, live lock.
        The founders' named desks trade their own paper books directly (the bot's risk state is the bot's).
        A rejected order is 422, an unreadable broker 503."""
        bot = bot_or_none(request)
        if bot is None:
            return unavailable("trading")
        if req.type == "limit" and req.limit_price is None:
            raise HTTPException(422, "limit orders need limit_price")
        named = (req.broker or "").strip().lower()
        if named and named != "paper":
            raise HTTPException(422, f"broker '{named}' cannot be named per order; dashboard and named-account "
                                     f"orders are paper-only and the live broker is chosen in config")
        symbol = req.symbol.strip().upper()
        try:
            broker_mod = lazy("trading.broker")
            if broker_mod.is_future(symbol):
                raise HTTPException(422, broker_mod.FUTURES_REJECT_MSG)
            if not broker_mod.is_tradable(symbol, settings.get("trading.tradable") or None):
                allowed = ", ".join(broker_mod.normalise_tradable(settings.get("trading.tradable") or None))
                raise HTTPException(422, f"{symbol} is not a tradable instrument (R2: cash oil funds only: {allowed})")
        except ImportError as e:
            return unavailable("trading", e)
        account = req.account.strip().lower()
        force_paper = paper_only(req)
        configured = str(settings.get("trading.broker", "paper")).lower()
        if force_paper and account == "bot" and configured != "paper":
            account = "bot-paper"        # the live bot's rows stay the live bot's; its paper shadow gets its own book
        origin = (req.origin or "api").strip().lower()
        order = Order(id=f"man-{uuid.uuid4().hex[:12]}", ts=utcnow(), symbol=symbol, side=req.side,  # type: ignore[arg-type]
                      qty=req.qty, type=req.type, limit_price=req.limit_price,  # type: ignore[arg-type]
                      broker="paper" if force_paper else configured, account=account,
                      note=f"manual order via {origin} ({account})")
        # R5 binds EVERY account (Donald's finding 5): the founders' rule is "read all the data before any trade".
        # The bot's own path (bot.submit) builds the same briefing itself and stores it; every other book gets it here.
        via_bot = hasattr(bot, "submit") and (not force_paper or account == "bot")
        if not via_bot:
            try:
                briefing = await lazy("trading.bot").build_briefing(db_of(request), symbol)
            except ImportError as e:
                return unavailable("briefing", e)
            if not briefing.get("ready"):
                blockers = [str(b) for b in (briefing.get("blockers") or [])] or ["briefing reported not ready"]
                with contextlib.suppress(Exception):
                    await bus.publish("briefing", {"ready": False, "blockers": blockers, "symbol": symbol,
                                                   "account": account, "implementation": briefing.get("implementation"),
                                                   "ts": briefing.get("ts"), "summary": briefing.get("summary", "")})
                raise HTTPException(422, "briefing not ready (R5): " + "; ".join(blockers))
            order.briefing_json = json.dumps(briefing, default=str)
        try:
            trading_mod = lazy("trading.broker")
            rejected_t = getattr(trading_mod, "OrderRejected", ())
            unavailable_t = getattr(trading_mod, "BrokerUnavailable", ())
        except Exception:  # noqa: BLE001
            rejected_t, unavailable_t = (), ()
        try:
            if force_paper:
                pb = await paper_broker_of(request)
                await _prime_mark(request, pb, order.symbol)      # prime the mark so market orders fill now
                if account == "bot" and getattr(bot, "broker", None) is pb and hasattr(bot, "submit"):
                    result = await bot.submit(order)             # the bot's own book: its risk gate applies
                else:
                    result = await pb.submit(order)              # a founder's desk: its own paper book
            else:
                submit = getattr(bot, "submit", None)
                if submit is None:
                    return unavailable("order submission")
                result = await submit(order)                     # bot path: risk gate + live lock
            if isinstance(result, Order):
                order = result
        except ImportError as e:
            return unavailable("paper broker", e)
        except rejected_t as e:
            return JSONResponse(status_code=422, content={"error": "order rejected", "detail": redact_secrets(str(e)),
                                                          "order": dump(order), "paper_only": force_paper})
        except unavailable_t as e:
            return JSONResponse(status_code=503, content={"error": "broker unavailable", "detail": redact_secrets(str(e))})
        except Exception as e:  # noqa: BLE001
            log.exception("manual order failed")
            return JSONResponse(status_code=500, content={"error": "order failed", "detail": redact_secrets(f"{type(e).__name__}: {e}")})
        if order.status == "rejected":
            return JSONResponse(status_code=422, content={"error": "order rejected", "detail": order.note or "risk check failed",
                                                          "order": dump(order), "paper_only": force_paper})
        out = dump(order)
        out["paper_only"] = force_paper
        return out

    @app.get("/api/trading/briefing")
    async def api_trading_briefing(request: Request, symbol: Optional[str] = Query(None, max_length=12)) -> Any:
        """R5: the current pre-trade briefing for ``symbol`` (default ``trading.instrument``) with
        ``implementation`` = ``donald`` (``analytics.briefing``) or ``fallback`` (``analytics.briefing_fallback``)."""
        sym = (symbol or str(settings.get("trading.instrument", "USO"))).strip().upper()
        try:
            bot_mod = lazy("trading.bot")
            return dump(await bot_mod.build_briefing(db_of(request), sym))
        except ImportError as e:
            return unavailable("briefing", e)
        except Exception as e:  # noqa: BLE001
            log.exception("briefing failed")
            return JSONResponse(status_code=500, content={"error": "briefing failed", "detail": redact_secrets(f"{type(e).__name__}: {e}")})

    @app.get("/api/trading/practice")
    async def api_trading_practice(request: Request) -> Any:
        """R6 practice protocol: ``{started_at, days_elapsed, real_days, bot_return_pct,
        buy_and_hold_uso_return_pct, verdict: 'health-check' | 'running' | 'eligible', message, resets,
        last_reset_at}`` (the clock starts only on real data; a paper reset restarts the whole protocol)."""
        try:
            bot_mod = lazy("trading.bot")
        except ImportError as e:
            return unavailable("trading", e)
        bot = bot_or_none(request)
        try:
            return dump(await bot_mod.practice_report(db_of(request), settings, bot))
        except Exception as e:  # noqa: BLE001
            log.exception("practice report failed")
            return JSONResponse(status_code=500, content={"error": "practice report failed", "detail": redact_secrets(f"{type(e).__name__}: {e}")})

    async def _last_mark(request: Request, symbol: str) -> Optional[float]:
        """Last known price for ``symbol``: the paper book's mark when it has one, else the last stored price."""
        with contextlib.suppress(Exception):
            pb = await paper_broker_of(request)
            m = pb.marks.get(symbol)
            if m is not None:
                return float(m)
        with contextlib.suppress(Exception):
            lp = await db_of(request).latest_price(symbol)
            if lp is not None:
                return float(lp.close)
        return None

    async def _handoff_check(request: Request, handoff: Any, symbol: str, side: str,
                             order: Optional[dict[str, Any]] = None) -> tuple[Optional[str], list[str]]:
        """(why this trade must not be copied to a real account or None, extra warnings). Made-up data, a replay or an
        unfilled order never gets a link; a buy also needs a briefing that is ready now (R5). A sell needs no briefing:
        getting out is always allowed."""
        if order and order.get("replay_id"):
            return handoff.REPLAY, []
        stored: Any = None
        if order and order.get("briefing_json"):
            with contextlib.suppress(ValueError, TypeError):
                stored = json.loads(order["briefing_json"])
        if settings.get("data_mode") != "live" or (isinstance(stored, dict) and stored.get("simulated")):
            return handoff.MADE_UP, []
        if order and order.get("status") not in ("filled", "partial"):
            return handoff.NOT_FILLED, []
        bot_mod = lazy("trading.bot")
        if str(side).strip().lower() == "buy":
            try:
                now = await bot_mod.build_briefing(db_of(request), str(symbol).strip().upper())
            except Exception as e:  # noqa: BLE001
                log.warning("handoff: briefing failed: %s", type(e).__name__)
                now = {}
            if now.get("simulated"):
                return handoff.MADE_UP, []
            if now.get("ready") is not True:
                why = "; ".join(str(b) for b in now.get("blockers") or []) or "the data check could not be read"
                return f"The ship and market data are not good enough to buy on right now: {why}.", []
        extra: list[str] = []
        try:
            verdict = (await bot_mod.practice_report(db_of(request), settings, bot_or_none(request))).get("verdict")
        except Exception:  # noqa: BLE001
            verdict = None
        if verdict != "eligible":
            extra.append("The practice run is not finished, so nobody knows yet whether these trades make money. "
                         "Your own rule is no real money until it is.")
        if order and str(side).strip().lower() == "buy":
            with contextlib.suppress(ValueError, TypeError):
                ts = datetime.fromisoformat(str(order["ts"]).replace("Z", "+00:00"))
                days = (datetime.now(timezone.utc) - ts).days
                if days >= 1:
                    extra.append(f"This trade is {days} day{'s' if days > 1 else ''} old. The signal may have changed since.")
        return None, extra

    @app.get("/api/trading/handoff")
    async def api_trading_handoff(request: Request, order_id: Optional[str] = Query(None, max_length=64),
                                  symbol: Optional[str] = Query(None, max_length=12),
                                  side: Optional[str] = Query(None, max_length=12),
                                  qty: Optional[float] = Query(None)) -> Any:
        """Plain words + "open my broker" links for one trade, so the person places it by hand in their own
        broker app. TankerWatch sends nothing through these links. ``order_id`` mirrors a stored order (any
        account, any book); else ``symbol`` + ``side`` + ``qty`` describe a trade the person typed in (source
        kind ``typed``). ``blocked`` says why a trade gets no links (see ``_handoff_check``). 404 unknown order; 422 for a symbol outside USO/BNO, a short side or a bad quantity."""
        try:
            handoff = lazy("trading.handoff")
        except ImportError as e:
            return unavailable("trading", e)
        my_broker = str(settings.get("trading.my_broker_app", "none") or "none")
        try:
            if order_id:
                cur = await db_of(request).conn.execute("SELECT * FROM orders WHERE id=?", (order_id,))
                row = await cur.fetchone()
                if row is None:
                    raise HTTPException(404, "order not found")
                o = dict(row)
                cur = await db_of(request).conn.execute(
                    "SELECT SUM(qty*price)/SUM(qty) FROM fills WHERE order_id=? AND qty>0", (order_id,))
                frow = await cur.fetchone()
                price = float(frow[0]) if frow and frow[0] else await _last_mark(request, str(o["symbol"]).upper())
                src = {"order_id": o["id"], "account": o.get("account") or "bot",
                       "has_briefing": bool(o.get("briefing_json"))}
                blocked, extra = await _handoff_check(request, handoff, o["symbol"], o["side"], o)
                return handoff.build_handoff(o["symbol"], o["side"], o["qty"], price, my_broker, src, blocked, extra)
            if not (symbol and side and qty is not None):
                raise HTTPException(422, "give either order_id, or symbol + side + qty")
            sym = symbol.strip().upper()
            price = await _last_mark(request, sym) if sym in TRADABLE_ALLOWED else None
            handoff.build_handoff(symbol, side, qty)      # refuse a bad trade (422) before any data check
            blocked, extra = await _handoff_check(request, handoff, symbol, side)
            return handoff.build_handoff(symbol, side, qty, price, my_broker, {"kind": "typed"}, blocked, extra)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @app.get("/api/trading/route")
    async def api_trading_route(request: Request) -> Any:
        """Where orders go right now and the one next step to move up a level. Config only: no network call,
        no key values (``keys_present`` is a bool)."""
        broker = str(settings.get("trading.broker", "paper") or "paper").lower()
        if broker not in ("paper", "alpaca", "ibkr"):
            broker = "paper"
        alpaca_paper = settings.get("trading.alpaca_paper", True)
        alpaca_paper = alpaca_paper if isinstance(alpaca_paper, bool) else str(alpaca_paper).strip().lower() in ("1", "true", "yes")
        live_enabled = settings.get("trading.live_enabled", False)
        live_enabled = live_enabled if isinstance(live_enabled, bool) else str(live_enabled).strip().lower() in ("1", "true", "yes")
        live_ack_ok = str(settings.get("trading.live_ack", "") or "").strip() == "I UNDERSTAND"
        if broker == "alpaca":
            keys_present = settings.has_key("alpaca_key", "alpaca_secret")
        elif broker == "ibkr":
            keys_present = bool(settings.get("trading.ibkr.host"))
        else:
            keys_present = settings.has_key("alpaca_key", "alpaca_secret")
        verdict: Optional[str] = None
        try:
            bot_mod = lazy("trading.bot")
            verdict = str((await bot_mod.practice_report(db_of(request), settings, bot_or_none(request))).get("verdict"))
        except Exception as e:  # noqa: BLE001
            log.debug("route: practice report unavailable: %s", e)
        real_money_possible = bool(live_enabled and live_ack_ok and verdict == "eligible")
        unlocked = live_enabled and live_ack_ok
        if broker == "paper":
            mode, label = "paper_book", "Practice money in TankerWatch's own book"
            if not keys_present:
                next_step = "To practise on a real broker's paper account, put your Alpaca paper keys in Connectors."
            else:
                next_step = "Your Alpaca keys are in. Set Settings > Broker to 'alpaca' to send practice orders to Alpaca paper."
        elif broker == "alpaca":
            if alpaca_paper or not unlocked:
                mode, label = "alpaca_paper", "Practice money at Alpaca (paper account)"
                if not keys_present:
                    next_step = "Put your Alpaca paper keys in Connectors; until then orders cannot reach Alpaca."
                elif alpaca_paper:
                    next_step = ("Leave 'trading.alpaca_paper: true' in config.yaml (it is on by default; there is no switch "
                                 "for it on the Settings screen). Real money only after the 90-day practice run says "
                                 "'eligible' and you type the acknowledgement (rule R7).")
                else:
                    next_step = "Real money is off because the live switch and the typed acknowledgement are not both set (R7)."
            else:
                mode, label = "alpaca_live", "REAL money at Alpaca"
                next_step = ("You are on real money. Stay on USO or BNO, long-only, and watch the first week daily."
                             if real_money_possible else
                             "Real money is unlocked in config but the practice run is not 'eligible' yet, so orders are refused (R7).")
        else:
            if unlocked:
                mode, label = "ibkr_live", "REAL money at Interactive Brokers"
                next_step = ("You are on real money. Stay on USO or BNO, long-only, and watch the first week daily."
                             if real_money_possible else
                             "Real money is unlocked in config but the practice run is not 'eligible' yet, so orders are refused (R7).")
            else:
                mode, label = "ibkr_paper", "Practice money at Interactive Brokers (paper TWS)"
                next_step = ("Keep practising on paper. Real money only after the 90-day practice run says 'eligible' "
                             "and you type the acknowledgement (rule R7).")
        return {"broker": broker, "mode": mode, "label": label, "keys_present": bool(keys_present),
                "live_enabled": bool(live_enabled), "live_ack_ok": live_ack_ok, "practice_verdict": verdict,
                "real_money_possible": real_money_possible, "next_step": next_step,
                "my_broker_app": str(settings.get("trading.my_broker_app", "none") or "none")}

    @app.post("/api/trading/reset_halt")
    async def api_trading_reset_halt(request: Request) -> Any:
        """R4: a founder clears the zero halt (kv ``trading:halted``). The body must carry the acknowledgement
        ``{"confirm": "RESET"}`` (the Paper Desk button sends it after its confirm dialog; an empty body or any
        other value is 422 and the halt stays) and may carry a ``note`` (<= 200 chars) that is logged with the
        caller's address. Paper only: refused with 422 while ``trading.live_enabled`` is on. The bot stays
        stopped until it is started again."""
        live = settings.get("trading.live_enabled", False)
        live = live if isinstance(live, bool) else str(live).strip().lower() in ("1", "true", "yes")
        if live:
            raise HTTPException(422, "reset_halt is paper-only: trading.live_enabled is true (R4/R7); "
                                     "turn live trading off in config first")
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001  (empty or non-JSON body)
            body = None
        if not isinstance(body, dict) or body.get("confirm") != RESET_HALT_CONFIRM:
            raise HTTPException(422, f'reset_halt needs a founder\'s acknowledgement: send {{"confirm": "{RESET_HALT_CONFIRM}"}} '
                                     f"(optional \"note\"); the zero halt (R4) stays set")
        note = str(body.get("note") or "")[:200]
        who = request.client.host if request.client else "unknown"
        log.warning("R4 zero halt reset requested by %s%s", who, f": {note}" if note else "")
        await bus.publish("log", {"ts": utcnow().isoformat(), "level": "warn", "source": "paper",
                                  "text": f"zero halt (R4) reset by a founder from {who}{': ' + note if note else ''}"})
        bot = bot_or_none(request)
        db = db_of(request)
        try:
            cleared = False
            if bot is not None and hasattr(bot, "clear_zero_halt"):
                await bot.clear_zero_halt()
                cleared = True
            pb = getattr(request.app.state, "paper_broker", None)
            if pb is not None and hasattr(pb, "clear_zero_halt"):
                await pb.clear_zero_halt()
                cleared = True
            if not cleared:
                await db.set_kv("trading:halted", "")
        except Exception as e:  # noqa: BLE001
            log.exception("reset_halt failed")
            return JSONResponse(status_code=500, content={"error": "reset_halt failed", "detail": redact_secrets(f"{type(e).__name__}: {e}")})
        status = sched_of(request).bot_status()
        await bus.publish("status", status)
        return {"ok": True, "halted": (await db.get_kv("trading:halted") or "") == "zero",
                "running": bool(getattr(bot, "running", False)), "status": dump(status)}

    # ------------------------------------------------------------------ config
    @app.get("/api/config")
    async def api_config_get() -> Any:
        cfg = settings.masked()
        cfg["_meta"] = {"path": str(settings.path), "exists": settings.path.exists()}
        return cfg

    @app.put("/api/config")
    async def api_config_put(request: Request, update: dict[str, Any]) -> Any:
        """Merge an update into config.yaml.

        Only whitelisted sections are editable (``app.data_dir``/``host``/``port`` never are: changing them
        from a browser would relocate the database or expose the API). The merged document is shape-checked
        and parsed before it replaces the file (atomic rename), so a bad body is a 422 and the on-disk config
        can never be corrupted. Connectors are restarted **only** when something they read changed
        (data_mode, keys, connectors, budget); a UI/cargo/signals tweak leaves the feeds alone, a broker
        change is applied to the bot in place.
        """
        if not isinstance(update, dict):
            raise HTTPException(422, "body must be a JSON object")
        update = _scrub_config_update(update)
        update.pop("_meta", None)
        if "app" in update and isinstance(update["app"], dict):
            update["app"].pop("no_scheduler", None)
        update = settings.filter_api_update(update)
        before = json.loads(json.dumps(settings.masked(), default=str))
        try:
            settings.save(update)
        except ValueError as e:
            raise HTTPException(422, f"config rejected: {e}") from e
        except Exception as e:  # noqa: BLE001
            raise HTTPException(500, f"could not write config: {redact_secrets(str(e))}") from e
        after = json.loads(json.dumps(settings.masked(), default=str))
        changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        sched = sched_of(request)
        restarted = False
        if any(k in changed for k in ("data_mode", "keys", "connectors", "budget")):
            with contextlib.suppress(Exception):
                await sched.restart()
            restarted = True
        elif "trading" in changed:
            with contextlib.suppress(Exception):
                await sched.apply_broker_change()
        cfg = settings.masked()
        cfg["_meta"] = {"path": str(settings.path), "exists": settings.path.exists(), "restarted": restarted,
                        "changed": changed}
        return cfg

    # -------------------------------------------------------------- connectors
    @app.post("/api/connectors/{name}/{action}")
    async def api_connector_action(request: Request, name: str, action: str) -> Any:
        sched = sched_of(request)
        if name == "bot":
            # The Connectors screen shows the trading bot as a synthetic row (Scheduler.bot_status); its buttons
            # drive the strategy loop, not a data connector.
            if action in ("start", "stop"):
                return await api_bot_action(request, action)
            if action == "test":
                st = sched.bot_status()
                return {"name": "bot", "ok": st.state != "error", "detail": st.detail, "status": dump(st)}
            raise HTTPException(404, "unknown action; use test|start|stop")
        if name == "alpaca" and action == "test":
            # Not a data feed: one read of the account with the saved keys, on a throwaway client. Sends no order.
            from .trading.alpaca import AlpacaBroker
            broker = AlpacaBroker(db_of(request), settings)
            try:
                ok, detail = await broker.test()
            except Exception as e:  # noqa: BLE001
                ok, detail = False, f"{type(e).__name__}: {e}"
            finally:
                with contextlib.suppress(Exception):
                    await broker.close()
            # the success text carries the account number, which the page has no use for
            return {"name": name, "ok": bool(ok), "detail": "account answered" if ok else redact_secrets(str(detail))}
        if name not in sched.connectors:
            raise HTTPException(404, f"unknown connector '{name}'" +
                                (f" ({sched.skipped[name]})" if name in sched.skipped else ""))
        if action == "test":
            ok, detail = await sched.test_connector(name)
            return {"name": name, "ok": bool(ok), "detail": redact_secrets(str(detail)), "status": dump(sched.connectors[name].status)}
        if action in ("start", "stop") and active_replay_id() is not None:
            # A connector (re)started under a running replay would take the process clock back and write/publish
            # present-day rows into the blind window (BR-2); the same 409 as /api/sim/speed and /api/sim/pause.
            raise HTTPException(409, "a replay owns the clock; stop it (POST /api/sim/replay/stop) before "
                                     "starting or stopping a connector")
        if action == "start":
            return {"name": name, "ok": True, "status": dump(await sched.start_connector(name))}
        if action == "stop":
            return {"name": name, "ok": True, "status": dump(await sched.stop_connector(name))}
        raise HTTPException(404, "unknown action; use test|start|stop")

    @app.get("/api/connectors")
    async def api_connectors(request: Request) -> Any:
        sched = sched_of(request)
        return {"connectors": dump(_blind_statuses(await sched.statuses())), "skipped": sched.skipped, "budget": sched.budget()}

    # -------------------------------------------------------------------- logs
    @app.get("/api/logs")
    async def api_logs(request: Request, limit: int = Query(200, ge=1, le=500), level: Optional[str] = None) -> Any:
        # Log lines are stamped with the app clock and carry what the bot/broker saw at that clock (prices, fills).
        # While a replay runs the Terminal must not read lines stamped after the replay clock (BR-4).
        return sched_of(request).log_lines(limit=limit, level=level, upto=_blind_upto())

    # --------------------------------------------------------------------- ws
    @app.websocket("/ws")
    async def ws_stream(ws: WebSocket) -> None:
        await ws.accept()
        sched: Scheduler = ws.app.state.scheduler
        q = bus.queue(set(WS_TOPICS))
        send_lock = asyncio.Lock()

        async def send(topic: str, data: Any) -> None:
            async with send_lock:
                await ws.send_text(json.dumps({"topic": topic, "data": dump(data)}, default=str))

        async def pump() -> None:
            batches: dict[str, list[Any]] = {t: [] for t in WS_BATCHED}
            next_flush = asyncio.get_running_loop().time() + WS_BATCH_SECONDS
            while True:
                loop_now = asyncio.get_running_loop().time()
                timeout = max(0.0, next_flush - loop_now)
                try:
                    topic, data = await asyncio.wait_for(q.get(), timeout=timeout)
                    if topic in WS_BATCHED:
                        b = batches[topic]
                        b.append(data)
                        if len(b) >= WS_MAX_BATCH:
                            await send(topic, b)
                            batches[topic] = []
                    else:
                        await send(topic, data)
                except asyncio.TimeoutError:
                    pass
                if asyncio.get_running_loop().time() >= next_flush:
                    for topic, b in batches.items():
                        if b:
                            await send(topic, b)
                            batches[topic] = []
                    next_flush = asyncio.get_running_loop().time() + WS_BATCH_SECONDS

        async def listen() -> None:
            # Clients may send {"type":"ping"}; anything else is ignored. Disconnect ends the session.
            while True:
                msg = await ws.receive_text()
                if msg.strip().lower() in ('{"type":"ping"}', '{"type": "ping"}', "ping"):
                    await send("pong", {"ts": utcnow().isoformat()})

        try:
            await send("hello", {"app": "TankerWatch", "version": __version__, "data_mode": sched.data_mode,
                                 "batched_topics": sorted(WS_BATCHED), "topics": sorted(WS_TOPICS)})
            for st in _blind_statuses(await sched.statuses()):
                await send("status", st)
            tasks = [asyncio.create_task(pump(), name="ws:pump"), asyncio.create_task(listen(), name="ws:listen")]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
            for t in pending:
                t.cancel()
            for t in done:
                exc = t.exception()
                if exc and not isinstance(exc, (WebSocketDisconnect, RuntimeError)):
                    log.debug("ws task ended: %s", exc)
        except WebSocketDisconnect:
            pass
        except Exception as e:  # noqa: BLE001
            log.debug("ws closed: %s", e)
        finally:
            bus.drop_queue(q)
            with contextlib.suppress(Exception):
                await ws.close()

    # ------------------------------------------------------- optional routers
    # Donald's screens ship their own routers; they land via his PRs (#3-#7 merged, #8-#14 pending), so include
    # them lazily and carry on without the ones that are absent. Must come before the StaticFiles mount.
    for mod_name in OPTIONAL_ROUTERS:
        try:
            router = getattr(importlib.import_module(mod_name), "router")
        except ImportError as e:
            log.debug("optional router %s not available: %s", mod_name, e)
            continue
        except Exception as e:  # noqa: BLE001 - a broken optional module must not take the API down
            log.warning("optional router %s failed to load: %s: %s", mod_name, type(e).__name__, e)
            continue
        app.include_router(router)
        log.info("included router %s", mod_name)

    # ------------------------------------------------------------------ static
    if WEB_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
    else:  # pragma: no cover - web/ missing is a packaging error, but keep the API alive
        @app.get("/")
        async def no_web() -> Any:
            return JSONResponse(status_code=404, content={"error": "web/ directory not found", "web_dir": str(WEB_DIR)})

    return app


app = create_app()

__all__ = ["app", "create_app", "dump", "WEB_DIR", "WS_TOPICS", "WS_BATCHED", "OPTIONAL_ROUTERS"]
