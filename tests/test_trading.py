"""Tests for tankerwatch.trading: paper fills & P&L, risk limits, bot loop, live lock, proxies."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

# Pin the config/data paths before tankerwatch.config builds its singleton: whichever test module is imported
# first decides where a config PUT lands, and it must never be the project's config.yaml.
_TMP = Path(tempfile.mkdtemp(prefix="tw-trading-"))
os.environ.setdefault("TW_APP__DATA_DIR", str(_TMP / "data"))
os.environ.setdefault("TW_CONFIG", str(_TMP / "config.yaml"))

import httpx  # noqa: E402
import pytest  # noqa: E402

from tankerwatch.bus import bus  # noqa: E402
from tankerwatch.config import Settings  # noqa: E402
from tankerwatch.db import Database  # noqa: E402
from tankerwatch.models import Order, Portfolio, PricePoint, Signal, utcnow  # noqa: E402
from tankerwatch.trading import bot as bot_mod  # noqa: E402
from tankerwatch.trading.alpaca import PAPER_URL, AlpacaBroker  # noqa: E402
from tankerwatch.trading.broker import (CONTRACT_MULTIPLIER, ETF_PROXY, PROXY_OF, TICK_SIZE, Broker,  # noqa: E402
                                        BrokerUnavailable, NotInstalled, OrderRejected, commission_for, is_future,
                                        new_order_id, notional, price_symbol)
from tankerwatch.trading.ibkr import IBKRBroker  # noqa: E402
from tankerwatch.trading.paper import PaperBroker  # noqa: E402
from tankerwatch.trading.risk import RiskManager  # noqa: E402


# ----------------------------------------------------------------------------- fixtures
@pytest.fixture
def settings(tmp_path):
    s = Settings(path=tmp_path / "config.yaml")
    s.data["app"]["data_dir"] = str(tmp_path / "data")
    s.data["trading"].update({"broker": "paper", "instrument": "CL=F", "starting_cash": 100_000.0,
                              "max_notional_pct": 0.25, "daily_loss_limit_pct": 0.02, "max_drawdown_pct": 0.10,
                              "live_enabled": False, "live_ack": ""})
    s.data["keys"]["alpaca_key"] = ""
    s.data["keys"]["alpaca_secret"] = ""
    return s


@pytest.fixture
async def db(tmp_path):
    d = await Database(tmp_path / "test.sqlite").connect()
    yield d
    await d.close()


@pytest.fixture
def run():
    def _run(coro):
        return asyncio.get_event_loop().run_until_complete(coro)
    return _run


def mk_order(symbol="CL=F", side="buy", qty=1, type_="market", limit=None, broker="paper") -> Order:
    return Order(id=new_order_id(), ts=utcnow(), symbol=symbol, side=side, qty=qty, type=type_,
                 limit_price=limit, broker=broker)


async def new_db(tmp_path, name="t.sqlite") -> Database:
    return await Database(tmp_path / name).connect()


# ----------------------------------------------------------------------------- broker.py
def test_constants_and_helpers():
    assert CONTRACT_MULTIPLIER == {"CL=F": 1000, "BZ=F": 1000, "MCL=F": 100, "USO": 1, "BNO": 1}
    assert TICK_SIZE == {"CL=F": 0.01, "BZ=F": 0.01, "MCL=F": 0.01, "USO": 0.01, "BNO": 0.01}
    assert is_future("MCL=F") and notional("MCL=F", 1, 70.0) == 7_000 and price_symbol("MCL=F") == "CL=F"
    assert price_symbol("CL=F") == "CL=F" and PROXY_OF == {"USO": "CL=F", "BNO": "BZ=F"} and ETF_PROXY["MCL=F"] == "USO"
    assert commission_for("CL=F", 2) == 5.0
    assert commission_for("USO", 500) == 0.0
    assert notional("CL=F", 2, 70.0) == 140_000
    a, b = new_order_id(), new_order_id()
    assert a != b and a.startswith("tw-")
    assert isinstance(PaperBroker, type) and issubclass(PaperBroker, object)


# ----------------------------------------------------------------------------- paper.py
def test_paper_micro_crude_priced_off_cl(tmp_path):
    """MCL=F (Paper Desk instrument list) has no price feed of its own: a CL=F mark prices it, a resting
    MCL=F market order fills on the next CL=F tick and is valued at 100 bbl/contract."""
    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        o = await pb.submit(mk_order(symbol="MCL=F", qty=3))
        assert o.status == "submitted" and pb.marks.get("MCL=F") is None     # nothing priced yet: rests
        await pb.mark("CL=F", 70.00)
        assert pb.marks["MCL=F"] == 70.00 and pb.marks["CL=F"] == 70.00
        assert (await db.orders())[0].status == "filled"
        await pb.mark("CL=F", 71.00)
        pos = await pb.positions()
        assert len(pos) == 1 and pos[0].symbol == "MCL=F" and pos[0].qty == 3 and pos[0].avg_price == 70.01
        assert pos[0].unrealized_pnl == pytest.approx((71.00 - 70.01) * 3 * 100)
        assert pb.commissions_paid == pytest.approx(3 * 0.85)
        await db.close()
    asyncio.run(go())


def test_paper_long_two_cl_pnl(tmp_path):
    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        await pb.mark("CL=F", 70.00)
        # Limit at the mark fills exactly at 70.00 (no slippage on resting limit orders).
        o = await pb.submit(mk_order(qty=2, type_="limit", limit=70.00))
        assert o.status == "filled"
        await pb.mark("CL=F", 71.00)
        pos = await pb.positions()
        assert len(pos) == 1 and pos[0].qty == 2 and pos[0].avg_price == 70.0
        assert pos[0].unrealized_pnl == pytest.approx(2000.0)          # (71-70) * 2 * 1000
        assert pb.commissions_paid == pytest.approx(5.0)               # 2 contracts * $2.50
        assert await pb.cash() == pytest.approx(100_000 - 5.0)
        assert await pb.equity() == pytest.approx(100_000 + 2000 - 5.0)
        # Persisted
        assert len(await db.fills()) == 1
        orders = await db.orders()
        assert orders[0].status == "filled" and orders[0].broker == "paper"
        curve = await db.equity_curve()
        assert curve and curve[-1]["equity"] == pytest.approx(99_995.0)   # snapshot taken at fill time (mark 70)
        await pb.mark("CL=F", 71.50)                                        # throttled: no new row within 1 min
        assert len(await db.equity_curve()) == len(curve)
        await pb.record_equity(force=True)
        assert (await db.equity_curve())[-1]["equity"] == pytest.approx(100_000 + 3000 - 5.0)
        await db.close()
    asyncio.run(go())


def test_paper_market_slippage_and_realized(tmp_path):
    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        await pb.mark("CL=F", 70.00)
        buy = await pb.submit(mk_order(qty=1))
        fills = await db.fills()
        assert buy.status == "filled" and fills[-1].price == pytest.approx(70.01)   # +1 tick against buyer
        sell = await pb.submit(mk_order(side="sell", qty=1))
        fills = await db.fills()
        assert sell.status == "filled" and fills[-1].price == pytest.approx(69.99)  # -1 tick against seller
        assert await pb.positions() == []
        assert pb.realized_pnl == pytest.approx(-20.0)                 # (69.99-70.01)*1000
        assert await pb.cash() == pytest.approx(100_000 - 20.0 - 5.0)
        # ETFs: no commission, multiplier 1
        await pb.mark("USO", 75.00)
        await pb.submit(mk_order(symbol="USO", qty=100))
        assert pb.commissions_paid == pytest.approx(5.0)
        await pb.mark("USO", 76.00)
        uso = [p for p in await pb.positions() if p.symbol == "USO"][0]
        assert uso.unrealized_pnl == pytest.approx((76.0 - 75.01) * 100)
        await db.close()
    asyncio.run(go())


def test_paper_reversal_and_limit_resting(tmp_path):
    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        await pb.mark("BZ=F", 75.00)
        await pb.submit(mk_order("BZ=F", "buy", 2))                   # long 2 @ 75.01
        await pb.mark("BZ=F", 76.00)
        await pb.submit(mk_order("BZ=F", "sell", 5))                  # close 2, open short 3 @ 75.99
        pos = (await pb.positions())[0]
        assert pos.qty == -3 and pos.avg_price == pytest.approx(75.99)
        assert pb.realized_pnl == pytest.approx((75.99 - 75.01) * 2 * 1000)
        # Resting limit: buy 1 @ 74 waits until the mark crosses.
        lim = await pb.submit(mk_order("BZ=F", "buy", 1, "limit", 74.0))
        assert lim.status == "submitted" and len(pb.pending_orders) == 1
        await pb.mark("BZ=F", 74.5)
        assert len(pb.pending_orders) == 1
        await pb.mark("BZ=F", 73.9)
        assert lim.status == "filled" and not pb.pending_orders
        assert (await pb.positions())[0].qty == -2
        # Cancel a resting order
        lim2 = await pb.submit(mk_order("BZ=F", "sell", 1, "limit", 99.0))
        await pb.cancel(lim2.id)
        assert lim2.status == "cancelled" and not pb.pending_orders
        # Market order with no mark yet rests, then fills on first mark
        mo = await pb.submit(mk_order("USO", "buy", 10))
        assert mo.status == "submitted"
        await pb.mark("USO", 70.0)
        assert mo.status == "filled"
        with pytest.raises(OrderRejected):
            await pb.submit(mk_order("USO", "buy", 0))
        await db.close()
    asyncio.run(go())


def test_paper_replay_from_db(tmp_path):
    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        await pb.mark("CL=F", 70.0)
        await pb.submit(mk_order(qty=2))
        await pb.submit(mk_order(side="sell", qty=1))
        resting = await pb.submit(mk_order("CL=F", "buy", 1, "limit", 60.0))
        cash_before, pos_before = await pb.cash(), await pb.positions()
        # "Restart": new broker instance on the same database
        pb2 = PaperBroker(db, 100_000)
        await pb2.connect()
        assert await pb2.cash() == pytest.approx(cash_before)
        pos2 = await pb2.positions()
        assert pos2[0].qty == pos_before[0].qty == 1
        assert pos2[0].avg_price == pytest.approx(pos_before[0].avg_price)
        assert [o.id for o in pb2.pending_orders] == [resting.id]
        await db.close()
    asyncio.run(go())


# ----------------------------------------------------------------------------- risk.py
def _portfolio(equity, positions=(), broker="paper", ts=None) -> Portfolio:
    return Portfolio(ts=ts or utcnow(), cash=equity, equity=equity, positions=list(positions), broker=broker)


def test_risk_notional_cap(settings):
    rm = RiskManager(settings)
    # 25% of 100k = 25k; one CL contract at 70 = 70k notional -> too big
    ok, reason = rm.check(mk_order(qty=1), _portfolio(100_000), 70.0)
    assert not ok and "notional cap" in reason
    # USO: 300 shares * 75 = 22.5k fits; 400 shares = 30k does not
    assert rm.check(mk_order("USO", qty=300), _portfolio(100_000), 75.0)[0]
    assert not rm.check(mk_order("USO", qty=400), _portfolio(100_000), 75.0)[0]
    # With 1M equity cap is 250k -> 3 CL contracts fit, 4 do not
    assert rm.check(mk_order(qty=3), _portfolio(1_000_000), 70.0)[0]
    assert not rm.check(mk_order(qty=4), _portfolio(1_000_000), 70.0)[0]
    # Reducing an oversized position is always allowed (fresh manager: the 1M->100k swing above would halt)
    from tankerwatch.models import TradingPosition
    rm = RiskManager(settings)
    big = [TradingPosition(symbol="CL=F", qty=5, avg_price=70, market_price=70)]
    ok, reason = rm.check(mk_order(side="sell", qty=2), _portfolio(100_000, big), 70.0)
    assert ok and "reducing" in reason


def test_risk_size_for(settings):
    rm = RiskManager(settings)
    assert rm.size_for(1.0, 1_000_000, 70.0, "CL=F") == 3          # 250k / 70k
    assert rm.size_for(0.5, 1_000_000, 70.0, "CL=F") == 1          # 125k / 70k
    assert rm.size_for(2.5, 1_000_000, 70.0, "CL=F") == 3          # |value| clamped to 1
    assert rm.size_for(1.0, 100_000, 70.0, "CL=F") == 0            # contract too big for 25% cap
    assert rm.size_for(1.0, 100_000, 75.0, "USO") == 333
    assert rm.size_for(1.0, 100_000, 0.0, "USO") == 0


def test_risk_drawdown_kill_switch_and_reset(settings):
    rm = RiskManager(settings)
    t0 = datetime(2026, 1, 5, 12, tzinfo=timezone.utc)
    rm.observe(100_000, t0)
    rm.observe(95_000, t0 + timedelta(minutes=1))
    assert not rm.halted and rm.drawdown() == pytest.approx(0.05)
    rm.observe(89_000, t0 + timedelta(minutes=2))
    assert rm.halted and "kill switch" in rm.halt_reason
    ok, reason = rm.check(mk_order("USO", qty=1), _portfolio(89_000, ts=t0 + timedelta(minutes=3)), 75.0)
    assert not ok and "halted" in reason
    # Even reducing orders are refused while halted
    from tankerwatch.models import TradingPosition
    pos = [TradingPosition(symbol="USO", qty=10, avg_price=75, market_price=75)]
    assert not rm.check(mk_order("USO", "sell", 5), _portfolio(89_000, pos, ts=t0 + timedelta(minutes=3)), 75.0)[0]
    rm.reset(89_000)
    assert not rm.halted and rm.peak_equity == 89_000
    assert rm.check(mk_order("USO", qty=1), _portfolio(89_000, ts=t0 + timedelta(minutes=4)), 75.0)[0]
    # round-trip state
    rm2 = RiskManager(settings)
    rm2.load_state(json.loads(json.dumps(rm.state())))
    assert rm2.peak_equity == 89_000 and rm2.day == t0.date()


def test_risk_daily_loss_limit(settings):
    rm = RiskManager(settings)
    t0 = datetime(2026, 1, 5, 9, tzinfo=timezone.utc)
    rm.observe(100_000, t0)
    port = _portfolio(97_900, ts=t0 + timedelta(hours=1))             # -2.1% on the day
    ok, reason = rm.check(mk_order("USO", qty=1), port, 75.0)
    assert not ok and "daily loss" in reason
    # Next UTC day the baseline rolls and trading resumes
    port2 = _portfolio(97_900, ts=t0 + timedelta(days=1))
    assert rm.check(mk_order("USO", qty=1), port2, 75.0)[0]
    assert rm.start_of_day_equity == 97_900


def test_live_lock_refuses_non_paper_without_ack(settings):
    rm = RiskManager(settings)
    ok, reason = rm.check(mk_order("USO", qty=1, broker="alpaca"), _portfolio(100_000, broker="alpaca"), 75.0)
    assert not ok and "live-trading lock" in reason
    settings.data["trading"]["live_enabled"] = True
    assert not rm.check(mk_order("USO", qty=1, broker="alpaca"), _portfolio(100_000, broker="alpaca"), 75.0)[0]
    settings.data["trading"]["live_ack"] = "I UNDERSTAND"
    assert rm.check(mk_order("USO", qty=1, broker="alpaca"), _portfolio(100_000, broker="alpaca"), 75.0)[0]


# ----------------------------------------------------------------------------- bot.py
def test_bot_reacts_to_signal(tmp_path, settings):
    settings.data["trading"]["starting_cash"] = 1_000_000.0

    async def go():
        db = await new_db(tmp_path)
        await db.add_prices([PricePoint(symbol="CL=F", ts=utcnow(), close=70.0, source="test")])
        logs: list[dict] = []
        unsub = bus.subscribe("log", lambda t, d: logs.append(d))
        try:
            tb = bot_mod.TradingBot(db, settings)
            assert isinstance(tb.broker, Broker) and tb.broker.name == "paper"
            await tb.start()
            assert tb.running and not tb.halted
            sig = Signal(ts=utcnow(), name="supply_on_water", value=-1.4, zscore=-1.4, direction="long",
                         strength=1.0, explanation="laden tonnage falling")
            await bus.publish("signal", sig)
            orders = await db.orders()
            assert len(orders) == 1
            o = orders[0]
            assert (o.symbol, o.side, o.qty, o.status, o.broker) == ("CL=F", "buy", 3.0, "filled", "paper")
            port = await tb.portfolio()
            assert port.positions[0].qty == 3 and port.bot_running and port.broker == "paper"
            # Price moves: bot marks the broker, P&L shows up
            await bus.publish("price", PricePoint(symbol="CL=F", ts=utcnow(), close=71.0, source="test"))
            port = await tb.portfolio()
            assert port.positions[0].unrealized_pnl == pytest.approx((71.0 - 70.01) * 3 * 1000)
            # Flip short at half strength -> target -1: a reversal is two legs, flatten (sell 3) then open (sell 1),
            # so an increase-only limit can never block the exit.
            await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=0.7, direction="short", strength=0.5))
            recent = (await db.orders())[:2]
            assert [(o.side, o.qty) for o in recent] == [("sell", 1.0), ("sell", 3.0)]
            assert "open" in recent[0].note and "flatten" in recent[1].note
            assert (await tb.portfolio()).positions[0].qty == -1
            # Flat -> buy 1 -> no positions
            await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=0.0, direction="flat", strength=0.0))
            assert (await tb.portfolio()).positions == []
            # Same target again -> no new order
            n = len(await db.orders())
            await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=0.0, direction="flat", strength=0.0))
            assert len(await db.orders()) == n
            assert any(e["source"] == "bot" and "target" in e["text"] for e in logs)
            assert all({"ts", "level", "source", "text"} <= set(e) for e in logs)
            await tb.stop()
            assert not tb.running
            # Signals are ignored while stopped
            await bus.publish("signal", sig)
            assert len(await db.orders()) == n
        finally:
            unsub()
            await db.close()
    asyncio.run(go())


def test_bot_manual_submit_risk_checked_and_reset_paper(tmp_path, settings):
    async def go():
        db = await new_db(tmp_path)
        await db.add_prices([PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="test"),
                             PricePoint(symbol="CL=F", ts=utcnow(), close=70.0, source="test")])
        tb = bot_mod.TradingBot(db, settings)
        await tb.start()
        o = await tb.submit(Order(id="", ts=utcnow(), symbol="USO", side="buy", qty=100))
        assert o.status == "filled" and o.broker == "paper"
        with pytest.raises(OrderRejected):
            await tb.submit(Order(id="", ts=utcnow(), symbol="CL=F", side="buy", qty=1))   # notional cap
        rejected = [x for x in await db.orders() if x.status == "rejected"]
        assert rejected and "notional cap" in rejected[0].note
        assert len(await db.fills()) == 1
        await tb.reset_paper()
        assert await db.orders() == [] and await db.fills() == [] and await db.equity_curve() == []
        port = await tb.portfolio()
        assert port.positions == [] and port.cash == pytest.approx(100_000) and tb.running
        await tb.stop()
        await db.close()
    asyncio.run(go())


def test_bot_kill_switch_halts(tmp_path, settings):
    settings.data["trading"]["starting_cash"] = 1_000_000.0

    async def go():
        db = await new_db(tmp_path)
        tb = bot_mod.TradingBot(db, settings)
        await tb.start()
        await tb.on_price("price", PricePoint(symbol="CL=F", ts=utcnow(), close=70.0, source="test"))
        await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=1, direction="long", strength=1.0))
        assert (await tb.portfolio()).positions[0].qty == 3
        # Crash: 3 contracts * 1000 * (70 -> 30) = -120k = -12% -> kill switch
        await tb.on_price("price", PricePoint(symbol="CL=F", ts=utcnow(), close=30.0, source="test"))
        assert tb.halted and "kill switch" in tb.halt_reason
        port = await tb.portfolio()
        assert port.halted and port.max_drawdown > 0.10
        n = len(await db.orders())
        await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=-1, direction="short", strength=1.0))
        assert len(await db.orders()) == n                               # ignored while halted
        assert json.loads(await db.get_kv(bot_mod.RISK_STATE_KEY))["halted"] is True
        await tb.reset()
        assert not tb.halted
        await tb.stop()
        await db.close()
    asyncio.run(go())


def test_bot_alpaca_without_keys_is_graceful_and_locked(tmp_path, settings):
    settings.data["trading"]["broker"] = "alpaca"

    async def go():
        db = await new_db(tmp_path)
        tb = bot_mod.TradingBot(db, settings)
        assert tb.broker.name == "alpaca"
        await tb.start()
        assert not tb.running                                           # missing keys -> not started
        port = await tb.portfolio()
        assert port.broker == "alpaca" and port.positions == []
        with pytest.raises(BrokerUnavailable):
            await tb.submit(Order(id="", ts=utcnow(), symbol="CL=F", side="buy", qty=1))
        # Even with keys, the risk gate refuses alpaca orders without the typed acknowledgement
        settings.data["keys"]["alpaca_key"] = "k"
        settings.data["keys"]["alpaca_secret"] = "s"
        ok, reason = tb.risk.check(Order(id="x", ts=utcnow(), symbol="CL=F", side="buy", qty=1, broker="alpaca"),
                                   _portfolio(1_000_000, broker="alpaca"), 70.0)
        assert not ok and "live-trading lock" in reason
        await db.close()
    asyncio.run(go())


def test_get_bot_singleton(tmp_path):
    async def go():
        db = await new_db(tmp_path)
        a = bot_mod.get_bot(db)
        assert bot_mod.get_bot(db) is a
        await db.close()
    asyncio.run(go())


# ----------------------------------------------------------------------------- alpaca.py
def test_alpaca_proxy_mapping_with_mock_transport(tmp_path, settings):
    settings.data["keys"]["alpaca_key"] = "KEY"
    settings.data["keys"]["alpaca_secret"] = "SECRET"
    seen: list[tuple[str, str, dict | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        seen.append((request.method, request.url.path, body))
        assert request.headers["APCA-API-KEY-ID"] == "KEY" and request.headers["APCA-API-SECRET-KEY"] == "SECRET"
        if request.url.path == "/v2/account":
            return httpx.Response(200, json={"account_number": "PA123", "status": "ACTIVE", "cash": "50000", "equity": "52000"})
        if request.url.path == "/v2/positions":
            return httpx.Response(200, json=[{"symbol": "USO", "qty": "1867", "side": "long", "avg_entry_price": "75",
                                             "current_price": "76", "unrealized_pl": "1867"}])
        if request.url.path == "/v2/orders" and request.method == "POST":
            return httpx.Response(200, json={"id": "srv-1", "status": "accepted", **body})
        return httpx.Response(404, json={"message": "nope"})

    async def go():
        db = await new_db(tmp_path)
        ab = AlpacaBroker(db, settings)
        assert ab.base_url == PAPER_URL and not ab.is_live()
        ab._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url=PAPER_URL, headers=ab._headers())
        await ab.connect()
        assert "paper account PA123" in ab.detail
        await ab.mark("CL=F", 70.0)
        await ab.mark("USO", 75.0)
        o = await ab.submit(mk_order("CL=F", "buy", 2, broker="alpaca"))
        post = [s for s in seen if s[0] == "POST"][0][2]
        assert post["symbol"] == "USO" and post["qty"] == "1867"          # round(2*70*1000/75)
        assert post["side"] == "buy" and post["type"] == "market" and post["client_order_id"] == o.id
        assert o.status == "submitted" and o.broker == "alpaca" and "USO" in o.note
        assert (await db.orders())[0].id == o.id
        assert await ab.cash() == 50_000 and await ab.equity() == 52_000
        pos = await ab.positions()
        assert pos[0].symbol == "USO" and pos[0].qty == 1867
        assert await ab.exposure("CL=F") == pytest.approx(1867 * 75 / 70_000, rel=1e-3)
        await ab.close()
        await db.close()
    asyncio.run(go())


def test_alpaca_missing_keys_graceful(settings):
    async def go():
        ab = AlpacaBroker(None, settings)
        with pytest.raises(BrokerUnavailable):
            await ab.connect()
        ok, detail = await ab.test()
        assert not ok and "missing" in detail
        assert await ab.positions() == [] and await ab.cash() == 0.0
        with pytest.raises(BrokerUnavailable):
            await ab.submit(mk_order("CL=F", "buy", 1, broker="alpaca"))
    asyncio.run(go())


def test_alpaca_live_url_requires_double_lock(settings):
    settings.data["trading"]["alpaca_paper"] = False
    ab = AlpacaBroker(None, settings)
    assert ab.base_url == PAPER_URL                                    # not enabled -> still paper
    settings.data["trading"]["live_enabled"] = True
    assert ab.base_url == PAPER_URL                                    # no ack -> still paper
    settings.data["trading"]["live_ack"] = "I UNDERSTAND"
    assert ab.is_live() and ab.base_url == "https://api.alpaca.markets"


# ----------------------------------------------------------------------------- ibkr.py
def test_ibkr_front_month_and_not_installed(settings):
    today = datetime(2026, 3, 15, tzinfo=timezone.utc)
    details = [SimpleNamespace(contract=SimpleNamespace(lastTradeDateOrContractMonth=d))
               for d in ("20260317", "20260420", "20260520", "20260220")]
    front = IBKRBroker.pick_front_month(details, today)
    assert front.lastTradeDateOrContractMonth == "20260420"            # 0317 is within the 3-day roll window

    async def go():
        ib = IBKRBroker(None, settings)
        try:
            import ib_insync  # noqa: F401
            pytest.skip("ib_insync installed; connection test needs TWS")
        except ImportError:
            with pytest.raises(NotInstalled):
                await ib.connect()
        assert await ib.positions() == [] and await ib.cash() == 0.0
        # live port refused before any import is attempted
        settings.data["trading"]["ibkr"]["port"] = 7496
        with pytest.raises(BrokerUnavailable) as ei:
            await ib.connect()
        assert "LIVE port" in str(ei.value)
    asyncio.run(go())


# ----------------------------------------------------------------------------- named accounts (paper.py)
def test_paper_accounts_bookkeeping(tmp_path):
    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 50_000, accounts=["bot", "jeffrey"])
        await pb.connect()
        assert pb.account_names() == ["bot", "jeffrey"]
        await pb.mark("USO", 70.0)
        o = await pb.submit(mk_order("USO", "buy", 100))                  # default account: bot
        assert o.account == "bot"
        j = Order(id=new_order_id(), ts=utcnow(), symbol="USO", side="sell", qty=50, account="JEFFREY")
        assert (await pb.submit(j)).account == "jeffrey"                   # names are case-insensitive
        assert await pb.exposure("USO") == 100 and await pb.exposure("USO", "jeffrey") == -50
        assert pb.pending_orders == []
        fills = await db.fills(account=None)
        assert {f.account for f in fills} == {"bot", "jeffrey"}
        assert len(await db.fills()) == 1                                  # default read = bot only
        rows = {r["account"]: r for r in await pb.accounts()}
        assert rows["jeffrey"]["cash"] == 50_000 and rows["jeffrey"]["positions_count"] == 1
        await db.close()
    asyncio.run(go())
