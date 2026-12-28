"""The founders' trading rules (SPEC Addendum 3, R1-R7), attacked one by one.

R1 never borrow, R2 long-only cash oil funds, R3 100 % ceiling with auto-trim, R4 zero halt, R5 briefing before
every trade, R6 practice protocol, R7 real money off.  Every rule binds every account (bot, jeffrey, donald).
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
from datetime import timedelta
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="tw-rules-"))
os.environ.setdefault("TW_APP__DATA_DIR", str(_TMP / "data"))
os.environ.setdefault("TW_CONFIG", str(_TMP / "config.yaml"))
os.environ["TW_APP__NO_SCHEDULER"] = "1"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tankerwatch import api as api_mod  # noqa: E402
from tankerwatch.analytics import briefing_fallback  # noqa: E402
from tankerwatch.bus import bus  # noqa: E402
from tankerwatch.config import DEFAULTS, Settings, settings  # noqa: E402
from tankerwatch.db import Database  # noqa: E402
from tankerwatch.models import (CargoEstimate, Fill, Order, Position, PricePoint, RegionStats, Signal,  # noqa: E402
                                set_clock_offset, utcnow)
from tankerwatch.trading import bot as bot_mod  # noqa: E402
from tankerwatch.trading.broker import FUTURES_REJECT_MSG, OrderRejected, commission_for, new_order_id  # noqa: E402
from tankerwatch.trading.paper import PaperBroker  # noqa: E402
from tankerwatch.trading.risk import ZERO_HALT_KEY, RiskManager, check_rules, clamp_pct  # noqa: E402


# ----------------------------------------------------------------------------- helpers
def mk_settings(tmp_path, **trading) -> Settings:
    s = Settings(path=tmp_path / "config.yaml")
    s.data["app"]["data_dir"] = str(tmp_path / "data")
    s.data["trading"].update({"broker": "paper", "instrument": "USO", "starting_cash": 100_000.0,
                              "max_gross_pct": 1.0, "max_notional_pct": 1.0, "daily_loss_limit_pct": 0.02,
                              "max_drawdown_pct": 0.10, "live_enabled": False, "live_ack": ""})
    s.data["trading"].update(trading)
    return s


def order(symbol="USO", side="buy", qty=1, account="bot", type_="market", limit=None) -> Order:
    return Order(id=new_order_id(), ts=utcnow(), symbol=symbol, side=side, qty=qty, type=type_,  # type: ignore[arg-type]
                 limit_price=limit, account=account)


async def seed_briefing_data(db: Database, symbol: str = "USO", price: float = 75.0, vessels: int = 60) -> None:
    """Everything the fallback briefing wants to see fresh: ships, a price, a signal, region stats."""
    now = utcnow()
    await db.add_positions([Position(mmsi=200_000_000 + i, ts=now - timedelta(minutes=i % 20), lat=26.0 + i * 0.01,
                                     lon=52.0, sog_kn=12.0, cog_deg=90.0, draught_m=20.0, source="test")
                            for i in range(vessels)])
    await db.add_prices([PricePoint(symbol=symbol, ts=now, close=price, source="test")])
    await db.add_signal(Signal(ts=now, name="supply_on_water", value=-1.0, zscore=-1.0, direction="long", strength=1.0,
                               explanation="test"))
    await db.add_region_stats([RegionStats(region="Persian Gulf", ts=now, vessels=vessels, laden_vessels=30,
                                           laden_tonnes=6e6, laden_bbl=4.4e7),
                               RegionStats(region="GLOBAL", ts=now, vessels=vessels, laden_vessels=30,
                                           laden_tonnes=6e6, laden_bbl=4.4e7, avg_laden_speed_kn=12.0)])
    # Donald's briefing (analytics/briefing.py) also wants cargo estimates, a WTI print and a composite score
    # with at least one usable component; the fallback ignores these extras.
    await db.add_cargo([CargoEstimate(mmsi=200_000_000 + i, ts=now - timedelta(minutes=i % 20), draught_m=20.0,
                                      sog_kn=12.0, laden_fraction=0.9, cargo_tonnes=250_000.0, cargo_bbl=1.8e6,
                                      method="test", confidence=0.8, state="laden") for i in range(vessels)])
    await db.add_prices([PricePoint(symbol="CL=F", ts=now, close=68.0, source="test")])
    await db.add_signal(Signal(ts=now, name="oil_supply_composite", value=-1.0, zscore=-1.0, direction="long",
                               strength=1.0, explanation="test",
                               components={"supply_on_water": {"raw": 4.4e7, "zscore": -1.0, "weight": 1.0,
                                                               "contribution": -1.0, "label": "supply", "status": "ok"}}))


async def plant_legacy_short(db: Database, account: str = "donald", qty: float = 2000, price: float = 75.0) -> None:
    """A stored sell fill with nothing held: the kind of bad row R4 exists for (a short the rules now forbid)."""
    oid = f"legacy-{account}"
    await db.upsert_order(Order(id=oid, ts=utcnow() - timedelta(days=1), symbol="USO", side="sell", qty=qty,
                                status="filled", broker="paper", account=account, note="legacy"))
    await db.add_fill(Fill(order_id=oid, ts=utcnow() - timedelta(days=1), symbol="USO", side="sell", qty=qty, price=price,
                           account=account))


@pytest.fixture
def ready_briefing(monkeypatch):
    async def _ready(db, symbol):
        return {"ready": True, "blockers": [], "sources": {}, "simulated": True, "summary": "stub", "symbol": symbol,
                "implementation": "test"}
    monkeypatch.setattr(bot_mod, "build_briefing", _ready)


# ============================================================================= defaults (R2)
def test_default_instrument_is_uso_and_futures_fall_back(tmp_path):
    assert DEFAULTS["trading"]["instrument"] == "USO"
    assert DEFAULTS["trading"]["tradable"] == ["USO", "BNO"]
    assert DEFAULTS["trading"]["max_gross_pct"] == 1.0 and DEFAULTS["trading"]["max_notional_pct"] == 1.0
    assert "futures_margin_per_contract" not in DEFAULTS["trading"] and "min_trade_strength" not in DEFAULTS["trading"]
    s = mk_settings(tmp_path)
    assert s.get("trading.instrument") == "USO"
    assert api_mod.OrderRequest(side="buy", qty=1).symbol == str(settings.get("trading.instrument"))

    async def go():
        db = await Database(tmp_path / "d.sqlite").connect()
        tb = bot_mod.TradingBot(db, mk_settings(tmp_path, instrument="CL=F"))
        assert tb.instrument == "USO"            # a futures contract in config is never traded (R1)
        await db.close()
    asyncio.run(go())


# ============================================================================= R1 never borrow
def test_r1_borrow_attempt_rejected_cash_never_negative(tmp_path):
    async def go():
        db = await Database(tmp_path / "r1.sqlite").connect()
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        await pb.mark("USO", 75.0)
        for account in ("bot", "jeffrey", "donald"):
            with pytest.raises(OrderRejected) as ei:
                await pb.submit(order(qty=2000, account=account))         # $150k on $100k of cash
            assert "R1" in str(ei.value) and "never borrow" in str(ei.value)
            assert await pb.cash(account) == 100_000 and await pb.positions(account) == []
        # exactly what cash buys at the slipped price passes; one share more does not
        ok_qty = int(100_000 // 75.01)
        assert (await pb.submit(order(qty=ok_qty, account="jeffrey"))).status == "filled"
        assert await pb.cash("jeffrey") >= 0
        with pytest.raises(OrderRejected):
            await pb.submit(order(qty=1, account="jeffrey"))
        # a resting limit that cash can no longer cover is refused at fill time, not filled into debt
        await pb.mark("USO", 80.0)
        lim = await pb.submit(order(qty=1200, account="donald", type_="limit", limit=70.0))   # 84k of 100k: allowed
        assert lim.status == "submitted"
        spend = await pb.submit(order(qty=1000, account="donald"))                              # 80k spent at market
        assert spend.status == "filled" and await pb.cash("donald") == pytest.approx(100_000 - 1000 * 80.01)
        await pb.mark("USO", 69.0)                                                               # limit crosses
        assert lim.status == "rejected" and "R1" in lim.note
        assert await pb.cash("donald") >= 0
        for a in ("bot", "jeffrey", "donald"):
            assert await pb.cash(a) >= 0
        # the pure rule says the same
        ok, why = check_rules("USO", "buy", 2000, 75.01, cash=100_000, held_qty=0, gross_other=0, equity=100_000)
        assert not ok and "R1" in why
        await db.close()
    asyncio.run(go())


def test_r1_futures_are_not_tradable_anywhere(tmp_path):
    async def go():
        db = await Database(tmp_path / "fut.sqlite").connect()
        pb = PaperBroker(db, 1_000_000)
        await pb.connect()
        await pb.mark("CL=F", 70.0)
        await pb.mark("BZ=F", 75.0)
        for sym in ("CL=F", "BZ=F", "MCL=F", "NG=F"):
            for account in ("bot", "jeffrey", "donald"):
                with pytest.raises(OrderRejected) as ei:
                    await pb.submit(order(symbol=sym, qty=1, account=account))
                assert str(ei.value) == FUTURES_REJECT_MSG
        rm = RiskManager(mk_settings(tmp_path, tradable=["CL=F", "USO"]))     # config cannot smuggle a future in
        assert rm.tradable == ("USO",)
        assert rm.size_for(1.0, 1_000_000, 70.0, "CL=F") == 0
        await db.close()
    asyncio.run(go())


# ============================================================================= R2 long only
def test_r2_short_sell_rejected_and_bearish_sells_to_cash(tmp_path, ready_briefing):
    async def go():
        db = await Database(tmp_path / "r2.sqlite").connect()
        s = mk_settings(tmp_path)
        tb = bot_mod.TradingBot(db, s)
        await tb.start()
        await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="t"))
        # bearish with nothing held: nothing to sell, no short
        await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=1.2, direction="short", strength=1.0))
        assert await db.orders() == []
        with pytest.raises(OrderRejected) as ei:
            await tb.submit(order(side="sell", qty=10))
        assert "R2" in str(ei.value)
        # bullish buys up to the ceiling, bearish sells everything to cash and waits
        await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=-1.0, direction="long", strength=1.0))
        assert (await tb.portfolio()).positions[0].qty == 1333
        await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=1.0, direction="short", strength=1.0))
        pf = await tb.portfolio()
        assert pf.positions == [] and pf.cash > 0
        assert all(o.qty > 0 and o.side in ("buy", "sell") for o in await db.orders())
        assert min(float(r["cash"]) for r in await db.equity_curve()) >= 0
        await tb.stop()
        await db.close()
    asyncio.run(go())


# ============================================================================= R3 ceiling + trim
def test_r3_cap_above_one_behaves_as_one(tmp_path):
    assert clamp_pct(1.5, "test.key") == 1.0 and clamp_pct("junk", "test.key2") == 1.0 and clamp_pct(0.4, "t3") == 0.4
    s = mk_settings(tmp_path, max_gross_pct=1.5, max_notional_pct=2.0)
    rm = RiskManager(s)
    assert rm.max_gross_pct == 1.0 and rm.max_notional_pct == 1.0
    assert rm.size_for(1.0, 100_000, 75.0, "USO") == int(100_000 // 75.01)

    async def go():
        db = await Database(tmp_path / "r3.sqlite").connect()
        pb = PaperBroker(db, 100_000, settings=s)
        await pb.connect()
        await pb.mark("USO", 75.0)
        assert pb.max_gross_pct == 1.0
        with pytest.raises(OrderRejected):
            await pb.submit(order(qty=1600, account="jeffrey"))              # 120% of equity: still refused
        assert (await pb.submit(order(qty=1333, account="jeffrey"))).status == "filled"
        await db.close()
    asyncio.run(go())


def test_r3_mark_move_above_cap_trims_bot_only(tmp_path, ready_briefing):
    async def go():
        db = await Database(tmp_path / "trim.sqlite").connect()
        s = mk_settings(tmp_path, max_gross_pct=0.5)
        tb = bot_mod.TradingBot(db, s)
        await tb.start()
        await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="t"))
        await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=-1.0, direction="long", strength=1.0))
        bot_qty = (await tb.portfolio()).positions[0].qty
        assert bot_qty == int(50_000 // 75.01)
        # jeffrey's desk holds the same amount on the same marks
        await tb.broker.submit(order(qty=bot_qty, account="jeffrey"))
        n_jeff = len(await db.orders(account="jeffrey"))
        # USO doubles: the bot's book is now ~ 2/3 invested, above the 50 % ceiling -> trim on this tick
        await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=150.0, source="t"))
        trims = [o for o in await db.orders() if o.note.startswith("trim")]
        assert len(trims) == 1 and trims[0].side == "sell" and trims[0].status == "filled" and "R3" in trims[0].note
        pf = await tb.portfolio()
        gross = sum(abs(p.qty) * p.market_price for p in pf.positions)
        assert gross <= 0.5 * pf.equity + 1e-6 and pf.positions[0].qty > 0
        # once under the ceiling the next tick does not trim again
        await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=150.0, source="t"))
        assert len([o for o in await db.orders() if o.note.startswith("trim")]) == 1
        # manual desks are never trimmed, only flagged
        assert len(await db.orders(account="jeffrey")) == n_jeff
        rows = {r["account"]: r for r in await tb.broker.accounts()}
        assert rows["jeffrey"]["over_cap"] is True and rows["bot"]["over_cap"] is False
        await tb.stop()
        await db.close()
    asyncio.run(go())


# ============================================================================= R4 zero halt
def test_r4_zero_equity_halts_everything_until_reset(tmp_path, ready_briefing):
    async def go():
        db = await Database(tmp_path / "r4.sqlite").connect()
        await plant_legacy_short(db, "donald", qty=2000, price=75.0)       # cash 250k, short 2000 USO
        s = mk_settings(tmp_path)
        tb = bot_mod.TradingBot(db, s)
        halts: list = []
        unsub = bus.subscribe("halt", lambda t, d: halts.append(d))
        try:
            await tb.start()
            assert tb.running and await tb.broker.cash("donald") == pytest.approx(250_000)
            await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="t"))
            assert not tb.zero_halted
            # crafted mark: USO 130 -> donald equity = 250k - 2000 x 130 < 0 -> everything stops
            await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=130.0, source="t"))
            assert await db.get_kv(ZERO_HALT_KEY) == "zero"
            assert tb.zero_halted and tb.halted and not tb.running and "R4" in tb.halt_reason
            assert halts and halts[0]["reason"] == "zero"
            # every new order is refused, in every account
            with pytest.raises(OrderRejected) as ei:
                await tb.submit(order(qty=1))
            assert "R4" in str(ei.value)
            with pytest.raises(OrderRejected):
                await tb.broker.submit(order(qty=1, account="jeffrey"))
            await tb.start()
            assert not tb.running                                              # cannot start while halted
            # a founder resets; the flag clears and trading can resume
            await tb.clear_zero_halt()
            assert (await db.get_kv(ZERO_HALT_KEY) or "") == "" and not tb.zero_halted
            await tb.start()
            assert tb.running
            o = await tb.submit(order(qty=1))
            assert o.status == "filled"
            await tb.stop()
        finally:
            unsub()
            await db.close()
    asyncio.run(go())


def test_r4_zero_halt_closes_every_long_position(tmp_path):
    """R4 says "close everything, halt all trading": when one practice book trips the halt, every long position of
    every practice book is sold at the mark and recorded as a filled ``halt-…`` order (note carries ``flatten``);
    a legacy short cannot be bought back (R1/R2) and stays, logged; a symbol without a mark stays, logged."""
    async def go():
        db = await Database(tmp_path / "r4close.sqlite").connect()
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        await pb.mark("USO", 50.0)
        await pb.mark("BNO", 30.0)
        d = await pb.submit(order(qty=100, account="donald"))                    # donald: 100 USO
        j = await pb.submit(order(symbol="BNO", qty=10, account="jeffrey"))      # jeffrey: 10 BNO
        assert d.status == j.status == "filled"
        resting = await pb.submit(order(type_="limit", limit=40.0, qty=5, account="jeffrey"))
        assert resting.id in pb._book("jeffrey", None).pending
        halts: list = []
        unsub = bus.subscribe("halt", lambda t, data: halts.append(data))
        try:
            pb._book("donald", None).cash = -5.0                                  # a bad fill took donald below zero
            await pb.mark("USO", 50.0)
        finally:
            unsub()
        assert pb.zero_halted and await db.get_kv(ZERO_HALT_KEY) == "zero"
        for acct, sym in (("donald", "USO"), ("jeffrey", "BNO")):
            book = pb._book(acct, None)
            assert book.held(sym) == 0, (acct, sym)
            assert not book.pending
            halt_orders = [o for o in await db.orders(limit=50, account=acct) if o.id.startswith("halt-")]
            assert len(halt_orders) == 1 and halt_orders[0].status == "filled" and halt_orders[0].side == "sell"
            assert "R4" in halt_orders[0].note and "flatten" in halt_orders[0].note
        assert pb._book("donald", None).cash == pytest.approx(-5.0 + 100 * 49.99 - commission_for("USO", 100))
        assert (await pb.order_status(resting.id)).status == "cancelled"
        assert halts and halts[0]["reason"] == "zero"
        assert sorted((c["account"], c["symbol"], c["qty"]) for c in halts[0]["closed"]) == \
            [("donald", "USO", 100.0), ("jeffrey", "BNO", 10.0)]
        with pytest.raises(OrderRejected):
            await pb.submit(order(qty=1, account="donald"))
        # the halt holds across a restart with the positions gone, and the founder reset leaves the books alone
        pb2 = PaperBroker(db, 100_000)
        await pb2.connect()
        assert pb2.zero_halted and pb2._book("donald", None).held("USO") == 0 and pb2._book("jeffrey", None).held("BNO") == 0
        await pb2.clear_zero_halt()
        assert not pb2.zero_halted and (await db.get_kv(ZERO_HALT_KEY) or "") == ""
        # a legacy short cannot be flattened under R1/R2: the halt still trips and the row is left, logged
        db2 = await Database(tmp_path / "r4short.sqlite").connect()
        await plant_legacy_short(db2, "donald", qty=2000, price=75.0)
        pb3 = PaperBroker(db2, 100_000)
        await pb3.connect()
        await pb3.mark("USO", 130.0)
        assert pb3.zero_halted and pb3._book("donald", None).held("USO") == -2000
        assert not [o for o in await db2.orders(limit=50, account="donald") if o.id.startswith("halt-")]
        await db.close()
        await db2.close()
    asyncio.run(go())


# ============================================================================= R5 briefing
def test_r5_briefing_not_ready_blocks_orders_and_publishes(tmp_path, monkeypatch):
    # Donald's briefing wants the news read outside simulation; pin the mode so another file's leak cannot change
    # which sources this test needs (seed_briefing_data seeds the simulation set)
    monkeypatch.setitem(settings.data, "data_mode", "simulation")

    async def go():
        db = await Database(tmp_path / "r5.sqlite").connect()
        s = mk_settings(tmp_path)
        tb = bot_mod.TradingBot(db, s)
        events: list = []
        unsub = bus.subscribe("briefing", lambda t, d: events.append(d))
        try:
            await tb.start()
            await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="t"))
            await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=-1.0, direction="long", strength=1.0))
            assert await db.orders() == []                                     # no ships read -> no trade
            assert events and events[0]["ready"] is False and events[0]["symbol"] == "USO"
            # Donald's briefing (analytics/briefing.py) and the fallback word the blocker differently; either must block.
            assert events[0]["blockers"] and events[0]["implementation"] in ("fallback", "donald")
            assert any(("vessel" in b.lower()) or ("ship" in b.lower()) for b in events[0]["blockers"])
            with pytest.raises(OrderRejected) as ei:
                await tb.submit(order(qty=1))
            assert "R5" in str(ei.value)
            # with everything fresh the same signal trades and the briefing is stored on the order
            await seed_briefing_data(db)
            b = await bot_mod.build_briefing(db, "USO")
            assert b["ready"] is True and b["blockers"] == [] and {"ready", "blockers", "sources", "simulated", "summary"} <= set(b)
            await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=-1.0, direction="long", strength=1.0))
            orders = await db.orders()
            assert len(orders) == 1 and orders[0].status == "filled"
            stored = json.loads(orders[0].briefing_json)
            assert stored["ready"] is True and stored["implementation"] in ("fallback", "donald")
            await tb.stop()
        finally:
            unsub()
            await db.close()
    asyncio.run(go())


def test_r5_fallback_briefing_checks(tmp_path):
    async def go():
        db = await Database(tmp_path / "fb.sqlite").connect()
        b = await briefing_fallback.build(db, "USO")
        assert b["ready"] is False and b["implementation"] == "fallback"
        assert {"positions", "price", "signal", "region_stats"} <= set(b["sources"])
        assert all(src["status"] == "missing" for k, src in b["sources"].items() if k != "positions")
        await seed_briefing_data(db, vessels=49)
        b = await briefing_fallback.build(db, "USO")
        assert not b["ready"] and any("49 live vessels" in x for x in b["blockers"])
        await seed_briefing_data(db, vessels=60)
        b = await briefing_fallback.build(db, "USO")
        assert b["ready"] and b["sources"]["price"]["data"]["close"] == 75.0
        # thresholds are measured on the (simulated) clock: an hour-old price fails inside market hours only
        now = utcnow()
        assert briefing_fallback.max_price_age(now) == (briefing_fallback.PRICE_MAX_AGE_MARKET
                                                        if briefing_fallback.in_market_hours(now)
                                                        else briefing_fallback.PRICE_MAX_AGE_CLOSED)
        b = await briefing_fallback.build(db, "BNO")                          # no BNO price at all
        assert not b["ready"] and any("price BNO missing" in x for x in b["blockers"])
        await db.close()
    asyncio.run(go())


def test_r5_fallback_briefing_never_sees_the_future(tmp_path):
    """Replay/simulation blindness: the briefing's raw SQL reads (positions, region stats) are capped at
    ``models.read_cap()`` like every db.py read, so rows stamped after the replay clock do not exist for it."""
    async def go():
        db = await Database(tmp_path / "cap.sqlite").connect()
        await seed_briefing_data(db, vessels=60)                       # rows stamped at the wall clock
        b = await briefing_fallback.build(db, "USO")
        assert b["ready"] and b["sources"]["positions"]["data"]["live_vessels"] == 60
        assert b["sources"]["region_stats"]["data"]["regions"] == 2  # Persian Gulf + GLOBAL
        set_clock_offset(-timedelta(hours=3))                          # the clock jumps back: those rows are the future
        try:
            b = await briefing_fallback.build(db, "USO")
            assert b["ready"] is False
            assert b["sources"]["positions"]["status"] == "missing"
            assert b["sources"]["positions"]["data"] == {"live_vessels": 0, "newest_ts": None}
            assert b["sources"]["region_stats"]["status"] == "missing"
            assert b["sources"]["region_stats"]["data"]["regions"] == 0
            assert b["sources"]["price"]["status"] == "missing" and b["sources"]["signal"]["status"] == "missing"
            assert any("AIS positions missing" in x for x in b["blockers"])
            assert any("only 0 live vessels" in x for x in b["blockers"])
            assert any("region stats missing" in x for x in b["blockers"])
            assert b["simulated"] is True                               # a shifted clock marks the briefing simulated
        finally:
            set_clock_offset(None)
        b = await briefing_fallback.build(db, "USO")                   # clock back on the wall: everything visible again
        assert b["ready"] and b["sources"]["positions"]["data"]["live_vessels"] == 60
        await db.close()
    asyncio.run(go())


def test_r5_stale_price_is_never_traded_on(tmp_path, ready_briefing):
    async def go():
        db = await Database(tmp_path / "stale.sqlite").connect()
        await db.add_prices([PricePoint(symbol="USO", ts=utcnow() - timedelta(days=2), close=75.0, source="t")])
        s = mk_settings(tmp_path)
        tb = bot_mod.TradingBot(db, s)
        logs: list = []
        unsub = bus.subscribe("log", lambda t, d: logs.append(d))
        try:
            await tb.start()
            await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=-1.0, direction="long", strength=1.0))
            assert await db.orders() == []
            assert any("R5" in e["text"] and "old" in e["text"] for e in logs)
            with pytest.raises(OrderRejected):
                await tb.submit(order(qty=1))
            # a fresh tick unblocks it
            await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="t"))
            await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=-1.0, direction="long", strength=1.0))
            assert len(await db.orders()) == 1
            # ...and a cached price that aged past the threshold blocks again
            tb.last_price_ts["USO"] = utcnow() - timedelta(days=3)
            await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=1.0, direction="short", strength=1.0))
            assert len(await db.orders()) == 1
            await tb.stop()
        finally:
            unsub()
            await db.close()
    asyncio.run(go())


# ============================================================================= R6 / R7
def test_r6_practice_report_and_r7_live_gate(tmp_path, ready_briefing):
    async def go():
        db = await Database(tmp_path / "r6.sqlite").connect()
        s = mk_settings(tmp_path)
        rep = await bot_mod.practice_report(db, s)
        assert rep["started_at"] is None and rep["verdict"] == "health-check" and rep["real_days"] == 0
        tb = bot_mod.TradingBot(db, s)
        await tb.start()
        await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="t"))
        await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=-1.0, direction="long", strength=1.0))
        assert len(await db.orders()) == 1                                    # the bot traded...
        assert await db.get_kv(bot_mod.PRACTICE_STARTED_KEY) is None          # ...but a trade never starts the clock (R6)
        rep = await tb.practice()
        assert rep["started_at"] is None and rep["verdict"] == "health-check" and "real-data day" in rep["message"]
        # the scheduler's gated counter is the only writer: stand in for its first real-data day
        await db.set_kv(bot_mod.PRACTICE_STARTED_KEY, utcnow().isoformat())
        rep = await tb.practice()
        assert rep["verdict"] == "health-check" and rep["days_elapsed"] < 1 and rep["bot_return_pct"] is not None
        # 100 days in, 90 real days, bot ahead of buy-and-hold USO -> eligible
        started = utcnow() - timedelta(days=100)
        await db.set_kv(bot_mod.PRACTICE_STARTED_KEY, started.isoformat())
        await db.set_kv(bot_mod.PRACTICE_REAL_DAYS_KEY, "90")
        await db.add_prices([PricePoint(symbol="USO", ts=started, close=100.0, source="t"),     # USO fell 100 -> 75
                             PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="t")])
        rep = await tb.practice()
        assert rep["buy_and_hold_uso_return_pct"] == pytest.approx(-25.0) and rep["beats_benchmark"] is True
        assert rep["verdict"] == "eligible"
        # not enough real days -> running, simulated days never count
        await db.set_kv(bot_mod.PRACTICE_REAL_DAYS_KEY, "30")
        assert (await tb.practice())["verdict"] == "running"
        # benchmark ahead -> running + the plain warning
        await db.set_kv(bot_mod.PRACTICE_REAL_DAYS_KEY, "90")
        await db.add_prices([PricePoint(symbol="USO", ts=started, close=10.0, source="t")])
        rep = await tb.practice()
        assert rep["verdict"] == "running" and "do not use real money" in rep["message"]
        # R7: a live order names the exact missing condition
        rm = tb.risk
        pf = await tb.portfolio()
        live = order(qty=1)
        live.broker = "alpaca"
        pf.broker = "alpaca"
        ok, why = rm.check(live, pf, 75.0)
        assert not ok and "trading.live_enabled is false" in why
        s.data["trading"]["live_enabled"] = True
        ok, why = rm.check(live, pf, 75.0)
        assert not ok and "trading.live_ack" in why and "I UNDERSTAND" in why
        s.data["trading"]["live_ack"] = "I UNDERSTAND"
        rm.practice_verdict = "running"
        ok, why = rm.check(live, pf, 75.0)
        assert not ok and "practice verdict is 'running'" in why
        rm.practice_verdict = "eligible"
        assert rm.live_allowed()
        await tb.stop()
        await db.close()
    asyncio.run(go())


# ============================================================================= API
@pytest.fixture(scope="module")
def client():
    import tankerwatch.db as dbmod
    settings.data.setdefault("app", {})["no_scheduler"] = "1"
    settings.data["app"]["data_dir"] = str(_TMP / "data-api")
    settings.data["data_mode"] = "simulation"
    saved = dict(settings.data["trading"])
    settings.data["trading"].update({"broker": "paper", "instrument": "USO", "live_enabled": False, "live_ack": "",
                                     "starting_cash": 100_000.0, "max_gross_pct": 1.0, "max_notional_pct": 1.0})
    dbmod._db = None
    bot_mod._bot = None
    app = api_mod.create_app()
    with TestClient(app) as c:
        yield c
    settings.data["trading"] = saved
    dbmod._db = None
    bot_mod._bot = None


def test_r6_simulated_trades_never_start_the_practice_clock(tmp_path, ready_briefing):
    """PM-1: in simulation (an offset clock, simulator-sourced prices) the bot's first paper fill leaves
    kv practice:started_at unset; only the scheduler's gated real-day writer may stamp it. Once stamped, the
    report measures days_elapsed on the WALL clock (not the 60x simulated clock) and scores buy-and-hold USO
    on non-simulated prices only."""
    async def go():
        db = await Database(tmp_path / "r6sim.sqlite").connect()
        s = mk_settings(tmp_path)
        tb = bot_mod.TradingBot(db, s)
        set_clock_offset(timedelta(days=1))                                  # the simulator runs a day ahead
        try:
            await tb.start()
            await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="simulator:tick"))
            await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=-1.0, direction="long", strength=1.0))
            assert len(await db.orders()) == 1 and (await db.orders())[0].status == "filled"
            assert await db.get_kv(bot_mod.PRACTICE_STARTED_KEY) is None      # simulated data never counts
            rep = await tb.practice()
            assert rep["started_at"] is None and rep["days_elapsed"] == 0.0 and rep["buy_and_hold_uso_return_pct"] is None
            # a clock stamped 2 real days ago reads 2 days on the wall clock even though the offset clock says 3
            wall = utcnow() - timedelta(days=1)
            await db.set_kv(bot_mod.PRACTICE_STARTED_KEY, (wall - timedelta(days=2)).isoformat())
            await db.add_prices([PricePoint(symbol="USO", ts=wall - timedelta(days=2), close=10.0, source="simulator:1d"),
                                 PricePoint(symbol="USO", ts=wall - timedelta(hours=1), close=20.0, source="simulator:tick")])
            rep = await tb.practice()
            assert 1.9 < rep["days_elapsed"] < 2.1
            assert rep["buy_and_hold_uso_return_pct"] is None                 # simulator prices never score the benchmark
            await db.add_prices([PricePoint(symbol="USO", ts=wall - timedelta(days=2), close=100.0, source="yahoo:1d"),
                                 PricePoint(symbol="USO", ts=wall - timedelta(minutes=30), close=110.0, source="yahoo:5m")])
            rep = await tb.practice()
            assert rep["buy_and_hold_uso_return_pct"] == pytest.approx(10.0)  # the real prices only
            await tb.stop()
        finally:
            set_clock_offset(None)
            await db.close()
    asyncio.run(go())


def test_r6_reset_paper_restarts_the_whole_protocol_and_is_recorded(tmp_path, ready_briefing):
    """PM-3: POST /api/trading/bot/reset (reset_paper) wipes the track record, so it also clears the real-day
    counter and last counted day, and records the reset (count + dates) in the practice report."""
    async def go():
        db = await Database(tmp_path / "r6reset.sqlite").connect()
        s = mk_settings(tmp_path)
        tb = bot_mod.TradingBot(db, s)
        await tb.start()
        started = utcnow() - timedelta(days=100)
        await db.set_kv(bot_mod.PRACTICE_STARTED_KEY, started.isoformat())
        await db.set_kv(bot_mod.PRACTICE_REAL_DAYS_KEY, "95")
        await db.set_kv(bot_mod.PRACTICE_LAST_REAL_DAY_KEY, utcnow().date().isoformat())
        assert (await tb.practice())["real_days"] == 95
        await tb.reset_paper()
        for key in (bot_mod.PRACTICE_STARTED_KEY, bot_mod.PRACTICE_REAL_DAYS_KEY, bot_mod.PRACTICE_LAST_REAL_DAY_KEY):
            assert await db.get_kv(key) is None, key
        rep = await tb.practice()
        assert rep["started_at"] is None and rep["real_days"] == 0 and rep["verdict"] == "health-check"
        assert rep["resets"] == 1 and rep["last_reset_at"]
        resets = json.loads(await db.get_kv(bot_mod.PRACTICE_RESETS_KEY))
        assert resets[0]["real_days"] == 95 and resets[0]["started_at"] == started.isoformat()
        # a second reset is appended, never overwritten; the restarted window carries the reset note
        await db.set_kv(bot_mod.PRACTICE_STARTED_KEY, utcnow().isoformat())
        await tb.reset_paper()
        rep = await tb.practice()
        assert rep["resets"] == 2 and len(json.loads(await db.get_kv(bot_mod.PRACTICE_RESETS_KEY))) == 2
        await db.set_kv(bot_mod.PRACTICE_STARTED_KEY, utcnow().isoformat())
        assert "paper reset 2x" in (await tb.practice())["message"]
        # the verdict can never be 'eligible' right after a reset: 0 real days whatever the counter said before
        await db.set_kv(bot_mod.PRACTICE_STARTED_KEY, (utcnow() - timedelta(days=100)).isoformat())
        await db.add_prices([PricePoint(symbol="USO", ts=utcnow() - timedelta(days=100), close=100.0, source="t"),
                             PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="t")])
        assert (await tb.practice())["verdict"] == "running"
        await tb.stop()
        await db.close()
    asyncio.run(go())


def test_api_rules_apply_to_every_account(client, monkeypatch):
    db = client.app.state.db
    client.portal.call(db.add_prices, [PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="test")])
    # R5 binds EVERY account (Donald's finding 5): with the ships not read yet, a donald order is refused with the
    # blockers as text, and nothing is stored
    r = client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 100, "account": "donald",
                                                "origin": "dashboard"})
    assert r.status_code == 422, r.text
    assert r.json()["detail"].startswith("briefing not ready (R5): ") and len(r.json()["detail"]) > len("briefing not ready (R5): ")
    assert client.get("/api/trading/orders?account=donald").json() == []
    for account in ("bot", "jeffrey", "donald"):
        r = client.post("/api/trading/order", json={"symbol": "CL=F", "side": "buy", "qty": 1, "account": account})
        assert r.status_code == 422 and r.json()["detail"] == "futures are not tradable (R1: never borrow)", account
        r = client.post("/api/trading/order", json={"symbol": "MCL=F", "side": "buy", "qty": 1, "account": account,
                                                    "origin": "dashboard"})
        assert r.status_code == 422
        r = client.post("/api/trading/order", json={"symbol": "XOM", "side": "buy", "qty": 1, "account": account})
        assert r.status_code == 422 and "R2" in r.json()["detail"]
    # the bot's book without a briefing: R5 refuses too (ships not read yet)
    r = client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 1})
    assert r.status_code == 422 and "R5" in r.text
    # with the briefing ready the desks trade; borrow and short attempts are refused, the account never goes negative
    async def _ready(db, symbol):
        return {"ready": True, "blockers": [], "sources": {}, "simulated": True, "summary": "stub", "symbol": symbol,
                "implementation": "test"}
    monkeypatch.setattr(bot_mod, "build_briefing", _ready)
    r = client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 5000, "account": "jeffrey"})
    assert r.status_code == 422 and "R1" in r.text
    r = client.post("/api/trading/order", json={"symbol": "USO", "side": "sell", "qty": 1, "account": "donald"})
    assert r.status_code == 422 and "R2" in r.text
    r = client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 100, "account": "donald"})
    assert r.status_code == 200 and r.json()["status"] == "filled"
    pf = client.get("/api/trading/portfolio?account=donald").json()
    assert pf["cash"] == pytest.approx(100_000 - 100 * 75.01) and pf["zero_halted"] is False and pf["replay_id"] is None
    # orders carry kind / trim / has_briefing; the briefing is stored with a desk order too (finding 5)
    rows = client.get("/api/trading/orders?account=donald").json()
    assert rows and rows[0]["kind"] == "manual" and rows[0]["trim"] is False and rows[0]["has_briefing"] is True
    assert json.loads(rows[0]["briefing_json"])["ready"] is True


def test_api_briefing_and_practice_endpoints(client):
    r = client.get("/api/trading/briefing?symbol=USO")
    assert r.status_code == 200
    b = r.json()
    assert b["implementation"] in ("fallback", "donald") and {"ready", "blockers", "sources", "simulated", "summary"} <= set(b)
    assert b["ready"] is False and b["blockers"]
    r = client.get("/api/trading/practice")
    assert r.status_code == 200
    p = r.json()
    assert {"started_at", "days_elapsed", "real_days", "bot_return_pct", "buy_and_hold_uso_return_pct", "verdict"} <= set(p)
    assert p["verdict"] in ("health-check", "running", "eligible")


def test_api_zero_halt_and_reset(client, ready_briefing):
    db = client.app.state.db
    client.portal.call(plant_legacy_short, db, "jeffrey", 2000, 75.0)
    bot = client.app.state.scheduler.bot
    client.portal.call(bot.broker.connect)                                   # replay the planted rows
    assert client.get("/api/trading/portfolio?account=jeffrey").json()["positions"][0]["qty"] == -2000
    client.portal.call(bus.publish, "price", PricePoint(symbol="USO", ts=utcnow(), close=130.0, source="test"))
    assert client.portal.call(db.get_kv, ZERO_HALT_KEY) == "zero"
    r = client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 1, "account": "donald"})
    assert r.status_code == 422 and "R4" in r.text
    assert client.get("/api/trading/portfolio?account=donald").json()["zero_halted"] is True
    assert client.post("/api/trading/bot/start").json()["running"] is False     # the bot will not start halted
    # live_enabled on -> reset refused; off but without the founder's acknowledgement -> refused, halt stays
    settings.data["trading"]["live_enabled"] = True
    assert client.post("/api/trading/reset_halt", json={"confirm": "RESET"}).status_code == 422
    settings.data["trading"]["live_enabled"] = False
    for body in (None, {}, {"confirm": "yes"}, {"confirm": "reset"}, "RESET"):
        r = client.post("/api/trading/reset_halt", json=body) if body is not None else client.post("/api/trading/reset_halt")
        assert r.status_code == 422 and "confirm" in r.text, (body, r.text)
        assert client.portal.call(db.get_kv, ZERO_HALT_KEY) == "zero"
    r = client.post("/api/trading/reset_halt", json={"confirm": "RESET", "note": "test founder"})
    assert r.status_code == 200 and r.json()["halted"] is False
    client.portal.call(bus.publish, "price", PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="test"))
    r = client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 1, "account": "donald"})
    assert r.status_code == 200, r.text


def test_api_live_order_names_missing_condition(client):
    """R7 via the API: an order bound for a non-paper venue is 422 with the exact missing condition."""
    bot = client.app.state.scheduler.bot
    bot.broker.name = "alpaca"                                                 # pretend the bot's venue is live
    try:
        r = client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 1})
        assert r.status_code == 422, r.text
        assert "trading.live_enabled is false" in r.text and "R7" in r.text
        settings.data["trading"]["live_enabled"] = True
        r = client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 1})
        assert r.status_code == 422 and "trading.live_ack" in r.text
        settings.data["trading"]["live_ack"] = "I UNDERSTAND"
        r = client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 1})
        assert r.status_code == 422 and "practice verdict" in r.text and "eligible" in r.text
    finally:
        del bot.broker.name
        settings.data["trading"]["live_enabled"] = False
        settings.data["trading"]["live_ack"] = ""
    assert bot.broker.name == "paper"


# ============================================================================= founders audit: borrow-exposure
def test_be1_nan_limit_is_refused_and_a_poison_row_cannot_stall_mark(tmp_path):
    """BE-1: a limit order with a NaN/NULL/inf/<= 0 limit is refused by check_rules and PaperBroker.submit; a poison
    row already on the ledger is cancelled at connect() instead of loaded; a bad order in a book is cancelled by
    mark() instead of aborting the loop (R3 trim, R4 zero-halt and equity snapshots depend on mark() finishing)."""
    from math import inf, nan
    from tankerwatch.trading.paper import BAD_LIMIT_NOTE, limit_of

    for bad in (nan, inf, -inf, 0.0, -5.0, None):
        ok, why = check_rules("USO", "buy", 10, bad, cash=100_000, held_qty=0, gross_other=0, equity=100_000)
        assert not ok and "no valid price" in why, bad
    ok, why = check_rules("USO", "buy", nan, 50.0, cash=100_000, held_qty=0, gross_other=0, equity=100_000)
    assert not ok and "quantity" in why

    async def go():
        db = await Database(tmp_path / "nan.sqlite").connect()
        pb = PaperBroker(db, 100_000)
        await pb.connect()
        await pb.mark("USO", 50.0)
        for bad in (nan, inf, 0.0, None):
            with pytest.raises(OrderRejected) as ei:
                await pb.submit(order(type_="limit", limit=bad, qty=10, account="donald"))
            assert "limit_price" in str(ei.value), bad
        assert await db.orders(limit=10, account="donald") == []
        # a poison row from before validation (NaN is stored as NULL by SQLite): resting, limit_price None
        poison = order(type_="limit", limit=None, qty=10, account="donald")
        poison.status, poison.broker, poison.id = "submitted", "paper", "man-poison"
        await db.upsert_order(poison)
        assert limit_of(poison) is None
        pb2 = PaperBroker(db, 100_000)
        await pb2.connect()                                   # used to load it into pending
        assert all(not b.pending for b in pb2._books.values())
        stored = await pb2.order_status("man-poison")
        assert stored.status == "cancelled" and BAD_LIMIT_NOTE in (stored.note or "")
        await pb2.mark("USO", 51.0)                           # used to raise TypeError on every USO tick
        # a bad order that reaches a book in memory is cancelled by the next mark, the loop finishes
        good = await pb2.submit(order(type_="limit", limit=40.0, qty=10, account="jeffrey"))
        bad = order(type_="limit", limit=None, qty=10, account="jeffrey")
        bad.id, bad.status = "man-bad-mem", "submitted"
        pb2._book("jeffrey", None).pending[bad.id] = bad
        await pb2.mark("USO", 39.0)
        book = pb2._book("jeffrey", None)
        assert "man-bad-mem" not in book.pending and good.id not in book.pending   # good one filled at 40
        assert book.held("USO") == 10
        await db.close()
    asyncio.run(go())


def test_be2_tradable_is_clamped_to_uso_bno_everywhere(tmp_path):
    """BE-2: ``trading.tradable`` can narrow USO/BNO but never widen it: leveraged (UCO) or inverse (SCO) oil funds
    are leverage / shorting by proxy (R1/R2). The broker/risk layer drops them like clamp_pct clamps the ceilings,
    and Settings.save refuses to persist them."""
    from tankerwatch.config import TRADABLE_ALLOWED
    from tankerwatch.trading.broker import TRADABLE_DEFAULT, is_tradable, normalise_tradable

    assert TRADABLE_DEFAULT == TRADABLE_ALLOWED == ("USO", "BNO")
    assert normalise_tradable(["USO", "BNO", "UCO", "SCO", "SPY", "CL=F"]) == ("USO", "BNO")
    assert normalise_tradable(["bno"]) == ("BNO",)                       # narrowing still works
    assert normalise_tradable(["SCO"]) == ("USO", "BNO")                 # nothing left -> the default, never SCO
    assert not is_tradable("UCO", ["USO", "UCO"]) and not is_tradable("SCO", ["SCO"])
    assert RiskManager(mk_settings(tmp_path, tradable=["USO", "SCO", "UCO"])).tradable == ("USO",)
    ok, why = check_rules("UCO", "buy", 1, 30.0, cash=100_000, held_qty=0, gross_other=0, equity=100_000,
                          tradable=["USO", "UCO"])
    assert not ok and "R2" in why

    s = mk_settings(tmp_path)
    s.save({"trading": {"tradable": ["uso", "BNO"]}})
    assert s.get("trading.tradable") == ["uso", "BNO"]
    for bad in (["USO", "BNO", "UCO", "SCO"], ["SCO"], "UCO", [1, 2]):
        with pytest.raises(ValueError):
            s.save({"trading": {"tradable": bad}})
    assert s.get("trading.tradable") == ["uso", "BNO"]                  # the file was not touched

    async def go():
        db = await Database(tmp_path / "lev.sqlite").connect()
        pb = PaperBroker(db, 100_000, settings=mk_settings(tmp_path, tradable=["USO", "BNO", "SCO", "UCO"]))
        await pb.connect()
        await pb.mark("SCO", 20.0)
        await pb.mark("UCO", 30.0)
        for sym in ("SCO", "UCO"):
            for account in ("bot", "jeffrey", "donald"):
                with pytest.raises(OrderRejected) as ei:
                    await pb.submit(order(symbol=sym, qty=100, account=account))
                assert "R2" in str(ei.value) and "USO, BNO" in str(ei.value), (sym, account)
        assert (await pb.portfolio("donald")).cash == 100_000
        await db.close()
    asyncio.run(go())


def test_api_rejects_nan_limits_and_leveraged_tradable(client, ready_briefing):
    """BE-1/BE-2 over the public API: a NaN/inf/<= 0 qty or limit is 422 at validation; PUT /api/config cannot
    make UCO/SCO tradable (422, config unchanged) and such an order is refused by R2, not merely by R5."""
    client.portal.call(client.app.state.db.add_prices, [PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="test")])
    stored_before = client.get("/api/trading/orders?account=donald").json()
    base = '"symbol":"USO","side":"buy","account":"donald","origin":"dashboard"'
    # raw bodies: the JS/curl repro sends the NaN literal, which Python's json.loads (FastAPI) accepts
    for body in ('"qty":10,"type":"limit","limit_price":NaN', '"qty":10,"type":"limit","limit_price":Infinity',
                 '"qty":10,"type":"limit","limit_price":0', '"qty":10,"type":"limit","limit_price":-1',
                 '"qty":NaN,"type":"market"', '"qty":Infinity,"type":"market"', '"qty":-Infinity,"type":"market"'):
        r = client.post("/api/trading/order", content="{" + base + "," + body + "}",
                        headers={"Content-Type": "application/json"})
        assert r.status_code == 422, (body, r.text)
        assert "limit_price" in r.text or "qty" in r.text, r.text
    assert client.get("/api/trading/orders?account=donald").json() == stored_before   # nothing stored
    before = list(settings.get("trading.tradable"))
    r = client.put("/api/config", json={"trading": {"tradable": ["USO", "BNO", "UCO", "SCO"]}})
    assert r.status_code == 422 and "UCO" in r.text and "SCO" in r.text, r.text
    assert list(settings.get("trading.tradable")) == before
    for sym in ("UCO", "SCO"):
        r = client.post("/api/trading/order", json={"symbol": sym, "side": "buy", "qty": 1, "account": "jeffrey"})
        assert r.status_code == 422 and "R2" in r.json()["detail"] and "USO, BNO" in r.json()["detail"], r.text
    r = client.put("/api/config", json={"trading": {"tradable": ["USO", "BNO"]}})
    assert r.status_code == 200, r.text
