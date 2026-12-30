"""Tests for tankerwatch.trading: paper fills & P&L (cash account), risk limits, bot loop, live lock, proxies.

The founders' rules (SPEC Addendum 3) are attacked one by one in ``tests/test_rules.py``; this file covers the
mechanics around them with the default instrument (USO, a cash oil fund).
"""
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
from tankerwatch.models import Fill, Order, Portfolio, PricePoint, Signal, TradingPosition, utcnow  # noqa: E402
from tankerwatch.trading import bot as bot_mod  # noqa: E402
from tankerwatch.trading.alpaca import PAPER_URL, AlpacaBroker  # noqa: E402
from tankerwatch.trading.broker import (CONTRACT_MULTIPLIER, ETF_PROXY, FUTURES_REJECT_MSG, PROXY_OF,  # noqa: E402
                                        TICK_SIZE, Broker, BrokerUnavailable, NotInstalled, OrderRejected,
                                        commission_for, is_future, is_tradable, new_order_id, notional, price_symbol)
from tankerwatch.trading.ibkr import IBKRBroker  # noqa: E402
from tankerwatch.trading.paper import PaperBroker  # noqa: E402
from tankerwatch.trading.risk import RiskManager  # noqa: E402


# ----------------------------------------------------------------------------- fixtures
@pytest.fixture
def settings(tmp_path):
    s = Settings(path=tmp_path / "config.yaml")
    s.data["app"]["data_dir"] = str(tmp_path / "data")
    s.data["trading"].update({"broker": "paper", "instrument": "USO", "starting_cash": 100_000.0,
                              "max_gross_pct": 1.0, "max_notional_pct": 1.0, "daily_loss_limit_pct": 0.02,
                              "max_drawdown_pct": 0.10, "live_enabled": False, "live_ack": ""})
    s.data["keys"]["alpaca_key"] = ""
    s.data["keys"]["alpaca_secret"] = ""
    return s


@pytest.fixture
def ready_briefing(monkeypatch):
    """R5 stub: the bot's pre-trade briefing reports ready (the real checks are attacked in test_rules.py)."""
    async def _ready(db, symbol):
        return {"ready": True, "blockers": [], "sources": {}, "simulated": True, "summary": "test briefing",
                "symbol": symbol, "implementation": "test"}
    monkeypatch.setattr(bot_mod, "build_briefing", _ready)
    return _ready


def mk_order(symbol="USO", side="buy", qty=1, type_="market", limit=None, broker="paper") -> Order:
    return Order(id=new_order_id(), ts=utcnow(), symbol=symbol, side=side, qty=qty, type=type_,
                 limit_price=limit, broker=broker)


async def new_db(tmp_path, name="t.sqlite") -> Database:
    return await Database(tmp_path / name).connect()


# ----------------------------------------------------------------------------- broker.py
def test_constants_and_helpers():
    assert CONTRACT_MULTIPLIER == {"CL=F": 1000, "BZ=F": 1000, "MCL=F": 100, "USO": 1, "BNO": 1}
    assert TICK_SIZE == {"CL=F": 0.01, "BZ=F": 0.01, "MCL=F": 0.01, "USO": 0.01, "BNO": 0.01}
    assert is_future("MCL=F") and is_future("ng=f") and notional("MCL=F", 1, 70.0) == 7_000 and price_symbol("MCL=F") == "CL=F"
    assert price_symbol("CL=F") == "CL=F" and PROXY_OF == {"USO": "CL=F", "BNO": "BZ=F"} and ETF_PROXY["MCL=F"] == "USO"
    assert is_tradable("USO") and is_tradable("bno") and not is_tradable("CL=F") and not is_tradable("XOM")
    assert not is_tradable("CL=F", ["CL=F", "USO"])            # futures can never be configured tradable
    assert commission_for("CL=F", 2) == 5.0
    assert commission_for("USO", 500) == 0.0
    assert notional("USO", 100, 75.0) == 7_500
    a, b = new_order_id(), new_order_id()
    assert a != b and a.startswith("tw-")
    assert isinstance(PaperBroker, type) and issubclass(PaperBroker, object)


# ----------------------------------------------------------------------------- paper.py
def test_paper_futures_are_priced_but_never_traded(tmp_path):
    """A CL=F mark still values legacy MCL=F rows (MARK_PROXY), but no account can trade a future (R1)."""
    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        await pb.mark("CL=F", 70.00)
        assert pb.marks["MCL=F"] == 70.00 and pb.marks["CL=F"] == 70.00
        for sym in ("CL=F", "BZ=F", "MCL=F"):
            with pytest.raises(OrderRejected) as ei:
                await pb.submit(mk_order(symbol=sym, qty=1))
            assert str(ei.value) == FUTURES_REJECT_MSG
        assert await db.orders() == [] and await pb.positions() == [] and await pb.cash() == 100_000
        await db.close()
    asyncio.run(go())


def test_paper_long_uso_pnl_cash_account(tmp_path):
    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        await pb.mark("USO", 75.00)
        # Limit at the mark fills exactly at 75.00 (no slippage on resting limit orders).
        o = await pb.submit(mk_order(qty=100, type_="limit", limit=75.00))
        assert o.status == "filled"
        assert await pb.cash() == pytest.approx(100_000 - 7_500)          # cash account: the buy spends cash
        await pb.mark("USO", 76.00)
        pos = await pb.positions()
        assert len(pos) == 1 and pos[0].qty == 100 and pos[0].avg_price == 75.0
        assert pos[0].unrealized_pnl == pytest.approx(100.0)
        assert pb.commissions_paid == 0.0                                 # ETFs are commission-free
        assert await pb.equity() == pytest.approx(100_000 + 100.0)
        assert await pb.gross_exposure() == pytest.approx(7_600.0)
        # Persisted
        assert len(await db.fills()) == 1
        orders = await db.orders()
        assert orders[0].status == "filled" and orders[0].broker == "paper"
        curve = await db.equity_curve()
        assert curve and curve[-1]["equity"] == pytest.approx(100_000.0)   # snapshot taken at fill time (mark 75)
        assert curve[-1]["cash"] == pytest.approx(92_500.0)
        await pb.mark("USO", 76.50)                                        # throttled: no new row within 1 min
        assert len(await db.equity_curve()) == len(curve)
        await pb.record_equity(force=True)
        assert (await db.equity_curve())[-1]["equity"] == pytest.approx(100_000 + 150.0)
        await db.close()
    asyncio.run(go())


def test_paper_market_slippage_and_realized(tmp_path):
    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        await pb.mark("USO", 75.00)
        buy = await pb.submit(mk_order(qty=100))
        fills = await db.fills()
        assert buy.status == "filled" and fills[-1].price == pytest.approx(75.01)   # +1 tick against buyer
        sell = await pb.submit(mk_order(side="sell", qty=100))
        fills = await db.fills()
        assert sell.status == "filled" and fills[-1].price == pytest.approx(74.99)  # -1 tick against seller
        assert await pb.positions() == []
        assert pb.realized_pnl == pytest.approx(-2.0)                  # (74.99-75.01)*100
        assert await pb.cash() == pytest.approx(100_000 - 2.0)
        await pb.mark("BNO", 31.00)
        await pb.submit(mk_order(symbol="BNO", qty=100))
        await pb.mark("BNO", 32.00)
        bno = [p for p in await pb.positions() if p.symbol == "BNO"][0]
        assert bno.unrealized_pnl == pytest.approx((32.0 - 31.01) * 100)
        await db.close()
    asyncio.run(go())


def test_paper_no_shorts_limits_rest_and_cancel(tmp_path):
    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        await pb.mark("BNO", 31.00)
        await pb.submit(mk_order("BNO", "buy", 200))                  # long 200 @ 31.01
        await pb.mark("BNO", 32.00)
        with pytest.raises(OrderRejected) as ei:
            await pb.submit(mk_order("BNO", "sell", 500))             # would go short 300
        assert "R2" in str(ei.value) and "200" in str(ei.value)
        assert (await pb.positions())[0].qty == 200
        # Resting limit: buy 100 @ 30 waits until the mark crosses.
        lim = await pb.submit(mk_order("BNO", "buy", 100, "limit", 30.0))
        assert lim.status == "submitted" and len(pb.pending_orders) == 1
        await pb.mark("BNO", 30.5)
        assert len(pb.pending_orders) == 1
        await pb.mark("BNO", 29.9)
        assert lim.status == "filled" and not pb.pending_orders
        assert (await pb.positions())[0].qty == 300
        # Cancel a resting order
        lim2 = await pb.submit(mk_order("BNO", "sell", 100, "limit", 99.0))
        await pb.cancel(lim2.id)
        assert lim2.status == "cancelled" and not pb.pending_orders
        # Market order with no mark yet is refused (the cash rule cannot be checked without a price)
        with pytest.raises(OrderRejected) as ei:
            await pb.submit(mk_order("USO", "buy", 10))
        assert "no price" in str(ei.value)
        with pytest.raises(OrderRejected):
            await pb.submit(mk_order("BNO", "buy", 0))
        await db.close()
    asyncio.run(go())


def test_paper_replay_from_db(tmp_path):
    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        await pb.mark("USO", 75.0)
        await pb.submit(mk_order(qty=200))
        await pb.submit(mk_order(side="sell", qty=100))
        resting = await pb.submit(mk_order("USO", "buy", 10, "limit", 60.0))
        cash_before, pos_before = await pb.cash(), await pb.positions()
        assert cash_before == pytest.approx(100_000 - 200 * 75.01 + 100 * 74.99)
        # "Restart": new broker instance on the same database
        pb2 = PaperBroker(db, 100_000)
        await pb2.connect()
        assert await pb2.cash() == pytest.approx(cash_before)
        pos2 = await pb2.positions()
        assert pos2[0].qty == pos_before[0].qty == 100
        assert pos2[0].avg_price == pytest.approx(pos_before[0].avg_price)
        assert [o.id for o in pb2.pending_orders] == [resting.id]
        await db.close()
    asyncio.run(go())


# ----------------------------------------------------------------------------- risk.py
def _portfolio(equity, positions=(), broker="paper", ts=None, cash=None) -> Portfolio:
    return Portfolio(ts=ts or utcnow(), cash=equity if cash is None else cash, equity=equity, positions=list(positions),
                     broker=broker)


def test_risk_ceiling_and_reducing(settings):
    settings.data["trading"]["max_gross_pct"] = 0.5
    rm = RiskManager(settings)
    # 50% of 100k = 50k; 700 USO at 75.01 = 52.5k -> too big, 600 fits
    ok, reason = rm.check(mk_order(qty=700), _portfolio(100_000), 75.0)
    assert not ok and "R3" in reason
    assert rm.check(mk_order("USO", qty=600), _portfolio(100_000), 75.0)[0]
    # futures never pass, whatever the equity
    ok, reason = rm.check(mk_order("CL=F", qty=1), _portfolio(1_000_000), 70.0)
    assert not ok and reason == FUTURES_REJECT_MSG
    # Reducing an oversized position is always allowed (fresh manager: the 1M->100k swing above would halt)
    rm = RiskManager(settings)
    big = [TradingPosition(symbol="USO", qty=1000, avg_price=75, market_price=75)]
    ok, reason = rm.check(mk_order(side="sell", qty=400), _portfolio(100_000, big, cash=25_000), 75.0)
    assert ok and "reducing" in reason


def test_risk_size_for(settings):
    rm = RiskManager(settings)
    assert rm.size_for(1.0, 100_000, 75.0, "USO") == 1333          # whole shares of a cash fund
    assert rm.size_for(0.5, 100_000, 75.0, "USO") == 666
    assert rm.size_for(2.5, 100_000, 75.0, "USO") == 1333          # |value| clamped to 1
    assert rm.size_for(1.0, 100_000, 75.0, "USO", cash=7_500.0) == 99   # never more than cash buys at price + tick
    assert rm.size_for(1.0, 100_000, 70.0, "CL=F") == 0            # futures: not tradable (R1)
    assert rm.size_for(1.0, 100_000, 0.0, "USO") == 0
    settings.data["trading"]["max_gross_pct"] = 0.5
    assert rm.size_for(1.0, 100_000, 75.0, "USO") == 666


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
    # Selling to cash is always possible, also while halted: the brake must not lock the oil in
    pos = [TradingPosition(symbol="USO", qty=10, avg_price=75, market_price=75)]
    assert rm.check(mk_order("USO", "sell", 5), _portfolio(89_000, pos, ts=t0 + timedelta(minutes=3)), 75.0)[0]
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


def test_live_lock_refuses_non_paper_without_ack_and_verdict(settings):
    rm = RiskManager(settings)
    ok, reason = rm.check(mk_order("USO", qty=1, broker="alpaca"), _portfolio(100_000, broker="alpaca"), 75.0)
    assert not ok and "live-trading lock" in reason and "live_enabled" in reason
    settings.data["trading"]["live_enabled"] = True
    ok, reason = rm.check(mk_order("USO", qty=1, broker="alpaca"), _portfolio(100_000, broker="alpaca"), 75.0)
    assert not ok and "live_ack" in reason
    settings.data["trading"]["live_ack"] = "I UNDERSTAND"
    ok, reason = rm.check(mk_order("USO", qty=1, broker="alpaca"), _portfolio(100_000, broker="alpaca"), 75.0)
    assert not ok and "practice verdict" in reason and "eligible" in reason       # R7: practice first
    rm.practice_verdict = "eligible"
    assert rm.check(mk_order("USO", qty=1, broker="alpaca"), _portfolio(100_000, broker="alpaca"), 75.0)[0]
    assert rm.live_allowed()


# ----------------------------------------------------------------------------- bot.py
def test_bot_reacts_to_signal(tmp_path, settings, ready_briefing):
    async def go():
        db = await new_db(tmp_path)
        await db.add_prices([PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="test")])
        logs: list[dict] = []
        unsub = bus.subscribe("log", lambda t, d: logs.append(d))
        try:
            tb = bot_mod.TradingBot(db, settings)
            assert isinstance(tb.broker, Broker) and tb.broker.name == "paper" and tb.instrument == "USO"
            await tb.start()
            assert tb.running and not tb.halted
            sig = Signal(ts=utcnow(), name="supply_on_water", value=-1.4, zscore=-1.4, direction="long",
                         strength=1.0, explanation="laden tonnage falling")
            await bus.publish("signal", sig)
            orders = await db.orders()
            assert len(orders) == 1
            o = orders[0]
            # 100k of cash buys 1333 whole shares at 75.01 (never more than cash: R1, 100% ceiling: R3)
            assert (o.symbol, o.side, o.qty, o.status, o.broker) == ("USO", "buy", 1333.0, "filled", "paper")
            assert o.briefing_json and json.loads(o.briefing_json)["ready"] is True       # R5 stored with the order
            port = await tb.portfolio()
            assert port.positions[0].qty == 1333 and port.bot_running and port.broker == "paper"
            assert port.cash == pytest.approx(100_000 - 1333 * 75.01) and port.cash >= 0
            # Price moves: bot marks the broker, P&L shows up
            await bus.publish("price", PricePoint(symbol="USO", ts=utcnow(), close=76.0, source="test"))
            port = await tb.portfolio()
            assert port.positions[0].unrealized_pnl == pytest.approx((76.0 - 75.01) * 1333)
            # Bearish signal -> sell to cash and wait (R2: never short)
            await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=0.7, direction="short", strength=0.5))
            recent = (await db.orders())[0]
            assert (recent.side, recent.qty, recent.status) == ("sell", 1333.0, "filled") and "flatten" in recent.note
            assert (await tb.portfolio()).positions == []
            # Flat -> nothing to do
            n = len(await db.orders())
            await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=0.0, direction="flat", strength=0.0))
            assert len(await db.orders()) == n
            # Half strength long -> 666 shares
            await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=-0.5, direction="long", strength=0.5))
            assert (await tb.portfolio()).positions[0].qty == 666
            assert any(e["source"] == "bot" and "target" in e["text"] for e in logs)
            assert all({"ts", "level", "source", "text"} <= set(e) for e in logs)
            await tb.stop()
            assert not tb.running
            # Signals are ignored while stopped
            n = len(await db.orders())
            await bus.publish("signal", sig)
            assert len(await db.orders()) == n
        finally:
            unsub()
            await db.close()
    asyncio.run(go())


def test_bot_manual_submit_risk_checked_and_reset_paper(tmp_path, settings, ready_briefing):
    async def go():
        db = await new_db(tmp_path)
        await db.add_prices([PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="test"),
                             PricePoint(symbol="CL=F", ts=utcnow(), close=70.0, source="test")])
        tb = bot_mod.TradingBot(db, settings)
        await tb.start()
        o = await tb.submit(Order(id="", ts=utcnow(), symbol="USO", side="buy", qty=100))
        assert o.status == "filled" and o.broker == "paper"
        with pytest.raises(OrderRejected) as ei:
            await tb.submit(Order(id="", ts=utcnow(), symbol="CL=F", side="buy", qty=1))   # futures (R1)
        assert str(ei.value) == FUTURES_REJECT_MSG
        with pytest.raises(OrderRejected):
            await tb.submit(Order(id="", ts=utcnow(), symbol="USO", side="buy", qty=2000))  # > cash (R1)
        rejected = [x for x in await db.orders() if x.status == "rejected"]
        assert rejected and "R1" in rejected[0].note
        assert len(await db.fills()) == 1
        assert await db.get_kv(bot_mod.PRACTICE_STARTED_KEY) is None            # R6: a paper trade never starts the clock
        await db.set_kv(bot_mod.PRACTICE_STARTED_KEY, utcnow().isoformat())     # stand in for the scheduler's counter
        await db.set_kv(bot_mod.PRACTICE_REAL_DAYS_KEY, "95")
        await db.set_kv(bot_mod.PRACTICE_LAST_REAL_DAY_KEY, utcnow().date().isoformat())
        await tb.reset_paper()
        assert await db.orders() == [] and await db.fills() == [] and await db.equity_curve() == []
        # the whole protocol restarts: clock, real-day counter and last counted day go together (PM-3)
        assert await db.get_kv(bot_mod.PRACTICE_STARTED_KEY) is None
        assert await db.get_kv(bot_mod.PRACTICE_REAL_DAYS_KEY) is None
        assert await db.get_kv(bot_mod.PRACTICE_LAST_REAL_DAY_KEY) is None
        resets = json.loads(await db.get_kv(bot_mod.PRACTICE_RESETS_KEY))
        assert len(resets) == 1 and resets[0]["real_days"] == 95 and resets[0]["started_at"]
        rep = await tb.practice()
        assert rep["real_days"] == 0 and rep["resets"] == 1 and rep["last_reset_at"] == resets[0]["ts"]
        port = await tb.portfolio()
        assert port.positions == [] and port.cash == pytest.approx(100_000) and tb.running
        await tb.stop()
        await db.close()
    asyncio.run(go())


def test_bot_kill_switch_halts(tmp_path, settings, ready_briefing):
    async def go():
        db = await new_db(tmp_path)
        tb = bot_mod.TradingBot(db, settings)
        await tb.start()
        await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="test"))
        await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=1, direction="long", strength=1.0))
        assert (await tb.portfolio()).positions[0].qty == 1333
        # Crash: 1333 shares * (75 -> 60) = -20k = -20% -> kill switch
        await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=60.0, source="test"))
        assert tb.halted and "kill switch" in tb.halt_reason
        port = await tb.portfolio()
        assert port.halted and port.max_drawdown > 0.10 and port.equity > 0
        assert not port.positions and port.cash == pytest.approx(port.equity)      # the brake sold everything
        await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=20.0, source="test"))
        assert (await tb.portfolio()).equity == pytest.approx(port.equity)         # the rest of the crash passes by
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
        # R7 is checked before the venue is contacted: the refusal names the missing condition, not the outage
        with pytest.raises(OrderRejected) as ei:
            await tb.submit(Order(id="", ts=utcnow(), symbol="USO", side="buy", qty=1))
        assert "live-trading lock (R7): trading.live_enabled is false" in str(ei.value)
        with pytest.raises(OrderRejected, match="R1: never borrow"):
            await tb.submit(Order(id="", ts=utcnow(), symbol="CL=F", side="buy", qty=1))
        # Even with keys, the risk gate refuses alpaca orders without the typed acknowledgement
        settings.data["keys"]["alpaca_key"] = "k"
        settings.data["keys"]["alpaca_secret"] = "s"
        ok, reason = tb.risk.check(Order(id="x", ts=utcnow(), symbol="USO", side="buy", qty=1, broker="alpaca"),
                                   _portfolio(1_000_000, broker="alpaca"), 75.0)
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
            await ab.submit(mk_order("USO", "buy", 1, broker="alpaca"))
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
        with pytest.raises(OrderRejected):                                 # R2 binds the founders' desks too
            await pb.submit(j)
        j = Order(id=new_order_id(), ts=utcnow(), symbol="USO", side="buy", qty=50, account="JEFFREY")
        assert (await pb.submit(j)).account == "jeffrey"                   # names are case-insensitive
        assert await pb.exposure("USO") == 100 and await pb.exposure("USO", "jeffrey") == 50
        assert pb.pending_orders == []
        fills = await db.fills(account=None)
        assert {f.account for f in fills} == {"bot", "jeffrey"}
        assert len(await db.fills()) == 1                                  # default read = bot only
        rows = {r["account"]: r for r in await pb.accounts()}
        assert rows["jeffrey"]["cash"] == pytest.approx(50_000 - 50 * 70.01) and rows["jeffrey"]["positions_count"] == 1
        assert rows["jeffrey"]["gross_pct"] == pytest.approx(50 * 70 / rows["jeffrey"]["equity"], rel=1e-3)
        assert rows["jeffrey"]["over_cap"] is False
        await db.close()
    asyncio.run(go())


# ----------------------------------------------------------------------------- replay fills (next bar)
def test_paper_replay_order_rests_until_the_next_bar(tmp_path, monkeypatch):
    """During a replay a market order fills at the first bar strictly after the decision (never a price already
    shown), the fill records that bar (``Fill.bar_ts``) and both rows carry the replay id."""
    from tankerwatch import replay as replay_mod
    from tankerwatch.trading import paper as paper_mod

    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        await pb.mark("USO", 99.00)                              # today's price: the practice market
        t0 = utcnow() - timedelta(minutes=30)
        monkeypatch.setattr(replay_mod, "current_id", lambda: "rp-test")
        await pb.mark("USO", 75.00, ts=t0)                       # the replayed bar the trader has seen
        assert pb.marks == {"USO": 75.0} and pb.marks_for(None) == {"USO": 99.0}   # marks are partitioned (finding 3)
        order = await pb.submit(mk_order(symbol="USO", qty=100))
        assert order.status == "submitted" and order.replay_id == "rp-test"
        assert "awaiting next replay bar" in (order.note or "")
        assert [o.id for o in pb.pending_orders] == [order.id]
        assert await pb.cash() == 100_000                        # nothing moved yet
        # a bar not after the decision never fills it
        await pb.mark("USO", 74.00, ts=order.ts - timedelta(seconds=1))
        assert [o.id for o in pb.pending_orders] == [order.id]
        # the first bar after the decision fills it, slipped one tick against the buyer
        bar_ts = order.ts + timedelta(minutes=15)
        await pb.mark("USO", 76.00, ts=bar_ts)
        assert pb.pending_orders == []
        fills = await db.fills(account="bot")
        assert len(fills) == 1 and fills[0].price == 76.01 and fills[0].bar_ts == bar_ts
        assert fills[0].replay_id == "rp-test"
        assert (await db.fills(replay_id="rp-test"))[0].order_id == order.id
        assert round(await pb.cash(), 2) == round(100_000 - 100 * 76.01, 2)
        stored = (await db.orders(replay_id="rp-test"))[0]
        assert stored.status == "filled" and stored.replay_id == "rp-test"
        # the practice book never saw any of it (finding 3)
        assert await pb.cash("bot", replay_id=None) == 100_000 and await db.fills(replay_id=None) == []
        # outside a replay the behaviour is unchanged: a market order fills at the current (practice) mark
        monkeypatch.setattr(replay_mod, "current_id", lambda: None)
        o2 = await pb.submit(mk_order(symbol="USO", qty=10))
        assert o2.status == "filled" and o2.replay_id is None
        assert (await db.fills())[-1].price == 99.01 and await pb.cash() == pytest.approx(100_000 - 10 * 99.01)
        await db.close()
    asyncio.run(go())


def test_replay_equity_row_uses_every_mark_of_the_bar_so_the_worst_drop_is_seen(tmp_path, monkeypatch):
    """Rehearsal 2: BNO is marked before USO at the same bar instant. The row written at BNO's mark still held
    yesterday's USO price and USO's own mark was throttled, so a low on a day before a sale never reached the score."""
    from tankerwatch import replay as replay_mod
    from tankerwatch.trading.paper import max_drawdown_for

    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        monkeypatch.setattr(replay_mod, "current_id", lambda: "rp-dd")
        await pb.mark("USO", 80.0, ts=utcnow() - timedelta(days=6))
        order = await pb.submit(Order(id=new_order_id(), ts=utcnow() - timedelta(days=5), symbol="USO", side="buy",
                                      qty=1000, account="donald"))
        bars = [order.ts + timedelta(days=d) for d in (1, 2, 3)]
        for ts, uso in zip(bars, (80.0, 70.0, 78.0)):                       # bought, low, recovered
            await pb.mark("BNO", 30.0, ts=ts)
            await pb.mark("USO", uso, ts=ts)
        rows = await db.equity_curve(account="donald", replay_id="rp-dd")
        assert [r["equity"] for r in rows] == [99_990.0, 89_990.0, 97_990.0]    # one row a bar, at that bar's close
        assert await max_drawdown_for(db, "donald", "rp-dd") == 0.1
        await db.close()
    asyncio.run(go())


def test_paper_books_are_partitioned_by_replay(tmp_path, monkeypatch):
    """Finding 3: a replay opens a fresh $100k book per account, kept apart from the practice books; the practice
    books come back untouched when the replay ends; a second replay starts fresh again; both survive a restart."""
    from tankerwatch import replay as replay_mod
    from tankerwatch.trading import paper as paper_mod

    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        await pb.mark("USO", 80.0)
        d = Order(id=new_order_id(), ts=utcnow(), symbol="USO", side="buy", qty=100, account="donald")
        assert (await pb.submit(d)).status == "filled"                      # practice: donald holds 100 USO
        assert await pb.cash("donald") == pytest.approx(100_000 - 100 * 80.01)
        # --- replay 1 starts: every account trades a fresh book -------------------------------------------------
        monkeypatch.setattr(replay_mod, "current_id", lambda: "rp-1")
        rows = {r["account"]: r for r in await pb.accounts()}
        assert set(rows) >= {"bot", "jeffrey", "donald"}
        assert all(r["replay_id"] == "rp-1" and r["equity"] == 100_000 and r["cash"] == 100_000
                   and r["positions_count"] == 0 and r["day_pnl"] == 0 for r in rows.values())
        assert await pb.positions("donald") == [] and await pb.exposure("USO", "donald") == 0
        # the leftover 100 USO cannot be sold in the replay (R2 on the fresh book), so no phantom +19.8 %
        with pytest.raises(OrderRejected) as ei:
            await pb.submit(Order(id=new_order_id(), ts=utcnow(), symbol="USO", side="sell", qty=100, account="donald"))
        assert "R2" in str(ei.value)
        t = utcnow() - timedelta(days=10)
        await pb.mark("USO", 50.0, ts=t)                                       # a replayed bar
        o = await pb.submit(Order(id=new_order_id(), ts=t, symbol="USO", side="buy", qty=200, account="donald"))
        await pb.mark("USO", 52.0, ts=t + timedelta(days=1))                   # next bar: the replay order fills
        assert (await pb.order_status(o.id)).status == "filled"
        assert await pb.cash("donald") == pytest.approx(100_000 - 200 * 52.01)
        assert (await pb.positions("donald"))[0].qty == 200
        # explicit books: the practice book is untouched and still valued at its own (practice) mark
        pf = await pb.portfolio_for("donald", None)
        assert pf.positions[0].qty == 100 and pf.cash == pytest.approx(100_000 - 100 * 80.01)
        assert pf.positions[0].market_price == 80.0
        assert (await pb.portfolio_for("donald", "rp-1")).positions[0].qty == 200
        assert (await pb.portfolio_for("jeffrey", "rp-1")).cash == 100_000
        # ledger partitions
        assert len(await db.fills(account="donald")) == 1 and (await db.fills(account="donald"))[0].replay_id == "rp-1"
        assert len(await db.fills(account="donald", replay_id=None)) == 1 and (await db.fills(account="donald", replay_id=None))[0].price == 80.01
        assert len(await db.fills(account="donald", replay_id="any")) == 2
        eq = await db.equity_curve(account="donald")
        assert eq and all(r["replay_id"] == "rp-1" for r in eq)
        assert all(r["replay_id"] is None for r in await db.equity_curve(account="donald", replay_id=None))
        # module-level rebuild from the ledger alone (replay scoring after a restart)
        rebuilt = await paper_mod.portfolio_for(db, "donald", "rp-1", marks={"USO": 52.0})
        assert rebuilt.positions[0].qty == 200 and rebuilt.cash == pytest.approx(100_000 - 200 * 52.01)
        assert rebuilt.equity == pytest.approx(100_000 - 200 * 52.01 + 200 * 52.0)
        # --- replay 1 ends: the practice books come back untouched ------------------------------------------------
        monkeypatch.setattr(replay_mod, "current_id", lambda: None)
        rows = {r["account"]: r for r in await pb.accounts()}
        assert rows["donald"]["replay_id"] is None and rows["donald"]["positions_count"] == 1
        assert rows["donald"]["cash"] == pytest.approx(100_000 - 100 * 80.01)
        assert (await pb.positions("donald"))[0].qty == 100 and await pb.equity("jeffrey") == 100_000
        assert (await db.orders(account="donald"))[0].id == d.id             # the practice ledger only
        # --- replay 2 starts fresh again (nothing carried over from replay 1 either) ----------------------------
        monkeypatch.setattr(replay_mod, "current_id", lambda: "rp-2")
        assert await pb.positions("donald") == [] and await pb.cash("donald") == 100_000
        assert await db.fills(account="donald") == [] and await db.orders(account="donald") == []
        # --- restart: every book is rebuilt into its own partition -------------------------------------------------
        monkeypatch.setattr(replay_mod, "current_id", lambda: None)
        pb2 = PaperBroker(db, 100_000)
        await pb2.connect()
        assert (await pb2.portfolio_for("donald", None)).positions[0].qty == 100
        assert (await pb2.portfolio_for("donald", "rp-1")).positions[0].qty == 200
        assert (await pb2.portfolio_for("donald", "rp-2")).cash == 100_000
        await db.close()
    asyncio.run(go())


def test_paper_never_fills_a_foreign_replay_order(tmp_path, monkeypatch):
    """Finding 10 (broker side): an order resting from a replay that has ended is cancelled ('replay ended'), never
    filled at a practice price; a practice limit order waits out a replay instead of filling at a replayed price;
    ``cancel_replay_orders`` / ``on_replay_end`` cancel eagerly; a stamped foreign order is refused at submit."""
    from tankerwatch import replay as replay_mod
    from tankerwatch.trading import paper as paper_mod

    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        await pb.mark("USO", 80.0)
        # a practice limit buy resting at 60
        lim = await pb.submit(mk_order(symbol="USO", qty=10, type_="limit", limit=60.0))
        assert lim.status == "submitted" and [o.id for o in pb.pending_orders] == [lim.id]
        # replay: a decision rests for the next bar; a replayed bar at 55 must NOT fill the practice limit
        monkeypatch.setattr(replay_mod, "current_id", lambda: "rp-x")
        t = utcnow() - timedelta(days=5)
        await pb.mark("USO", 56.0, ts=t)
        rp_order = await pb.submit(Order(id=new_order_id(), ts=t, symbol="USO", side="buy", qty=50, account="donald"))
        assert rp_order.status == "submitted" and rp_order.replay_id == "rp-x"
        await pb.mark("USO", 55.0, ts=t + timedelta(hours=1))                  # fills the replay order only
        assert (await pb.order_status(rp_order.id)).status == "filled"
        assert (await pb.order_status(lim.id)).status == "submitted"           # the practice limit waited
        assert await pb.cash("bot", replay_id=None) == 100_000
        # a second replay decision left resting when the replay ends
        rp_rest = await pb.submit(Order(id=new_order_id(), ts=utcnow(), symbol="USO", side="buy", qty=5, account="donald"))
        assert rp_rest.status == "submitted"
        # a stamped order of another replay is refused outright
        with pytest.raises(OrderRejected) as ei:
            await pb.submit(Order(id=new_order_id(), ts=utcnow(), symbol="USO", side="buy", qty=1, replay_id="rp-old"))
        assert "rp-old" in str(ei.value)
        # the replay ends: the next practice mark cancels the leftover instead of filling it at today's price
        monkeypatch.setattr(replay_mod, "current_id", lambda: None)
        await pb.mark("USO", 81.0)
        left = await pb.order_status(rp_rest.id)
        assert left.status == "cancelled" and "replay ended" in (left.note or "")
        assert len(await db.fills(account="donald", replay_id="rp-x")) == 1    # no practice-price fill
        assert (await pb.order_status(lim.id)).status == "submitted"           # practice limit still resting (81 > 60)
        await pb.mark("USO", 59.0)
        assert (await pb.order_status(lim.id)).status == "filled"              # ...and fills on its own market
        # eager cancellation at replay end (the hook the replay engine calls)
        monkeypatch.setattr(replay_mod, "current_id", lambda: "rp-y")
        await pb.mark("USO", 40.0, ts=t)
        r1 = await pb.submit(Order(id=new_order_id(), ts=t, symbol="USO", side="buy", qty=3, account="jeffrey"))
        # a resting row of the same replay that only the ledger knows about (another process / before a restart)
        await db.upsert_order(Order(id="ghost-1", ts=t, symbol="USO", side="buy", qty=1, status="submitted",
                                    broker="paper", account="donald", replay_id="rp-y"))
        n = await paper_mod.on_replay_end(db, "rp-y")
        assert n >= 2
        assert (await pb.order_status(r1.id)).status == "cancelled" and pb.pending_orders == []
        ghost = [o for o in await db.orders(account="donald", replay_id="rp-y") if o.id == "ghost-1"][0]
        assert ghost.status == "cancelled" and "replay ended" in ghost.note
        assert await paper_mod.on_replay_end(db, "rp-y") == 0                  # idempotent
        await db.close()
    asyncio.run(go())


def test_paper_zero_in_a_replay_book_halts_the_replay_not_the_practice_account(tmp_path, monkeypatch):
    """R4 inside a replay: the replay is stopped with reason 'zero' and its resting orders are cancelled; kv
    ``trading:halted`` stays clear and the practice books keep trading."""
    from tankerwatch import replay as replay_mod
    from tankerwatch.trading import paper as paper_mod
    from tankerwatch.trading.risk import ZERO_HALT_KEY

    class FakeSession:
        id = "rp-z"
        stopped: list = []

        async def stop(self, reason="stopped"):
            self.stopped.append(reason)

    session = FakeSession()

    async def go():
        db = await new_db(tmp_path)
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        halts: list = []
        unsub = bus.subscribe("halt", lambda t, d: halts.append(d))
        try:
            monkeypatch.setattr(replay_mod, "current_id", lambda: "rp-z")
            monkeypatch.setattr(replay_mod, "active", lambda: session)
            # a legacy short row in the replay book (the kind of bad row R4 exists for)
            t = utcnow() - timedelta(days=3)
            await db.upsert_order(Order(id="short-z", ts=t, symbol="USO", side="sell", qty=2000, status="filled",
                                        broker="paper", account="donald", replay_id="rp-z"))
            await db.add_fill(Fill(order_id="short-z", ts=t, symbol="USO", side="sell", qty=2000, price=75.0,
                                   account="donald", replay_id="rp-z"))
            await pb.connect()
            assert await pb.cash("donald") == pytest.approx(250_000)
            await pb.mark("USO", 75.0, ts=t)
            resting = await pb.submit(Order(id=new_order_id(), ts=t, symbol="USO", side="buy", qty=1, type="limit",
                                            limit_price=50.0, account="jeffrey"))
            await pb.mark("USO", 130.0, ts=t + timedelta(hours=1))       # donald: 250k - 2000 x 130 < 0
            await asyncio.sleep(0)                                        # the scheduled stop runs
            assert session.stopped == ["zero"]
            assert halts and halts[-1]["reason"] == "zero" and halts[-1]["replay_id"] == "rp-z"
            assert (await db.get_kv(ZERO_HALT_KEY) or "") == "" and not pb.zero_halted
            assert (await pb.order_status(resting.id)).status == "cancelled"
            # the practice accounts are untouched and still trade
            monkeypatch.setattr(replay_mod, "current_id", lambda: None)
            await pb.mark("USO", 80.0)
            o = await pb.submit(mk_order(symbol="USO", qty=1))
            assert o.status == "filled" and await pb.cash("donald") == 100_000
        finally:
            unsub()
            await db.close()
    asyncio.run(go())


def test_bot_on_price_passes_bar_ts_so_replay_orders_fill_on_the_next_bar(tmp_path, settings, ready_briefing, monkeypatch):
    """Replay rule end to end through the bot: ``on_price`` hands ``PricePoint.ts`` to the paper broker, so an
    order decided during a replay rests past the bar already shown and fills on the first later bar."""
    from tankerwatch import replay as replay_mod
    from tankerwatch.trading import paper as paper_mod

    async def go():
        db = await new_db(tmp_path)
        t0 = utcnow() - timedelta(minutes=1)      # fresh enough for R5 while the market is open too
        await db.add_prices([PricePoint(symbol="USO", ts=t0, close=75.0, source="test")])
        tb = bot_mod.TradingBot(db, settings)
        await tb.start()
        seen: list = []
        real_mark = tb.broker.mark

        async def spy(symbol, price, ts=None):
            seen.append((symbol, price, ts))
            await real_mark(symbol, price, ts=ts)

        monkeypatch.setattr(tb.broker, "mark", spy)
        await tb.on_price("price", PricePoint(symbol="USO", ts=t0, close=75.0, source="test"))
        assert seen == [("USO", 75.0, t0)]                                 # the bar's own timestamp, not "now"
        monkeypatch.setattr(replay_mod, "current_id", lambda: "rp-bot")
        order = await tb.submit(Order(id="", ts=utcnow(), symbol="USO", side="buy", qty=10))
        assert order.status == "submitted" and order.replay_id == "rp-bot"  # rests: the 75.00 mark was already seen
        assert await db.fills() == []
        # a bar not after the decision (naive ts is read as UTC) leaves it resting
        await tb.on_price("price", PricePoint(symbol="USO", ts=(order.ts - timedelta(seconds=1)).replace(tzinfo=None),
                                              close=74.0, source="test"))
        assert await db.fills() == [] and seen[-1][2].tzinfo is not None
        bar_ts = order.ts + timedelta(minutes=15)
        await tb.on_price("price", PricePoint(symbol="USO", ts=bar_ts, close=76.0, source="test"))
        fills = await db.fills()
        assert len(fills) == 1 and fills[0].order_id == order.id
        assert fills[0].bar_ts == bar_ts and fills[0].replay_id == "rp-bot" and fills[0].price == 76.01
        await tb.stop()
        await db.close()
    asyncio.run(go())


def test_bot_submit_checks_r1_and_the_live_lock_before_contacting_the_venue(tmp_path, settings, ready_briefing):
    """A real-money order the founders have not unlocked is refused with the missing condition (422) even when
    the venue is unreachable; the broker is never contacted first (no 503 'broker unavailable' masking R7)."""
    class DownVenue(Broker):
        name = "alpaca"
        connects = 0

        async def connect(self) -> None:
            self.connects += 1
            raise BrokerUnavailable("host down")

        async def positions(self):
            return []

        async def cash(self) -> float:
            return 0.0

        async def mark(self, symbol: str, price: float) -> None:
            return None

    async def go():
        db = await new_db(tmp_path)
        tb = bot_mod.TradingBot(db, settings)
        venue = DownVenue()
        tb.broker = venue
        with pytest.raises(OrderRejected) as ei:                            # R1 first: futures, whatever the venue
            await tb.submit(Order(id="", ts=utcnow(), symbol="MCL=F", side="buy", qty=1))
        assert str(ei.value) == FUTURES_REJECT_MSG
        with pytest.raises(OrderRejected) as ei:                            # R7: the lock names what is missing
            await tb.submit(Order(id="", ts=utcnow(), symbol="USO", side="buy", qty=1))
        assert "trading.live_enabled is false" in str(ei.value) and "R7" in str(ei.value)
        settings.data["trading"]["live_enabled"] = True
        with pytest.raises(OrderRejected) as ei:
            await tb.submit(Order(id="", ts=utcnow(), symbol="USO", side="buy", qty=1))
        assert "trading.live_ack" in str(ei.value)
        assert venue.connects == 0                                          # the venue was never asked
        settings.data["trading"]["live_ack"] = "I UNDERSTAND"
        with pytest.raises(OrderRejected) as ei:                            # R6/R7: no 90-day practice verdict yet
            await tb.submit(Order(id="", ts=utcnow(), symbol="USO", side="buy", qty=1))
        assert "practice verdict" in str(ei.value) and venue.connects == 0
        await db.close()
    asyncio.run(go())


def test_paper_replay_fill_and_equity_are_stamped_with_the_bar(tmp_path, monkeypatch):
    """Verifier (finding 8, strictly): a replay-book fill and its forced equity snapshot are stamped with the bar
    they were taken at (``Fill.ts == Fill.bar_ts``), not ``utcnow()``, which drifts a few ms past the hold clock
    between driver ticks; with the read cap pinned at the hold both rows are readable, nothing later is."""
    from tankerwatch import models as models_mod
    from tankerwatch import replay as replay_mod

    async def go():
        db = await new_db(tmp_path)
        try:
            pb = PaperBroker(db, 100_000)
            await pb.connect()
            monkeypatch.setattr(replay_mod, "current_id", lambda: "rp-stamp")
            models_mod.set_clock_offset(timedelta(days=-3))               # a replay: the clock sits in the past
            t0 = utcnow()
            await pb.mark("USO", 75.00, ts=t0)
            order = await pb.submit(mk_order(symbol="USO", qty=10))      # decided at the (offset) clock
            assert order.status == "submitted" and order.replay_id == "rp-stamp"
            hold = t0 + timedelta(days=1)                                 # the next day's 23:59:59-style hold point
            models_mod.set_clock_offset(hold - models_mod.realnow())      # the engine moves the clock to the hold ...
            await asyncio.sleep(0.01)                                     # ... and it drifts a few ms past it
            assert utcnow() > hold
            await pb.mark("USO", 76.00, ts=hold)
            fills = await db.fills(replay_id="rp-stamp")
            assert len(fills) == 1 and fills[0].ts == hold and fills[0].bar_ts == hold      # the bar, not utcnow()
            models_mod.set_read_cap_pin(hold)
            try:
                assert models_mod.read_cap() == hold
                def stamps():
                    return [datetime.fromisoformat(str(r["ts"])).astimezone(timezone.utc)
                            for r in rows_cache[-1]]
                rows_cache = [await db.equity_curve(account="bot", replay_id="rp-stamp")]
                assert rows_cache[-1] and all(ts <= hold for ts in stamps())
                assert hold in stamps()                                   # the fill's snapshot sits exactly on the hold
                # a snapshot stamped after the hold (a scheduler tick a few ms later) is not readable while pinned
                await db.add_equity(hold + timedelta(milliseconds=2), 1.0, 1.0, account="bot", replay_id="rp-stamp")
                rows_cache.append(await db.equity_curve(account="bot", replay_id="rp-stamp"))
                assert all(ts <= hold for ts in stamps())
            finally:
                models_mod.set_read_cap_pin(None)
            assert models_mod.read_cap() > hold                           # unpinned: the (drifting) clock again
            # a practice (non-replay) fill keeps the clock stamp
            monkeypatch.setattr(replay_mod, "current_id", lambda: None)
            models_mod.set_clock_offset(None)
            await pb.mark("USO", 99.00)
            before = utcnow()
            o2 = await pb.submit(mk_order(symbol="USO", qty=1))
            f2 = next(f for f in await db.fills(replay_id=None) if f.order_id == o2.id)
            assert f2.bar_ts is None and f2.ts >= before
        finally:
            await db.close()
    try:
        asyncio.run(go())
    finally:
        models_mod.set_read_cap_pin(None)
        models_mod.set_clock_offset(None)


def test_after_the_brake_no_resting_buy_order_fills_and_a_failed_sale_is_tried_again(tmp_path, settings, ready_briefing, monkeypatch):
    async def go():
        db = await new_db(tmp_path)
        tb = bot_mod.TradingBot(db, settings)
        await tb.start()

        async def price(p):
            await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=p, source="test"))
        await price(75.0)
        await tb.submit(mk_order(qty=1200))
        resting = await tb.submit(mk_order(qty=50, type_="limit", limit=50.0))
        assert resting.status == "submitted"
        real = tb.broker.submit

        async def down(order):
            raise bot_mod.BrokerError("no line to the broker")
        monkeypatch.setattr(tb.broker, "submit", down)
        await price(60.0)
        assert tb.halted and (await tb.portfolio()).positions[0].qty == 1200       # could not sell yet
        monkeypatch.setattr(tb.broker, "submit", real)
        await price(49.0)                                                          # below the resting buy order
        assert not (await tb.portfolio()).positions
        assert {o.id: o.status for o in await db.orders()}[resting.id] == "cancelled"
        await tb.stop()
        await db.close()
    asyncio.run(go())
