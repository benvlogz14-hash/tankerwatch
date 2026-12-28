"""Named paper accounts: schema migration, per-account isolation, the paper-only rule, /api/trading/accounts."""
from __future__ import annotations

import asyncio
import os
import sqlite3
import tempfile
from pathlib import Path

# --- pin the config/data paths before tankerwatch.config builds its singleton -----------------------
_TMP = Path(tempfile.mkdtemp(prefix="tw-accounts-"))
os.environ.setdefault("TW_APP__DATA_DIR", str(_TMP / "data"))
os.environ.setdefault("TW_CONFIG", str(_TMP / "config.yaml"))
os.environ["TW_APP__NO_SCHEDULER"] = "1"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tankerwatch import api as api_mod  # noqa: E402
from tankerwatch.config import Settings, settings  # noqa: E402
from tankerwatch.db import Database  # noqa: E402
from tankerwatch.models import Order, PricePoint, Signal, utcnow  # noqa: E402
from tankerwatch.trading import bot as bot_mod  # noqa: E402
from tankerwatch.trading.broker import OrderRejected, new_order_id  # noqa: E402
from tankerwatch.trading.paper import PaperBroker  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WEB_INDEX = ROOT / "web" / "index.html"

# The trading tables exactly as the first build created them (no `account` column, equity keyed by ts).
OLD_SCHEMA = """
CREATE TABLE orders (id TEXT PRIMARY KEY, ts TEXT, symbol TEXT, side TEXT, qty REAL, type TEXT, limit_price REAL,
  status TEXT, broker TEXT, note TEXT);
CREATE TABLE fills (id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT, ts TEXT, symbol TEXT, side TEXT, qty REAL,
  price REAL, commission REAL);
CREATE TABLE equity_curve (ts TEXT PRIMARY KEY, equity REAL, cash REAL);
CREATE TABLE region_stats (region TEXT, ts TEXT, vessels INTEGER, laden_vessels INTEGER, laden_tonnes REAL,
  laden_bbl REAL, floating_storage_bbl REAL, loadings_bbl_per_day REAL, discharges_bbl_per_day REAL,
  avg_laden_speed_kn REAL, PRIMARY KEY(region, ts));
"""


def mk(account: str, symbol: str = "USO", side: str = "buy", qty: float = 1, type_: str = "market",
       limit: float | None = None) -> Order:
    return Order(id=new_order_id(), ts=utcnow(), symbol=symbol, side=side, qty=qty, type=type_,  # type: ignore[arg-type]
                 limit_price=limit, account=account)


# ----------------------------------------------------------------------------- migration
def test_migration_adds_account_columns_and_rekeys_equity(tmp_path):
    path = tmp_path / "old.sqlite"
    con = sqlite3.connect(path)
    con.executescript(OLD_SCHEMA)
    con.execute("INSERT INTO orders VALUES ('o1','2026-01-01T00:00:00+00:00','CL=F','buy',1,'market',NULL,'filled','paper','')")
    con.execute("INSERT INTO fills (order_id,ts,symbol,side,qty,price,commission) "
                "VALUES ('o1','2026-01-01T00:00:00+00:00','CL=F','buy',1,70.01,2.5)")
    con.execute("INSERT INTO equity_curve VALUES ('2026-01-01T00:00:00+00:00', 99997.5, 99997.5)")
    con.commit()
    con.close()

    async def go():
        db = await Database(path).connect()
        for table in ("orders", "fills", "equity_curve"):
            cols = {c["name"]: c for c in await db._columns(table)}
            assert "account" in cols, table
            assert cols["account"]["notnull"] == 1 and cols["account"]["dflt_value"].strip("'") == "bot"
        eq = {c["name"]: c for c in await db._columns("equity_curve")}
        assert eq["account"]["pk"] and eq["ts"]["pk"] and not eq["equity"]["pk"]      # PRIMARY KEY(account, ts)
        # old rows belong to the bot
        orders = await db.orders()
        assert [o.id for o in orders] == ["o1"] and orders[0].account == "bot"
        assert (await db.fills())[0].account == "bot"
        curve = await db.equity_curve()
        assert curve[0]["account"] == "bot" and curve[0]["equity"] == pytest.approx(99_997.5)
        assert await db.equity_curve(account="jeffrey") == [] and await db.orders(account="jeffrey") == []
        cur = await db.conn.execute("SELECT name FROM sqlite_master WHERE type='index' AND name='ix_region_stats_ts'")
        assert await cur.fetchone() is not None
        await db.close()
        # idempotent on reconnect; two accounts may now share a timestamp
        db2 = await Database(path).connect()
        assert len(await db2.orders()) == 1
        ts = utcnow()
        await db2.add_equity(ts, 1.0, 1.0, account="a")
        await db2.add_equity(ts, 2.0, 2.0, account="b")
        assert len(await db2.equity_curve(account=None)) == 3
        assert await db2.trading_accounts() == ["a", "b", "bot"]
        await db2.close()
    asyncio.run(go())


# ----------------------------------------------------------------------------- paper broker
def test_accounts_are_isolated_and_replayed(tmp_path):
    async def go():
        db = await Database(tmp_path / "a.sqlite").connect()
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        assert pb.account_names()[:3] == ["bot", "jeffrey", "donald"]
        rows = await pb.accounts()
        assert {r["account"] for r in rows} == {"bot", "jeffrey", "donald"}
        assert all(r["equity"] == 100_000 and r["cash"] == 100_000 and r["positions_count"] == 0 and r["day_pnl"] == 0
                   for r in rows)
        await pb.mark("USO", 75.0)
        j = await pb.submit(mk("jeffrey", qty=100))
        assert j.status == "filled" and j.account == "jeffrey" and j.broker == "paper"
        d = await pb.submit(mk("donald", qty=200))
        assert d.status == "filled" and d.account == "donald"
        # the founders' desks obey the founders' rules too: no shorts (R2), no futures (R1)
        with pytest.raises(OrderRejected):
            await pb.submit(mk("donald", side="sell", qty=500))
        with pytest.raises(OrderRejected):
            await pb.submit(mk("jeffrey", symbol="CL=F", qty=1))
        # the bot's book is untouched
        assert await pb.positions("bot") == [] and await pb.positions() == [] and await pb.cash("bot") == 100_000
        assert (await pb.positions("jeffrey"))[0].qty == 100 and (await pb.positions("donald"))[0].qty == 200
        assert await pb.exposure("USO", "jeffrey") == 100 and await pb.exposure("USO") == 0
        await pb.mark("USO", 76.0)
        assert await pb.equity("jeffrey") == pytest.approx(100_000 + (76 - 75.01) * 100)
        assert await pb.equity("donald") == pytest.approx(100_000 + (76 - 75.01) * 200)
        assert await pb.cash("donald") == pytest.approx(100_000 - 200 * 75.01)        # cash account (R1)
        assert await pb.equity("bot") == 100_000
        # persisted per account
        assert len(await db.fills(account="jeffrey")) == 1 and len(await db.fills(account="donald")) == 1
        assert await db.fills() == [] and await db.orders() == []
        assert (await db.orders(account="donald"))[0].account == "donald"
        jc = await db.equity_curve(account="jeffrey")
        assert jc and all(r["account"] == "jeffrey" for r in jc)
        # unknown account opens on first use at starting cash
        await pb.submit(mk("ben", "USO", qty=10))
        assert "ben" in pb.account_names() and (await pb.positions("ben"))[0].qty == 10
        by = {r["account"]: r for r in await pb.accounts()}
        assert by["jeffrey"]["positions_count"] == 1 and by["bot"]["positions_count"] == 0
        assert by["jeffrey"]["day_pnl"] == pytest.approx(by["jeffrey"]["equity"] - 100_000)
        pf = await pb.portfolio("donald")
        assert pf.account == "donald" and pf.broker == "paper" and pf.positions[0].qty == 200
        # restart: every book is replayed from the database
        pb2 = PaperBroker(db, 100_000)
        await pb2.connect()
        await pb2.mark("USO", 76.0)
        for a in ("bot", "jeffrey", "donald", "ben"):
            assert await pb2.cash(a) == pytest.approx(await pb.cash(a)), a
            assert [(p.symbol, p.qty) for p in await pb2.positions(a)] == [(p.symbol, p.qty) for p in await pb.positions(a)]
        # resetting one account leaves the others alone
        await db.clear_trading("jeffrey")
        await pb2.reset("jeffrey")
        assert await pb2.cash("jeffrey") == 100_000 and await pb2.positions("jeffrey") == []
        assert (await pb2.positions("donald"))[0].qty == 200 and await db.fills(account="donald")
        await db.close()
    asyncio.run(go())


@pytest.fixture
def ready_briefing(monkeypatch):
    """R5 stub: the bot's pre-trade briefing reports ready (the real checks live in test_rules.py)."""
    async def _ready(db, symbol):
        return {"ready": True, "blockers": [], "sources": {}, "simulated": True, "summary": "test", "symbol": symbol}
    monkeypatch.setattr(bot_mod, "build_briefing", _ready)


def test_bot_trades_bot_account_only(tmp_path, ready_briefing):
    async def go():
        db = await Database(tmp_path / "b.sqlite").connect()
        await db.add_prices([PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="test")])
        s = Settings(path=tmp_path / "c.yaml")
        s.data["app"]["data_dir"] = str(tmp_path / "d")
        s.data["trading"].update({"broker": "paper", "starting_cash": 100_000.0, "max_notional_pct": 0.75,
                                  "live_enabled": False, "live_ack": ""})
        tb = bot_mod.TradingBot(db, s)
        await tb.start()
        assert tb.broker.account_names()[:3] == ["bot", "jeffrey", "donald"]        # from trading.paper_accounts
        o = await tb.submit(Order(id="", ts=utcnow(), symbol="USO", side="buy", qty=1, account="jeffrey"))
        assert o.account == "bot" and o.status == "filled"                             # the bot path is the bot's book
        assert (await tb.portfolio()).account == "bot"
        assert await db.orders(account="jeffrey") == [] and len(await db.orders()) == 1
        await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=-1.0, direction="long", strength=1.0))
        assert all(x.account == "bot" for x in await db.orders(account=None))
        # a founder's paper trades survive a bot reset
        await tb.broker.submit(mk("jeffrey", qty=1))
        await tb.reset_paper()
        assert await db.orders() == [] and await db.equity_curve() == []
        assert len(await db.orders(account="jeffrey")) == 1 and (await tb.broker.positions("jeffrey"))[0].qty == 1
        await tb.stop()
        await db.close()
    asyncio.run(go())


# ----------------------------------------------------------------------------- API
@pytest.fixture(scope="module", autouse=True)
def placeholder_index():
    created = False
    if not WEB_INDEX.exists():
        WEB_INDEX.parent.mkdir(parents=True, exist_ok=True)
        WEB_INDEX.write_text("<!doctype html><!-- tw-test-placeholder --><title>TankerWatch</title>")
        created = True
    yield
    if created and WEB_INDEX.exists() and "tw-test-placeholder" in WEB_INDEX.read_text():
        WEB_INDEX.unlink()


@pytest.fixture(scope="module")
def client():
    """App on a fresh database with ``trading.broker`` set to a LIVE broker (Alpaca, no keys, never connected)."""
    import tankerwatch.db as dbmod
    settings.data.setdefault("app", {})["no_scheduler"] = "1"
    settings.data["app"]["data_dir"] = str(_TMP / "data-live")
    settings.data["data_mode"] = "simulation"
    saved = dict(settings.data["trading"])
    settings.data["trading"].update({"broker": "alpaca", "live_enabled": False, "live_ack": "",
                                     "starting_cash": 100_000.0})
    dbmod._db = None
    bot_mod._bot = None
    app = api_mod.create_app()
    with TestClient(app) as c:
        yield c
    settings.data["trading"] = saved
    dbmod._db = None
    bot_mod._bot = None


def test_dashboard_orders_are_paper_only_even_with_live_broker(client, monkeypatch):
    assert settings.get("trading.broker") == "alpaca"
    db = client.app.state.db
    client.portal.call(db.add_prices, [PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="test")])
    # futures are refused for every account before anything else (R1)
    r = client.post("/api/trading/order", json={"symbol": "CL=F", "side": "buy", "qty": 1, "origin": "dashboard"})
    assert r.status_code == 422 and r.json()["detail"] == "futures are not tradable (R1: never borrow)"
    # R5 binds the dashboard too (finding 5): no briefing, no trade, whatever the account
    r = client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 1, "origin": "dashboard"})
    assert r.status_code == 422 and r.json()["detail"].startswith("briefing not ready (R5): "), r.text
    async def _ready(db_, symbol):
        return {"ready": True, "blockers": [], "sources": {}, "simulated": True, "summary": "test", "symbol": symbol}
    monkeypatch.setattr(bot_mod, "build_briefing", _ready)
    r = client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 1, "origin": "dashboard"})
    assert r.status_code == 200, r.text
    o = r.json()
    # with a live venue configured, a dashboard order for 'bot' lands in its paper shadow book, never beside
    # the live bot's own rows
    assert o["broker"] == "paper" and o["status"] == "filled" and o["account"] == "bot-paper" and o["paper_only"] is True
    assert client.get("/api/trading/orders?account=bot").json() == []
    assert [x["account"] for x in client.get("/api/trading/orders?account=bot-paper").json()] == ["bot-paper"]
    # a founder's account is paper even without an origin; a short sale is refused (R2) and a buy fills
    r = client.post("/api/trading/order", json={"symbol": "USO", "side": "sell", "qty": 2, "account": "jeffrey"})
    assert r.status_code == 422 and "R2" in r.text
    r = client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 2, "account": "jeffrey"})
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["broker"] == "paper" and o["account"] == "jeffrey" and o["status"] == "filled"
    # naming a live broker in the body is refused
    for body in ({"origin": "dashboard", "broker": "alpaca"}, {"broker": "ibkr"}, {"account": "donald", "broker": "alpaca"}):
        r = client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 1, **body})
        assert r.status_code == 422, body
    assert client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 1, "account": "no spaces!"}).status_code == 422
    # 'paper' may be named explicitly (the Paper Desk card does)
    r = client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 1, "account": "donald", "broker": "paper"})
    assert r.status_code == 200 and r.json()["broker"] == "paper" and r.json()["account"] == "donald"
    # per-account reads
    assert [x["account"] for x in client.get("/api/trading/orders?account=jeffrey").json()] == ["jeffrey"]
    assert len(client.get("/api/trading/fills?account=donald").json()) == 1
    assert client.get("/api/trading/fills?account=nobody").json() == []
    eq = client.get("/api/trading/equity?account=jeffrey").json()
    assert eq and all(row["account"] == "jeffrey" for row in eq)
    pf = client.get("/api/trading/portfolio?account=jeffrey").json()
    assert pf["account"] == "jeffrey" and pf["broker"] == "paper" and pf["positions"][0]["qty"] == 2
    assert pf["cash"] == pytest.approx(100_000 - 2 * 75.01)
    # the live venue never saw any of it
    bot = client.app.state.scheduler.bot
    assert bot.broker.name == "alpaca" and not bot.broker._connected


def test_accounts_listing(client):
    r = client.get("/api/trading/accounts")
    assert r.status_code == 200, r.text
    rows = {x["account"]: x for x in r.json()}
    assert {"bot", "jeffrey", "donald"} <= set(rows)
    for x in rows.values():
        assert {"account", "equity", "cash", "day_pnl", "positions_count", "replay_id"} <= set(x)
        assert x["replay_id"] is None                                     # no replay: the practice books
    # trading.broker is alpaca here: the standalone paper book's 'bot' row is a shadow, not the live bot
    assert rows["bot"]["is_bot"] is False and rows["bot"]["paper_shadow"] is True and "alpaca" in rows["bot"]["note"]
    assert "bot_running" not in rows["bot"] and rows["bot"]["positions_count"] == 0
    assert rows["jeffrey"]["is_bot"] is False and "paper_shadow" not in rows["jeffrey"]
    assert rows["bot-paper"]["is_bot"] is False and rows["bot-paper"]["positions_count"] == 1
    assert rows["jeffrey"]["positions_count"] == 1 and rows["donald"]["positions_count"] == 1
    assert rows["jeffrey"]["cash"] == pytest.approx(100_000 - 2 * 75.01)
    assert rows["donald"]["cash"] == pytest.approx(100_000 - 75.01)
    assert all({"gross_exposure", "gross_pct", "over_cap"} <= set(x) for x in rows.values())
    assert rows["jeffrey"]["day_pnl"] == pytest.approx(rows["jeffrey"]["equity"] - 100_000)


def test_named_account_portfolio_reports_its_worst_drop(tmp_path):
    """Donald's rehearsal finding 3: portfolio_for never set max_drawdown, so named accounts always showed 0.0."""
    import asyncio
    from datetime import datetime, timedelta, timezone
    from tankerwatch.db import Database
    from tankerwatch.trading import paper as paper_mod

    async def go():
        db = await Database(tmp_path / "dd.sqlite").connect()
        try:
            t0 = datetime(2026, 11, 13, 23, 59, 59, tzinfo=timezone.utc)
            for i, eq in enumerate([100_000.0, 101_000.0, 99_556.0, 100_722.7]):
                await db.add_equity(t0 + timedelta(days=i), eq, eq, account="donald")
            dd = await paper_mod.max_drawdown_for(db, "donald", None, 100_722.7)
            pf = await paper_mod.portfolio_for(db, "donald", None)
            return dd, pf.max_drawdown
        finally:
            await db.close()
    dd, pf_dd = asyncio.run(go())
    assert dd == round((101_000.0 - 99_556.0) / 101_000.0, 4) == 0.0143
    assert pf_dd == dd
