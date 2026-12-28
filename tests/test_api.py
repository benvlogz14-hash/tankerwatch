"""API + scheduler tests. Uses a temp data dir / temp config and disables connector startup."""
from __future__ import annotations

import asyncio
import os
import tempfile
from datetime import timedelta
from pathlib import Path

# --- environment must be set before tankerwatch.config is imported -------------------------------
_TMP = Path(tempfile.mkdtemp(prefix="tw-test-"))
os.environ["TW_APP__DATA_DIR"] = str(_TMP / "data")
os.environ["TW_CONFIG"] = str(_TMP / "config.yaml")
os.environ["TW_DATA_MODE"] = "simulation"
os.environ["TW_APP__NO_SCHEDULER"] = "1"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tankerwatch import api as api_mod  # noqa: E402
from tankerwatch.bus import bus  # noqa: E402
from tankerwatch.config import settings  # noqa: E402
from tankerwatch.ingest.base import Connector  # noqa: E402
from tankerwatch.models import ConnectorStatus, Order, Position, PricePoint, Signal, utcnow  # noqa: E402
from tankerwatch.scheduler import Scheduler, make_log_entry, normalise_log  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WEB_INDEX = ROOT / "web" / "index.html"


@pytest.fixture(scope="module", autouse=True)
def placeholder_index():
    """Create a tiny web/index.html ONLY if none exists (another agent writes the real one)."""
    created = False
    if not WEB_INDEX.exists():
        WEB_INDEX.parent.mkdir(parents=True, exist_ok=True)
        WEB_INDEX.write_text("<!doctype html><!-- tw-test-placeholder --><title>TankerWatch</title><h1>TANKER.WATCH</h1>")
        created = True
    yield
    if created and WEB_INDEX.exists() and "tw-test-placeholder" in WEB_INDEX.read_text():
        WEB_INDEX.unlink()


@pytest.fixture(scope="module")
def client():
    """App client on a fresh, empty database with the scheduler disabled.

    pytest imports every test module before running any test, so sibling modules may have
    re-pointed the TW_* environment and the process-wide ``get_db()`` singleton by the time
    this fixture runs. Pin everything this module relies on explicitly.
    """
    import tankerwatch.db as dbmod
    settings.data.setdefault("app", {})["no_scheduler"] = "1"
    settings.data["app"]["data_dir"] = str(_TMP / "data")
    settings.data["data_mode"] = "simulation"
    dbmod._db = None  # force a fresh Database at the data_dir above
    app = api_mod.create_app()
    with TestClient(app) as c:
        yield c
    dbmod._db = None


# ------------------------------------------------------------------------------------- REST
def test_status_ok(client):
    r = client.get("/api/status")
    assert r.status_code == 200
    body = r.json()
    assert body["data_mode"] == "simulation"
    assert isinstance(body["connectors"], list)
    assert any(c["name"] == "bot" and c["kind"] == "broker" for c in body["connectors"])
    assert body["budget"]["cap_usd"] == 150.0
    assert body["counts"]["vessels"] == 0
    assert body["scheduler"]["disabled"] is True
    # R3: the ceilings reported are the ones in effect (a config value above 1.0 behaves as 1.0)
    settings.data["trading"]["max_gross_pct"] = 1.5
    try:
        bot = client.get("/api/status").json()["bot"]
        assert bot["max_gross_pct"] == 1.0 and bot["max_notional_pct"] <= 1.0
    finally:
        settings.data["trading"]["max_gross_pct"] = 1.0


def test_status_reports_the_instrument_the_bot_really_trades(client):
    """DH-4: a futures symbol in config falls back to USO in the bot (R1); /api/status must say USO too, and
    keep the configured value in a separate field so nobody is told one instrument and traded another."""
    from tankerwatch.api import effective_instrument

    old = settings.data["trading"].get("instrument", "USO")
    try:
        settings.data["trading"]["instrument"] = "CL=F"
        bot = client.get("/api/status").json()["bot"]
        assert bot["instrument"] == "USO" and bot["configured_instrument"] == "CL=F"
        assert effective_instrument(None) == "USO"
        settings.data["trading"]["instrument"] = "bno"
        assert client.get("/api/status").json()["bot"]["instrument"] == "BNO"

        class FakeBot:
            instrument = "BNO"

        assert effective_instrument(FakeBot()) == "BNO"
    finally:
        settings.data["trading"]["instrument"] = old


def test_vessels_empty(client):
    r = client.get("/api/vessels")
    assert r.status_code == 200
    assert r.json() == []
    assert client.get("/api/vessels?state=laden&cls=VLCC&q=foo&limit=5").json() == []
    assert client.get("/api/vessels/123456789").status_code == 404
    assert client.get("/api/vessels/123456789/track").json() == []
    assert client.get("/api/vessels/123456789/cargo").json() == []
    # Tracker screen: legs of a vessel we have never seen -> 404 (analytics.voyages.legs_payload returns None)
    assert client.get("/api/vessels/123456789/legs?hours=48").status_code == 404
    assert client.get("/api/vessels/123456789/legs?hours=0").status_code == 422


def test_ws_topics_cover_donalds_screens():
    """The /ws whitelist carries the replay clock, research-run and briefing topics his screens subscribe to."""
    assert {"sim", "research", "briefing"} <= api_mod.WS_TOPICS
    assert {"tankerwatch.api_news", "tankerwatch.api_briefing", "tankerwatch.api_voice", "tankerwatch.api_research",
            "tankerwatch.api_markets", "tankerwatch.api_compare", "tankerwatch.api_voyages"} <= set(api_mod.OPTIONAL_ROUTERS)


def test_misc_read_routes(client):
    assert client.get("/api/aircraft").json() == []
    s = client.get("/api/cargo/summary").json()
    assert s["vessels_with_estimate"] == 0 and s["laden_bbl"] == 0
    reg = client.get("/api/fleet/regions").json()
    assert isinstance(reg["latest"], list) and isinstance(reg["history"], list) and isinstance(reg["regions"], list)
    pr = client.get("/api/prices?symbol=CL%3DF").json()
    assert pr["symbol"] == "CL=F" and pr["points"] == [] and pr["latest"] is None
    sg = client.get("/api/signals").json()
    assert sg["latest"] is None and sg["history"] == []
    assert client.get("/api/signals/features").status_code == 200
    assert client.get("/api/trading/orders").json() == []
    assert client.get("/api/trading/fills").json() == []
    assert client.get("/api/trading/equity").json() == []
    assert client.get("/api/logs").status_code == 200
    # analytics/trading may or may not exist yet: either a real answer or a helpful 503
    for path in ("/api/signals/backtest?days=10", "/api/trading/portfolio"):
        r = client.get(path)
        assert r.status_code in (200, 503), path
        if r.status_code == 503:
            assert "error" in r.json()


def test_config_masks_keys(client):
    r = client.get("/api/config")
    assert r.status_code == 200
    cfg = r.json()
    assert "keys" in cfg
    assert all(("•" in v or v == "") for v in cfg["keys"].values())


def test_config_put_writes_key_and_masks(client):
    r = client.put("/api/config", json={"keys": {"aisstream": "abcd1234efgh5678"}})
    assert r.status_code == 200
    assert r.json()["keys"]["aisstream"].endswith("5678")
    assert "abcd1234" not in r.json()["keys"]["aisstream"]
    # written to the temp config, not the project config
    assert settings.path != ROOT / "config.yaml"
    assert settings.path.exists()
    assert "abcd1234efgh5678" in settings.path.read_text()
    assert settings.key("aisstream") == "abcd1234efgh5678"
    g = client.get("/api/config").json()
    assert g["keys"]["aisstream"] == "•" * 8 + "5678"
    # a masked value round-tripped back must not overwrite the real key
    client.put("/api/config", json={"keys": {"aisstream": g["keys"]["aisstream"]}})
    assert settings.key("aisstream") == "abcd1234efgh5678"
    # live trading cannot be armed without the typed acknowledgement
    client.put("/api/config", json={"trading": {"live_enabled": True}})
    assert settings.get("trading.live_enabled") is False


def test_connector_routes(client):
    assert client.post("/api/connectors/does-not-exist/test").status_code == 404
    r = client.get("/api/connectors")
    assert r.status_code == 200 and "connectors" in r.json()


def test_bot_row_buttons_reach_the_trading_bot(client):
    """The Connectors screen's synthetic 'bot' row posts to /api/connectors/bot/<action>; those must not 404."""
    t = client.post("/api/connectors/bot/test")
    assert t.status_code == 200 and t.json()["name"] == "bot" and "detail" in t.json()
    for action in ("stop", "start", "stop"):
        r = client.post(f"/api/connectors/bot/{action}")
        assert r.status_code == 200, (action, r.text)
        body = r.json()
        assert body["ok"] is True and body["action"] == action
        assert body["running"] is (action == "start")
    assert client.post("/api/connectors/bot/bogus").status_code == 404


def test_manual_order_validation(client):
    r = client.post("/api/trading/order", json={"symbol": "CL=F", "side": "hold", "qty": 1})
    assert r.status_code == 422
    r = client.post("/api/trading/order", json={"symbol": "CL=F", "side": "buy", "qty": 1, "type": "market"})
    assert r.status_code == 422 and "R1" in r.text                           # futures are never tradable


def test_paper_desk_order_and_accounts(client, monkeypatch):
    """Paper Desk card: origin 'dashboard' + a named account always lands on the paper broker, after the briefing
    (R5 binds every account, finding 5)."""
    client.portal.call(client.app.state.db.add_prices,
                       [PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="test")])
    body = {"symbol": "USO", "side": "buy", "qty": 1, "origin": "dashboard", "account": "donald", "broker": "paper"}
    r = client.post("/api/trading/order", json=body)
    assert r.status_code == 422 and r.json()["detail"].startswith("briefing not ready (R5): "), r.text
    from tankerwatch.trading import bot as bot_mod
    async def _ready(db, symbol):
        return {"ready": True, "blockers": [], "sources": {}, "simulated": True, "summary": "t", "symbol": symbol}
    monkeypatch.setattr(bot_mod, "build_briefing", _ready)
    r = client.post("/api/trading/order", json=body)
    assert r.status_code in (200, 503), r.text
    if r.status_code == 200:
        o = r.json()
        assert o["broker"] == "paper" and o["account"] == "donald" and o["paper_only"] is True
        assert o["status"] == "filled"
        assert [x["account"] for x in client.get("/api/trading/orders?account=donald").json()] == ["donald"]
        bot_orders = client.get("/api/trading/orders").json()           # default account = bot
        assert all(x["account"] == "bot" for x in bot_orders) and o["id"] not in {x["id"] for x in bot_orders}
    # a live broker can never be named per order
    r = client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 1, "broker": "alpaca"})
    assert r.status_code == 422
    r = client.get("/api/trading/accounts")
    assert r.status_code in (200, 503)
    if r.status_code == 200:
        names = [x["account"] for x in r.json()]
        assert names[:3] == ["bot", "jeffrey", "donald"]
        bot_row = r.json()[0]                      # paper broker configured: the 'bot' book IS the bot's
        assert bot_row["is_bot"] is True and "bot_running" in bot_row and "paper_shadow" not in bot_row
        assert all({"account", "equity", "cash", "day_pnl", "positions_count"} <= set(x) for x in r.json())
    pf = client.get("/api/trading/portfolio?account=jeffrey")
    assert pf.status_code in (200, 503)
    if pf.status_code == 200:
        assert pf.json()["account"] == "jeffrey" and pf.json()["cash"] == 100_000


def test_vessel_latest_fields_hidden_while_the_clock_is_back(client):
    """Finding 7: destination / ETA come from today's statics row; while the read cap is earlier than the real clock
    (a replay, or the clock offset back) they are null and the payload says ``hidden_during_replay``. The detail's
    position is the newest one at or before the clock, never a later one."""
    from tankerwatch.models import VesselStatic, set_clock_offset
    db = client.app.state.db
    now = utcnow()
    client.portal.call(db.upsert_vessel, VesselStatic(mmsi=777000001, name="HIDDEN TEST", destination="ROTTERDAM",
                                                      eta="12-31 06:00", ship_type=84, updated_at=now))
    client.portal.call(db.add_positions, [
        Position(mmsi=777000001, ts=now - timedelta(days=10), lat=25.0, lon=55.0, sog_kn=11.0, draught_m=18.0, source="t"),
        Position(mmsi=777000001, ts=now - timedelta(hours=1), lat=35.0, lon=15.0, sog_kn=12.0, draught_m=20.0, source="t")])
    try:
        row = [r for r in client.get("/api/vessels").json() if r["mmsi"] == 777000001][0]
        assert row["destination"] == "ROTTERDAM" and row["eta"] == "12-31 06:00" and row["hidden_during_replay"] is False
        det = client.get("/api/vessels/777000001").json()
        assert det["static"]["destination"] == "ROTTERDAM" and det["hidden_during_replay"] is False
        assert det["position"]["lat"] == 35.0
        # the clock goes back ten days (what a replay does)
        set_clock_offset(-timedelta(days=10) + timedelta(minutes=5))
        row = [r for r in client.get("/api/vessels?max_age_hours=48").json() if r["mmsi"] == 777000001][0]
        assert row["destination"] is None and row["eta"] is None and row["hidden_during_replay"] is True
        assert row["lat"] == 25.0                                       # the position at the clock, not today's
        det = client.get("/api/vessels/777000001").json()
        assert det["hidden_during_replay"] is True and det["static"]["destination"] is None and det["static"]["eta"] is None
        assert det["static"]["name"] == "HIDDEN TEST"                   # reference data stays
        assert det["position"]["lat"] == 25.0                           # never the position from after the clock
    finally:
        set_clock_offset(None)


def test_equity_reads_are_capped_at_the_clock(client):
    """Finding 8: /api/trading/equity never returns a row from after the (replay) clock, and only the active book's
    rows (practice while no replay runs)."""
    from tankerwatch.models import set_clock_offset
    db = client.app.state.db
    now = utcnow()
    client.portal.call(db.add_equity, now - timedelta(days=20), 100_500.0, 100_500.0, "capped")
    client.portal.call(db.add_equity, now - timedelta(hours=1), 101_000.0, 101_000.0, "capped")
    client.portal.call(db.add_equity, now - timedelta(days=20, hours=-1), 90_000.0, 90_000.0, "capped", "rp-old")
    try:
        rows = client.get("/api/trading/equity?account=capped").json()
        assert [r["equity"] for r in rows] == [100_500.0, 101_000.0] and all(r["replay_id"] is None for r in rows)
        set_clock_offset(-timedelta(days=10))
        rows = client.get("/api/trading/equity?account=capped").json()
        assert [r["equity"] for r in rows] == [100_500.0]                # the row from the real present is gone
    finally:
        set_clock_offset(None)


def test_static_index_and_vendor(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    r = client.get("/vendor/leaflet-1.9.4/dist/leaflet.css")
    assert r.status_code == 200
    assert "css" in r.headers["content-type"]
    assert client.get("/api/does-not-exist").status_code == 404


def test_websocket_hello_and_batching(client):
    with client.websocket_connect("/ws") as ws:
        hello = ws.receive_json()
        assert hello["topic"] == "hello"
        assert "position" in hello["data"]["batched_topics"]
        # initial status frames (one per connector + bot)
        first = ws.receive_json()
        assert first["topic"] == "status"
        n_status = len(client.get("/api/status").json()["connectors"])
        for _ in range(n_status - 1):
            assert ws.receive_json()["topic"] == "status"
        # positions published on the bus arrive coalesced into one array frame; prices individually
        now = utcnow()
        for i in range(3):
            client.portal.call(bus.publish, "position", Position(mmsi=100 + i, ts=now, lat=1.0, lon=2.0, source="test"))
        client.portal.call(bus.publish, "price", PricePoint(symbol="CL=F", ts=now, close=70.5, source="test"))
        # The shared app may also emit 'order'/'fill' frames here: the paper broker is marked from the bus, so a
        # paper order left resting by a sibling test fills on this price. Keep the first frame of each topic.
        topics: dict = {}
        for _ in range(6):
            f = ws.receive_json()
            topics.setdefault(f["topic"], f["data"])
            if {"price", "position"} <= set(topics):
                break
        assert topics["price"]["close"] == 70.5
        assert isinstance(topics["position"], list) and [p["mmsi"] for p in topics["position"]] == [100, 101, 102]


# -------------------------------------------------------------------------------- scheduler
class _FakeConn(Connector):
    def __init__(self, name, kind, requires_key=False, key_names=(), cost=0.0):
        self.name, self.kind, self.requires_key, self.key_names, self.monthly_cost_usd = name, kind, requires_key, key_names, cost
        super().__init__()

    async def run(self):  # pragma: no cover
        await self._stop.wait()


def _fake_scheduler(mode: str) -> Scheduler:
    s = Scheduler(None)
    settings.data["data_mode"] = mode
    s.connectors = {
        "aisstream": _FakeConn("aisstream", "ais", True, ("aisstream",)),
        "flights": _FakeConn("flights", "flights"),
        "prices": _FakeConn("prices", "prices"),
        "weather": _FakeConn("weather", "weather"),
        "datalastic": _FakeConn("datalastic", "ais", True, ("datalastic",), cost=99.0),
        "simulator": _FakeConn("simulator", "sim"),
    }
    return s


def test_mode_selection_and_budget():
    saved = settings.data["data_mode"]
    try:
        settings.data["keys"]["aisstream"] = ""
        settings.data["connectors"]["datalastic"] = {"enabled": False}
        assert _fake_scheduler("simulation").active_connector_names() == ["simulator"]
        live = _fake_scheduler("live").active_connector_names()
        assert "simulator" not in live and {"aisstream", "flights", "prices", "weather"} <= set(live)
        hyb = _fake_scheduler("hybrid")
        names = hyb.active_connector_names()
        assert "aisstream" not in names and "simulator" in names      # no AIS key -> sim fills the AIS gap
        assert "ais" in hyb.coverage_gaps()
        settings.data["keys"]["aisstream"] = "k"
        hyb = _fake_scheduler("hybrid")
        assert "aisstream" in hyb.active_connector_names() and hyb.coverage_gaps() == set()
        assert "simulator" not in hyb.active_connector_names()
        b = hyb.budget()
        assert b["committed_usd"] == 0.0 and b["cap_usd"] == 150.0
        settings.data["connectors"]["datalastic"] = {"enabled": True}
        b = _fake_scheduler("live").budget()
        assert b["committed_usd"] == 99.0 and b["remaining_usd"] == 51.0 and not b["over_budget"]
        assert _fake_scheduler("live").interval("region_stats") == 600
        # simulation: cadence is in simulated hours (6 h region stats, daily signal) scaled by speed_factor
        settings.data["connectors"]["simulator"]["speed_factor"] = 60.0
        assert _fake_scheduler("simulation").interval("region_stats") == 6
        assert _fake_scheduler("simulation").interval("signal") == 24
        settings.data["connectors"]["simulator"]["speed_factor"] = 1.0          # 1 sim minute per real second
        assert _fake_scheduler("simulation").interval("region_stats") == 360
        settings.data["connectors"]["simulator"]["speed_factor"] = 0.01
        assert _fake_scheduler("simulation").interval("region_stats") == 600   # never slower than live
        settings.data["connectors"]["simulator"]["speed_factor"] = 60.0
    finally:
        settings.data["data_mode"] = saved
        settings.data["keys"]["aisstream"] = ""
        settings.data["connectors"]["datalastic"] = {"enabled": False}


def test_log_ring_collects_bus_messages():
    asyncio.run(_log_ring_scenario())


async def _log_ring_scenario():
    s = Scheduler(None)
    s._unsubs.append(bus.subscribe("*", s._on_bus))
    try:
        await bus.publish("log", "plain string line")
        await bus.publish("log", {"msg": "dict line", "level": "warn"})
        await bus.publish("status", ConnectorStatus(name="aisstream", kind="ais", state="error", detail="boom"))
        await bus.publish("status", ConnectorStatus(name="aisstream", kind="ais", state="error", detail="boom"))  # dedup
        await bus.publish("order", Order(id="o1", ts=utcnow(), symbol="CL=F", side="buy", qty=1))
        await bus.publish("signal", Signal(ts=utcnow(), name="oil", value=0.1, direction="short", strength=0.4))
        lines = s.log_lines()
        msgs = [l["msg"] for l in lines]
        assert "plain string line" in msgs and "dict line" in msgs
        assert sum("boom" in m for m in msgs) == 1
        assert any(m.startswith("ORDER BUY") for m in msgs) and any(m.startswith("SIGNAL short") for m in msgs)
        assert s.log_lines(level="warn")[0]["msg"] == "dict line"
        for i in range(600):
            await bus.publish("log", f"flood {i}")
        assert len(s.logs) == 500
    finally:
        for u in s._unsubs:
            u()


def test_log_helpers():
    e = make_log_entry("x", "warn", "src")
    assert e["level"] == "warn" and e["source"] == "src" and "ts" in e
    n = normalise_log({"message": "m", "name": "n"})
    assert n["msg"] == "m" and n["source"] == "n"


def _route_paths(app) -> set[str]:
    """Every route path, descending into included routers (FastAPI >= 0.169 keeps them as one ``_IncludedRouter``)."""
    out: set[str] = set()
    stack = list(app.routes)
    while stack:
        r = stack.pop()
        p = getattr(r, "path", None)
        if p:
            out.add(p)
        inner = getattr(r, "original_router", None) or getattr(r, "router", None)
        if inner is not None:
            stack.extend(getattr(inner, "routes", []) or [])
    return out


def test_optional_routers_are_included_lazily(monkeypatch):
    """Donald's api_markets / api_compare / api_voyages routers are mounted when importable, skipped when not."""
    import sys
    import types
    from fastapi import APIRouter
    fake = types.ModuleType("tankerwatch.api_voyages")
    router = APIRouter()

    @router.get("/api/voyages/ping")
    async def ping():
        return {"ok": True}

    fake.router = router
    monkeypatch.setitem(sys.modules, "tankerwatch.api_voyages", fake)
    app = api_mod.create_app()
    # no lifespan on purpose: the shared get_db() singleton belongs to the module-scoped client
    probe = TestClient(app)
    assert probe.get("/api/voyages/ping").json() == {"ok": True}
    paths = _route_paths(app)
    assert "/api/prices" in paths and "/api/trading/accounts" in paths and "/api/vessels/{mmsi}/legs" in paths
    assert "/api/markets/watchlist" in paths and "/api/compare" in paths     # PRs #3-#7 are on main
    # routers are included before the static mount so API routes win over web/
    assert getattr(app.routes[-1], "name", "") == "web"
    # an absent module is simply skipped (None in sys.modules -> ImportError)
    monkeypatch.setitem(sys.modules, "tankerwatch.api_voyages", None)
    app2 = api_mod.create_app()
    assert TestClient(app2).get("/api/voyages/ping").status_code == 404


def test_replay_clock_caps_vessel_detail_legs_and_equity(client):
    """Blind replay (docs/REPLAY.md): with the app clock behind real time nothing later than the clock is answered by
    the Tracker's vessel detail, its voyage legs, the vessel list's voyage statics or the Paper Desk's equity curve."""
    import tankerwatch.db as dbmod
    from datetime import timedelta as _td
    from tankerwatch.models import VesselStatic, set_clock_offset

    now = utcnow().replace(microsecond=0)
    clock = now - _td(days=10)
    mmsi = 211000777

    async def seed():
        db = dbmod._db
        await db.upsert_vessel(VesselStatic(mmsi=mmsi, name="BLIND TEST", length_m=330.0, destination="ROTTERDAM", eta="2099-01-01 00:00",
                                            updated_at=now))
        await db.add_positions([Position(mmsi=mmsi, ts=clock - _td(hours=h), lat=10.0, lon=50.0 + h * 0.1, sog_kn=12.0, source="simulator")
                                for h in range(48, 0, -1)] +
                               [Position(mmsi=mmsi, ts=clock + _td(hours=h), lat=12.0, lon=60.0 + h * 0.1, sog_kn=12.0, source="simulator")
                                for h in range(1, 48)])
        for d in range(-5, 6):
            await db.add_equity(clock + _td(days=d), 100000.0 + d, 100000.0, account="bot")
        from tankerwatch.models import Fill
        for tag, when in (("past", clock - _td(days=1)), ("future", clock + _td(days=1))):
            await db.upsert_order(Order(id=f"blind-{tag}", ts=when, symbol="USO", side="buy", qty=1, status="filled", account="bot"))
            await db.add_fill(Fill(order_id=f"blind-{tag}", ts=when, symbol="USO", side="buy", qty=1, price=70.0, account="bot"))
    client.portal.call(seed)
    try:
        set_clock_offset(clock - utcnow())
        vessels = client.get("/api/vessels?max_age_hours=100").json()
        me = [v for v in vessels if v["mmsi"] == mmsi]
        assert len(me) == 1 and me[0]["ts"] <= clock.isoformat() and me[0]["eta"] is None and me[0]["destination"] is None
        assert me[0]["length_m"] == 330.0                                   # dimensions stay: the cargo physics need them
        one = client.get(f"/api/vessels/{mmsi}").json()
        assert one["position"]["ts"][:19] == (clock - _td(hours=1)).isoformat()[:19]
        assert one["static"]["eta"] is None and one["static"]["destination"] is None and one["static"]["updated_at"][:19] <= clock.isoformat()
        legs = client.get(f"/api/vessels/{mmsi}/legs?hours=720").json()
        assert legs["points"] and max(p["t"] for p in legs["points"]) <= clock.timestamp() * 1000
        for leg in legs.get("legs") or []:
            assert (leg.get("departed") or 0) <= clock.timestamp() * 1000 and (leg.get("arrived") or 0) <= clock.timestamp() * 1000
        curve = client.get("/api/trading/equity?account=bot").json()
        assert curve and all(r["ts"] <= clock.isoformat() for r in curve) and len(curve) == 6
        assert [o["id"] for o in client.get("/api/trading/orders?account=bot").json() if o["id"].startswith("blind-")] == ["blind-past"]
        assert [f["order_id"] for f in client.get("/api/trading/fills?account=bot").json() if f["order_id"].startswith("blind-")] == ["blind-past"]
    finally:
        set_clock_offset(None)
    assert client.get(f"/api/vessels/{mmsi}").json()["static"]["eta"] == "2099-01-01 00:00"      # back on the wall clock
    assert len(client.get("/api/trading/equity?account=bot").json()) >= 11
    assert len([o for o in client.get("/api/trading/orders?account=bot").json() if o["id"].startswith("blind-")]) == 2


def test_bot_log_lines_reach_the_live_log_once():
    """bot._log publishes its entry to the bus itself and marks the logging record ``tw_bus``; the scheduler's
    _BusLogHandler must skip such records or the dashboard shows every bot line twice."""
    import logging
    from tankerwatch.scheduler import _BusLogHandler

    async def go():
        loop = asyncio.get_running_loop()
        seen: list = []
        unsub = bus.subscribe("log", lambda t, d: seen.append(d))
        h = _BusLogHandler(loop)
        logger = logging.getLogger("tankerwatch.trading.bot")
        logger.addHandler(h)
        try:
            logger.info("order filled", extra={"tw_bus": True})   # the bot publishes this one itself
            logger.warning("futures are not tradable")             # a plain record is forwarded
            await asyncio.sleep(0.05)
        finally:
            logger.removeHandler(h)
            unsub()
        return [e.get("msg") for e in seen]

    msgs = asyncio.run(go())
    # (the app under test may have its own handler on the same logger, so count kinds, not copies)
    assert "futures are not tradable" in msgs and "order filled" not in msgs, msgs


def test_connector_failure_text_is_the_reason_not_the_class_name():
    from tankerwatch.ingest.base import why
    assert why(RuntimeError("adsb.lol: HTTP 403 from https://api.adsb.lol/v2/mil")) == "adsb.lol: HTTP 403 from https://api.adsb.lol/v2/mil"
    assert why(RuntimeError("")) == "RuntimeError"
    assert why(RuntimeError("x" * 500), 40).endswith("…") and len(why(RuntimeError("x" * 500), 40)) == 40
def test_finished_replay_ledger_is_readable_by_replay_id(client):
    """Jeffrey's rehearsal 1: a replay's fills live in their own partition, so once the replay handed the clock
    back ``/api/trading/fills?account=jeffrey`` was empty. ``replay_id=`` reads that book; the default stays the
    active (practice) book."""
    from datetime import datetime, timezone
    from tankerwatch.models import Fill, Order
    from tankerwatch.trading.broker import new_order_id
    db = client.app.state.db
    ts = datetime(2026, 11, 12, 23, 59, 59, tzinfo=timezone.utc)
    rid = "rp-ledger-test"
    o = Order(id=new_order_id(), ts=ts, symbol="USO", side="buy", qty=600, account="jeffrey", replay_id=rid)
    client.portal.call(db.upsert_order, o)
    client.portal.call(db.add_fill, Fill(order_id=o.id, ts=ts, symbol="USO", side="buy", qty=600, price=80.66,
                                         commission=0.0, account="jeffrey", replay_id=rid))
    assert client.get("/api/trading/fills?account=jeffrey").json() == []
    fills = client.get(f"/api/trading/fills?account=jeffrey&replay_id={rid}").json()
    assert [(f["qty"], f["price"]) for f in fills] == [(600, 80.66)]
    orders = client.get(f"/api/trading/orders?account=jeffrey&replay_id={rid}").json()
    assert [x["id"] for x in orders] == [o.id]
    assert client.get("/api/trading/fills?account=jeffrey&replay_id=bad%20id").status_code == 422
