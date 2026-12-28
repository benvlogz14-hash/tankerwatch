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
from datetime import timedelta
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .bus import bus
from .config import ROOT, settings
from .db import Database, get_db
from .models import Order, clock_offset, realnow, utcnow
from .scheduler import Scheduler

log = logging.getLogger("tankerwatch.api")

WEB_DIR = ROOT / "web"
WS_TOPICS = {"position", "static", "cargo", "aircraft", "price", "signal", "order", "fill", "status", "log"}
WS_BATCHED = {"position", "aircraft", "cargo"}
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
    detail = f"{type(exc).__name__}: {exc}" if exc else "module not available"
    return JSONResponse(status_code=503, content={"error": f"{what} unavailable", "detail": detail})


def lazy(module: str) -> Any:
    """Import ``tankerwatch.<module>`` at call time (raises ImportError if missing)."""
    return importlib.import_module(f"tankerwatch.{module}")


async def _count(db: Database, sql: str, params: tuple = ()) -> int:
    cur = await db.conn.execute(sql, params)
    row = await cur.fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def _scrub_config_update(update: dict[str, Any]) -> dict[str, Any]:
    """Drop masked key values so a round-tripped GET body never overwrites real secrets."""
    out = dict(update)
    keys = out.get("keys")
    if isinstance(keys, dict):
        cleaned = {}
        for k, v in keys.items():
            if v is None:
                continue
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


class OrderRequest(BaseModel):
    symbol: str = Field(default_factory=lambda: str(settings.get("trading.instrument", "CL=F")))
    side: str = Field(pattern="^(buy|sell)$")
    qty: float = Field(gt=0)
    type: str = Field(default="market", pattern="^(market|limit)$")
    limit_price: Optional[float] = None
    #: Named paper account ('bot' | 'jeffrey' | 'donald' | ...). Anything but 'bot' is paper-only.
    account: str = Field(default="bot", min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")
    #: Where the order came from; 'dashboard' (the Paper Desk card) forces the paper broker.
    origin: Optional[str] = Field(default=None, max_length=32)
    #: Only 'paper' may be named here; the live broker is chosen in config, never per order.
    broker: Optional[str] = Field(default=None, max_length=16)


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

    def db_of(request: Request) -> Database:
        return request.app.state.db

    def sched_of(request: Request) -> Scheduler:
        return request.app.state.scheduler

    # ------------------------------------------------------------------ status
    @app.get("/api/status")
    async def api_status(request: Request) -> Any:
        db, sched = db_of(request), sched_of(request)
        since = (utcnow() - timedelta(hours=48)).isoformat()
        counts = {
            "vessels": await _count(db, "SELECT COUNT(*) FROM vessels"),
            "positions_48h": await _count(db, "SELECT COUNT(*) FROM positions WHERE ts>=?", (since,)),
            "tracked_vessels_48h": await _count(db, "SELECT COUNT(DISTINCT mmsi) FROM positions WHERE ts>=?", (since,)),
            "cargo_estimates": await _count(db, "SELECT COUNT(*) FROM cargo"),
            "aircraft": await _count(db, "SELECT COUNT(*) FROM aircraft"),
            "prices": await _count(db, "SELECT COUNT(*) FROM prices"),
            "signals": await _count(db, "SELECT COUNT(*) FROM signals"),
            "orders": await _count(db, "SELECT COUNT(*) FROM orders"),
            "fills": await _count(db, "SELECT COUNT(*) FROM fills"),
            "region_stats": await _count(db, "SELECT COUNT(*) FROM region_stats"),
        }
        bot_info: dict[str, Any] = {"available": sched.bot is not None, "running": False, "halted": False,
                                    "halt_reason": "", "broker": settings.get("trading.broker", "paper"),
                                    "instrument": settings.get("trading.instrument", "CL=F"),
                                    "live_enabled": bool(settings.get("trading.live_enabled", False))
                                    and settings.get("trading.live_ack") == "I UNDERSTAND"}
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
            "connectors": dump(await sched.statuses()),
            "budget": sched.budget(),
            "bot": bot_info,
            "counts": counts,
            "scheduler": sched.summary(),
        }

    # ----------------------------------------------------------------- vessels
    async def _vessel_rows(db: Database, max_age_hours: float = 48) -> list[dict[str, Any]]:
        positions = await db.latest_positions(max_age_hours=max_age_hours)
        statics = {v.mmsi: v for v in await db.list_vessels(limit=20000)}
        cargo = await db.latest_cargo()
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
                "destination": v.destination if v else None,
                "eta": v.eta if v else None,
                "ts": p.ts.isoformat(), "lat": p.lat, "lon": p.lon, "sog_kn": p.sog_kn, "cog_deg": p.cog_deg,
                "heading_deg": p.heading_deg, "nav_status": p.nav_status, "draught_m": p.draught_m, "source": p.source,
                "state": c.state if c else "unknown",
                "laden_fraction": c.laden_fraction if c else None,
                "cargo_tonnes": c.cargo_tonnes if c else None,
                "cargo_bbl": c.cargo_bbl if c else None,
                "confidence": c.confidence if c else None,
                "method": c.method if c else None,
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
        static = await db.get_vessel(mmsi)
        cur = await db.conn.execute("SELECT * FROM positions WHERE mmsi=? ORDER BY id DESC LIMIT 1", (mmsi,))
        r = await cur.fetchone()
        pos = db._row_pos(r) if r else None
        cargo = (await db.latest_cargo()).get(mmsi)
        if static is None and pos is None:
            raise HTTPException(404, f"vessel {mmsi} not found")
        region = None
        if pos is not None:
            with contextlib.suppress(Exception):
                region = lazy("analytics.regions").region_of(pos.lat, pos.lon)
        return {"mmsi": mmsi, "static": dump(static), "position": dump(pos), "cargo": dump(cargo), "region": region}

    @app.get("/api/vessels/{mmsi}/track")
    async def api_vessel_track(request: Request, mmsi: int,
                               hours: float = Query(24 * 14, gt=0, le=24 * 365),
                               limit: int = Query(5000, ge=1, le=100000)) -> Any:
        return dump(await db_of(request).track(mmsi, hours=hours, limit=limit))

    @app.get("/api/vessels/{mmsi}/cargo")
    async def api_vessel_cargo(request: Request, mmsi: int, limit: int = Query(2000, ge=1, le=100000)) -> Any:
        return dump(await db_of(request).cargo_history(mmsi, limit=limit))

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
                    await pb.mark(str(price.symbol), float(close))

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

    @app.get("/api/trading/portfolio")
    async def api_portfolio(request: Request, account: str = AccountQ) -> Any:
        bot = bot_or_none(request)
        if bot is None:
            return unavailable("trading")
        try:
            if account.lower() == "bot":
                return dump(await bot.portfolio())
            pb = await paper_broker_of(request)
            return dump(await pb.portfolio(account.lower()))
        except Exception as e:  # noqa: BLE001
            return unavailable("portfolio", e)

    @app.get("/api/trading/orders")
    async def api_orders(request: Request, limit: int = Query(500, ge=1, le=10000), account: str = AccountQ) -> Any:
        return dump(await db_of(request).orders(limit=limit, account=account.lower()))

    @app.get("/api/trading/fills")
    async def api_fills(request: Request, limit: int = Query(2000, ge=1, le=100000), account: str = AccountQ) -> Any:
        return dump(await db_of(request).fills(limit=limit, account=account.lower()))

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
        for row in rows:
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
        if action not in ("start", "stop", "reset"):
            raise HTTPException(404, "unknown action; use start|stop|reset")
        bot = bot_or_none(request)
        if bot is None:
            return unavailable("trading")
        db = db_of(request)
        try:
            if action == "start":
                await bot.start()
            elif action == "stop":
                await bot.stop()
            else:
                if getattr(bot, "running", False):
                    await bot.stop()
                if hasattr(bot, "reset"):
                    r = bot.reset()
                    if asyncio.iscoroutine(r):
                        await r
                else:
                    for table in ("orders", "fills", "equity_curve"):
                        await db.conn.execute(f"DELETE FROM {table}")
                    await db.conn.commit()
        except Exception as e:  # noqa: BLE001
            log.exception("bot %s failed", action)
            return JSONResponse(status_code=500, content={"error": f"bot {action} failed", "detail": f"{type(e).__name__}: {e}"})
        status = sched_of(request).bot_status()
        await bus.publish("status", status)
        return {"ok": True, "action": action, "running": bool(getattr(bot, "running", False)),
                "halted": bool(getattr(bot, "halted", False)), "status": dump(status)}

    @app.post("/api/trading/order")
    async def api_manual_order(request: Request, req: OrderRequest) -> Any:
        """Manual order. PAPER-ONLY RULE: ``origin == 'dashboard'`` or ``account != 'bot'`` always fills on the
        paper broker whatever ``trading.broker`` is, and the response carries ``broker: 'paper'``. Naming a live
        broker in the body is refused (422): the live broker is chosen in config, never per order."""
        bot = bot_or_none(request)
        if bot is None:
            return unavailable("trading")
        if req.type == "limit" and req.limit_price is None:
            raise HTTPException(422, "limit orders need limit_price")
        named = (req.broker or "").strip().lower()
        if named and named != "paper":
            raise HTTPException(422, f"broker '{named}' cannot be named per order; dashboard and named-account "
                                     f"orders are paper-only and the live broker is chosen in config")
        account = req.account.strip().lower()
        force_paper = paper_only(req)
        configured = str(settings.get("trading.broker", "paper")).lower()
        if force_paper and account == "bot" and configured != "paper":
            account = "bot-paper"        # the live bot's rows stay the live bot's; its paper shadow gets its own book
        origin = (req.origin or "api").strip().lower()
        order = Order(id=f"man-{uuid.uuid4().hex[:12]}", ts=utcnow(), symbol=req.symbol, side=req.side,  # type: ignore[arg-type]
                      qty=req.qty, type=req.type, limit_price=req.limit_price,  # type: ignore[arg-type]
                      broker="paper" if force_paper else configured, account=account,
                      note=f"manual order via {origin} ({account})")
        try:
            if force_paper:
                pb = await paper_broker_of(request)
                await _prime_mark(request, pb, order.symbol)      # prime the mark so market orders fill now
                order = await pb.submit(order)
            else:
                broker = getattr(bot, "broker", None)
                if broker is not None and getattr(broker, "name", "") == "paper" and hasattr(broker, "submit"):
                    result = await broker.submit(order)
                elif hasattr(bot, "submit"):
                    result = await bot.submit(order)              # live venue: bot path enforces the live gate
                else:
                    return unavailable("order submission")
                if isinstance(result, Order):
                    order = result
                await db_of(request).upsert_order(order)
        except ImportError as e:
            return unavailable("paper broker", e)
        except Exception as e:  # noqa: BLE001
            log.exception("manual order failed")
            return JSONResponse(status_code=500, content={"error": "order failed", "detail": f"{type(e).__name__}: {e}"})
        out = dump(order)
        out["paper_only"] = force_paper
        return out

    # ------------------------------------------------------------------ config
    @app.get("/api/config")
    async def api_config_get() -> Any:
        cfg = settings.masked()
        cfg["_meta"] = {"path": str(settings.path), "exists": settings.path.exists()}
        return cfg

    @app.put("/api/config")
    async def api_config_put(request: Request, update: dict[str, Any]) -> Any:
        if not isinstance(update, dict):
            raise HTTPException(422, "body must be a JSON object")
        update = _scrub_config_update(update)
        update.pop("_meta", None)
        if "app" in update and isinstance(update["app"], dict):
            update["app"].pop("no_scheduler", None)
        try:
            settings.save(update)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(500, f"could not write config: {e}") from e
        sched = sched_of(request)
        with contextlib.suppress(Exception):
            await sched.restart()
        cfg = settings.masked()
        cfg["_meta"] = {"path": str(settings.path), "exists": settings.path.exists(), "restarted": True}
        return cfg

    # -------------------------------------------------------------- connectors
    @app.post("/api/connectors/{name}/{action}")
    async def api_connector_action(request: Request, name: str, action: str) -> Any:
        sched = sched_of(request)
        if name not in sched.connectors:
            raise HTTPException(404, f"unknown connector '{name}'" +
                                (f" ({sched.skipped[name]})" if name in sched.skipped else ""))
        if action == "test":
            ok, detail = await sched.test_connector(name)
            return {"name": name, "ok": bool(ok), "detail": detail, "status": dump(sched.connectors[name].status)}
        if action == "start":
            return {"name": name, "ok": True, "status": dump(await sched.start_connector(name))}
        if action == "stop":
            return {"name": name, "ok": True, "status": dump(await sched.stop_connector(name))}
        raise HTTPException(404, "unknown action; use test|start|stop")

    @app.get("/api/connectors")
    async def api_connectors(request: Request) -> Any:
        sched = sched_of(request)
        return {"connectors": dump(await sched.statuses()), "skipped": sched.skipped, "budget": sched.budget()}

    # -------------------------------------------------------------------- logs
    @app.get("/api/logs")
    async def api_logs(request: Request, limit: int = Query(200, ge=1, le=500), level: Optional[str] = None) -> Any:
        return sched_of(request).log_lines(limit=limit, level=level)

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
            for st in await sched.statuses():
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
    # Donald's screens ship their own routers (api_markets, api_compare, api_voyages); they land via his PRs,
    # so include them lazily and carry on without them when absent. Must come before the StaticFiles mount.
    # Donald: tracker router here
    for mod_name in ("tankerwatch.api_markets", "tankerwatch.api_compare", "tankerwatch.api_voyages"):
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

__all__ = ["app", "create_app", "dump", "WEB_DIR", "WS_TOPICS", "WS_BATCHED"]
