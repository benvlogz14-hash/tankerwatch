"""Regression tests for the review findings fixed in the hardening pass (physics, trading, API, ingest, perf)."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="tw-review-"))
os.environ.setdefault("TW_APP__DATA_DIR", str(_TMP / "data"))
os.environ.setdefault("TW_APP__NO_SCHEDULER", "1")

import pandas as pd  # noqa: E402
import pytest  # noqa: E402

from tankerwatch import config as config_mod  # noqa: E402
from tankerwatch.analytics import cargo, fleet, regions, signals  # noqa: E402
from tankerwatch.config import Settings, redact_secrets, validate_shape  # noqa: E402
from tankerwatch.db import Database  # noqa: E402
from tankerwatch.ingest import flights  # noqa: E402
from tankerwatch.ingest.base import Connector  # noqa: E402
from tankerwatch.ingest.vessel_specs import enrich  # noqa: E402
from tankerwatch.models import (CargoEstimate, Portfolio, Position, PricePoint, RegionStats, Signal,  # noqa: E402
                                VesselClass, VesselStatic, utcnow)
from tankerwatch.trading import bot as bot_mod  # noqa: E402
from tankerwatch.trading.broker import BrokerError, BrokerUnavailable, OrderRejected  # noqa: E402
from tankerwatch.trading.ibkr import IBKRBroker  # noqa: E402
from tankerwatch.trading.risk import RiskManager  # noqa: E402

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)


def run(coro):
    return asyncio.run(coro)


def vlcc(mmsi: int = 1) -> VesselStatic:
    return VesselStatic(mmsi=mmsi, vessel_class=VesselClass.VLCC, length_m=333, beam_m=60, design_draught_m=22.0,
                        dwt_t=300_000)


def pos(mmsi: int, sog: float, draught: float | None, ts: datetime = NOW) -> Position:
    return Position(mmsi=mmsi, ts=ts, lat=26.0, lon=52.0, sog_kn=sog, draught_m=draught, source="test")


@pytest.fixture
def settings(tmp_path):
    s = Settings(path=tmp_path / "config.yaml")
    s.data["app"]["data_dir"] = str(tmp_path / "data")
    s.data["trading"].update({"broker": "paper", "instrument": "USO", "starting_cash": 1_000_000.0,
                              "max_notional_pct": 0.25, "max_gross_pct": 1.0, "daily_loss_limit_pct": 0.02,
                              "max_drawdown_pct": 0.10, "live_enabled": False, "live_ack": ""})
    return s


@pytest.fixture
def ready_briefing(monkeypatch):
    """R5 stub: the bot's pre-trade briefing reports ready (the real checks live in test_rules.py)."""
    async def _ready(db, symbol):
        return {"ready": True, "blockers": [], "sources": {}, "simulated": True, "summary": "test", "symbol": symbol}
    monkeypatch.setattr(bot_mod, "build_briefing", _ready)


# ============================================================================ cargo physics
class TestCargoPhysics:
    def test_stale_draught_at_design_is_not_overridden_by_speed(self):
        """physics-fused-stale-override: a VLCC at its design draught 200 h ago steaming at 14 kn is laden."""
        e = cargo.estimate(vlcc(), pos(1, 14.0, 22.0), draught_age_hours=200.0)
        assert e.method == "fused" and e.state == "laden" and e.laden_fraction > 0.95
        assert e.confidence >= 0.45
        # ...and a ballast-draught hull crawling at 10 kn stays ballast with ~zero cargo
        b = cargo.estimate(vlcc(), pos(1, 10.0, 9.2), draught_age_hours=100.0)
        assert b.state == "ballast" and b.cargo_bbl < 150_000

    def test_speed_prior_only_moves_ambiguous_draughts(self):
        amb = cargo.estimate(vlcc(), pos(1, 14.0, 15.0), draught_age_hours=100.0)
        amb_slow = cargo.estimate(vlcc(), pos(1, 10.0, 15.0), draught_age_hours=100.0)
        assert amb.laden_fraction != amb_slow.laden_fraction          # mid-band: speed informs
        assert cargo.draught_ambiguity(0.0) == cargo.draught_ambiguity(1.0) == 0.0
        assert cargo.draught_ambiguity(0.5) == 1.0

    def test_stale_floor_is_generous(self):
        fresh = cargo.draught_confidence(0.0, 1.0, 21.5, 22.0)
        stale = cargo.draught_confidence(1e6, 1.0, 21.5, 22.0)
        assert fresh > stale >= cargo.STALE_AGE_FLOOR * 0.95           # floor 0.6, not 0.4

    def test_dims_quality_not_inflated_by_enrich(self):
        """physics-dims-quality-inflated-by-enrich: class-table fills never earn the 'measured' quality."""
        lb_only = VesselStatic(mmsi=1, length_m=245, beam_m=42)
        assert cargo.resolve_dims(lb_only)["dims_quality"] == 0.85
        enriched = enrich(lb_only)
        assert enriched.design_draught_m and enriched.dwt_t
        assert set(enriched.specs_filled) >= {"design_draught_m", "dwt_t"}
        assert cargo.resolve_dims(enriched)["dims_quality"] == 0.85     # was 1.0 before the fix
        class_only = enrich(VesselStatic(mmsi=2, vessel_class=VesselClass.VLCC))
        assert cargo.resolve_dims(class_only)["dims_quality"] == 0.7
        # legacy row without provenance but with every dimension equal to the table is a fill in disguise
        legacy = VesselStatic(mmsi=3, vessel_class=VesselClass.VLCC, length_m=330, beam_m=60, design_draught_m=22.0, dwt_t=300_000)
        assert cargo.resolve_dims(legacy)["dims_quality"] == 0.7
        # a genuinely measured ship keeps 1.0
        assert cargo.resolve_dims(vlcc())["dims_quality"] == 1.0

    def test_per_class_ballast_ratio(self):
        """physics-class-ballast-ratios-ignored: an MR product tanker uses 0.46, a VLCC 0.42."""
        assert cargo.ballast_ratio_for(VesselClass.MR) == pytest.approx(0.46)
        assert cargo.ballast_ratio_for(VesselClass.VLCC) == pytest.approx(0.42)
        assert cargo.CLASS_TABLE[VesselClass.MR]["ballast_draught_ratio"] == pytest.approx(0.46)
        mr = VesselStatic(mmsi=2, vessel_class=VesselClass.MR, design_draught_m=12.0, dwt_t=50_000, length_m=183, beam_m=32)
        e = cargo.estimate(mr, Position(mmsi=2, ts=NOW, lat=0, lon=0, sog_kn=0.0, draught_m=5.5), 0.0)
        assert e.laden_fraction == 0.0 and e.cargo_tonnes == 0.0        # 5.5 m < 0.46*12 = 5.52 → empty, not 2 % laden

    def test_engine_seeds_draught_age_from_db(self, tmp_path):
        """physics-draught-age-resets-on-restart: a restarted engine recovers when the draught last changed."""
        async def go():
            db = await Database(tmp_path / "seed.sqlite").connect()
            try:
                await db.upsert_vessel(vlcc(7))
                t0 = NOW - timedelta(hours=60)
                hist = [CargoEstimate(mmsi=7, ts=t0 + timedelta(hours=h), laden_fraction=1.0, cargo_tonnes=1.0,
                                      cargo_bbl=7.0, state="laden", confidence=1.0, method="draught", draught_m=21.5,
                                      design_draught_m=22.0, dwt_t=300_000, vessel_class=VesselClass.VLCC)
                        for h in range(0, 50, 10)]
                await db.add_cargo(hist)
                fresh_engine = cargo.CargoEngine(db=db)
                e = await fresh_engine.on_position("position", pos(7, 0.0, 21.5))
                assert e is not None
                seeded = fresh_engine._draught.get(7)
                assert seeded is not None and seeded[0] == 21.5
                assert abs((seeded[1] - t0).total_seconds()) < 1          # ts of the *first* row at this draught
                aged = cargo.estimate(vlcc(7), pos(7, 0.0, 21.5), 0.0)
                assert e.confidence < aged.confidence                       # 60 h old, not brand new
                await fresh_engine.flush()
            finally:
                await db.close()
        run(go())

    def test_engine_batches_writes(self, tmp_path):
        async def go():
            db = await Database(tmp_path / "batch.sqlite").connect()
            try:
                engine = cargo.CargoEngine(db=db, flush_rows=3)
                for m in (1, 2):
                    await engine.on_position("position", pos(m, 0.0, 21.5))
                assert engine.pending == 2 and engine.flushed == 0
                await engine.on_position("position", pos(3, 0.0, 21.5))      # hits flush_rows
                assert engine.pending == 0 and engine.flushed == 3
                cur = await db.conn.execute("SELECT COUNT(*) FROM cargo")
                assert (await cur.fetchone())[0] == 3
                await engine.stop()
            finally:
                await db.close()
        run(go())


# ============================================================================ fleet
class TestFleet:
    def test_stationary_since_ignores_single_blip(self):
        """physics-stationary-since-single-blip"""
        track = [Position(mmsi=1, ts=NOW - timedelta(hours=9 * 24 - i * 6), lat=0, lon=0, sog_kn=0.2) for i in range(36)]
        blip = track[18]
        track[18] = blip.model_copy(update={"sog_kn": 1.4})
        assert fleet.stationary_since(track) == track[0].ts
        for k in (17, 18, 19):
            track[k] = track[k].model_copy(update={"sog_kn": 6.0})
        assert fleet.stationary_since(track) == track[20].ts           # sustained movement does break the run
        assert fleet.stationary_since(track[-1:] and [track[-1].model_copy(update={"sog_kn": 8.0})] * 3) is None

    def test_floating_storage_reads_newest_rows(self, tmp_path):
        """physics-floating-storage-track-truncation: a vessel with >4000 fixes in the window is still found."""
        now = utcnow().replace(microsecond=0)       # db.track() reads back from the real clock, not from NOW

        async def go():
            db = await Database(tmp_path / "fs.sqlite").connect()
            try:
                await db.upsert_vessel(vlcc(1))
                rows = []
                # 5000 fast fixes long ago, then 9 days anchored (one fix per hour)
                for i in range(5000):
                    rows.append(Position(mmsi=1, ts=now - timedelta(days=9, minutes=5000 - i), lat=20.0, lon=60.0, sog_kn=12.0))
                for h in range(9 * 24, -1, -1):
                    rows.append(Position(mmsi=1, ts=now - timedelta(hours=h), lat=20.0, lon=60.0, sog_kn=0.1, draught_m=21.5))
                await db.add_positions(rows)
                est = cargo.estimate(vlcc(1), rows[-1], 0.0)
                await db.add_cargo([est])
                since = await fleet.floating_storage(db, [rows[-1]], {1: est}, now)
                assert 1 in since and abs((since[1] - (now - timedelta(days=9))).total_seconds()) < 3600
            finally:
                await db.close()
        run(go())

    def test_fleet_summary_24h_delta_with_dense_history(self, tmp_path):
        """physics-fleet-summary-24h-window-too-short: 6-h cadence x 18 regions must still find the row 24 h ago."""
        async def go():
            db = await Database(tmp_path / "fsum.sqlite").connect()
            try:
                rows = []
                regs = list(regions.REGIONS) + [fleet.GLOBAL]
                for k in range(0, 60):                                   # 60 runs, every 10 minutes (live cadence)
                    ts = NOW - timedelta(minutes=10 * (59 - k))
                    for r in regs:
                        rows.append(RegionStats(region=r, ts=ts, laden_bbl=1e6 * (1 + k), vessels=10))
                # the 24h-ago run
                for r in regs:
                    rows.append(RegionStats(region=r, ts=NOW - timedelta(hours=24, minutes=1), laden_bbl=5e5, vessels=5))
                await db.add_region_stats(rows)
                s = await fleet.fleet_summary(db)
                assert s["laden_bbl"] == pytest.approx(60e6)
                assert s["laden_bbl_change_24h"] == pytest.approx(60e6 - 5e5)
            finally:
                await db.close()
        run(go())


# ============================================================================ signals
class TestSignals:
    def _frame(self, days=40):
        rs, px, fl = [], [], []
        for d in range(days):
            ts = NOW - timedelta(days=days - d)
            rs.append(RegionStats(region=fleet.GLOBAL, ts=ts, laden_bbl=1e9, floating_storage_bbl=0.0 if d < 25 else 2e6,
                                  loadings_bbl_per_day=4e7, discharges_bbl_per_day=4e7, vessels=100))
            if ts.weekday() < 5:                                        # no weekend prints
                px.append(PricePoint(symbol="CL=F", ts=ts, close=70.0 + d * 0.1, source="t"))
            fl.append((ts, 9000))
        return signals.build_frame(rs, px, fl)

    def test_backtest_skips_ffilled_weekend_closes(self):
        """physics-backtest-ffilled-weekend-days"""
        frame = self._frame()
        assert "close_raw" in frame.columns
        assert frame["close_raw"].isna().sum() > 0 and frame["close"].isna().sum() < frame["close_raw"].isna().sum()
        bt = signals.backtest_frame(frame)
        real_sessions = int(frame["close_raw"].dropna().shape[0])
        assert bt["days"] <= real_sessions                               # weekends are not trading days

    def test_zero_base_change_is_symmetric(self):
        """physics-pct-change-zero-base-asymmetry: a build from 0 and a draw to 0 have equal magnitude."""
        s = pd.Series([0.0] * 10 + [2e6] * 7 + [0.0] * 7)
        lc = signals._log_change(s, 7)
        assert lc.iloc[10] == pytest.approx(-lc.iloc[17])
        assert signals._log_change(pd.Series([1e9] * 7 + [1.07e9]), 7).iloc[-1] == pytest.approx(6.77, abs=0.05)

    def test_feature_frame_uses_daily_closes_not_row_cap(self, tmp_path):
        """physics-prices-row-cap-drops-daily-history: thousands of intraday ticks must not crowd out daily bars."""
        async def go():
            db = await Database(tmp_path / "sig.sqlite").connect()
            try:
                days = 120
                rs, px = [], []
                for d in range(days):
                    ts = NOW - timedelta(days=days - d)
                    rs.append(RegionStats(region=fleet.GLOBAL, ts=ts, laden_bbl=1e9, floating_storage_bbl=1e8,
                                          loadings_bbl_per_day=4e7, discharges_bbl_per_day=4e7, vessels=100))
                    px.append(PricePoint(symbol="CL=F", ts=ts, close=70.0 + d * 0.01, source="simulator:1d"))
                # 6000 intraday ticks on the final day
                for m in range(6000):
                    px.append(PricePoint(symbol="CL=F", ts=NOW - timedelta(minutes=m), close=71.0, source="simulator:tick"))
                await db.add_region_stats(rs)
                await db.add_prices(px)
                await db.set_kv("aircount:" + NOW.date().isoformat(), "9000")
                frame = await signals.feature_frame(db, days=90)
                assert frame["close"].notna().sum() >= 85                # ~one close per day, not 1 day of ticks
                daily = await db.daily_closes("CL=F", days=200)
                assert len(daily) == days + 1 or len(daily) == days
            finally:
                await db.close()
        run(go())


# ============================================================================ regions
class TestRegions:
    @pytest.mark.parametrize("name,lat,lon,expected", [
        ("Dos Bocas", 18.5, -93.2, "US Gulf"), ("Coatzacoalcos", 18.15, -94.4, "US Gulf"), ("Cayo Arcas", 20.2, -91.9, "US Gulf"),
        ("Lagos STS", 6.3, 3.4, "West Africa"), ("Lome STS", 6.0, 1.3, "West Africa"),
        ("Balboa anchorage", 8.0, -79.5, "Pacific"), ("Cristobal", 9.5, -79.9, "Caribbean"), ("Jose", 10.1, -64.7, "Caribbean"),
        ("Houston", 29.55, -94.95, "US Gulf"), ("off Mexico Pacific", 15.0, -100.0, "Pacific"), ("Bonny", 4.4, 7.15, "West Africa"),
    ])
    def test_region_points(self, name, lat, lon, expected):
        assert regions.region_of(lat, lon) == expected, name

    def test_dos_bocas_port(self):
        assert regions.port_of(18.45, -93.2) == "Dos Bocas" and regions.PORT_ROLES["Dos Bocas"] == "export"


# ============================================================================ trading
class _FlakyBroker:
    """Paper-like broker whose reads fail on demand."""
    name = "paper"

    def __init__(self, inner):
        self.inner = inner
        self.fail = False

    def __getattr__(self, item):
        return getattr(self.inner, item)

    async def cash(self):
        if self.fail:
            raise BrokerUnavailable("venue down")
        return await self.inner.cash()

    async def positions(self):
        if self.fail:
            raise BrokerUnavailable("venue down")
        return await self.inner.positions()


class TestTrading:
    def test_risk_ignores_non_positive_equity_and_reports_changes(self, settings):
        rm = RiskManager(settings)
        assert rm.observe(100_000.0, NOW) is True
        assert rm.observe(0.0, NOW) is False and rm.observe(-5.0, NOW) is False and rm.observe(float("nan"), NOW) is False
        assert not rm.halted and rm.peak_equity == 100_000.0
        assert rm.observe(100_000.0, NOW + timedelta(minutes=1)) is False       # nothing changed
        assert rm.observe(101_000.0, NOW + timedelta(minutes=2)) is True        # new peak

    def test_risk_refuses_stale_portfolio(self, settings):
        rm = RiskManager(settings)
        pf = Portfolio(ts=NOW, cash=0.0, equity=0.0, positions=[], broker="paper", stale=True)
        o = bot_mod.Order(id="x", ts=NOW, symbol="CL=F", side="buy", qty=1, type="market", broker="paper")
        ok, reason = rm.check(o, pf, 70.0)
        assert not ok and "unavailable" in reason

    def test_broker_outage_does_not_trip_kill_switch(self, tmp_path, settings, ready_briefing):
        """trading-false-kill-switch-on-broker-error"""
        async def go():
            db = await Database(tmp_path / "t.sqlite").connect()
            try:
                tb = bot_mod.TradingBot(db, settings)
                tb.broker = _FlakyBroker(tb.broker)
                await tb.start()
                await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="t"))
                await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=1, direction="long", strength=1.0))
                assert (await tb.portfolio()).positions[0].qty == 3332
                tb.broker.fail = True
                tb._last_observe = None
                await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=75.5, source="t"))
                pf = await tb.portfolio()
                assert pf.stale is True and not tb.halted and pf.equity > 0
                n = len(await db.orders())
                await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=-1, direction="short", strength=1.0))
                assert len(await db.orders()) == n                                   # nothing traded on a stale read
                tb.broker.fail = False
                assert (await tb.portfolio()).stale is False
                await tb.stop()
            finally:
                await db.close()
        run(go())

    def test_working_orders_count_towards_exposure(self, tmp_path, settings, ready_briefing):
        """trading-duplicate-orders-remote-unfilled"""
        async def go():
            db = await Database(tmp_path / "w.sqlite").connect()
            try:
                tb = bot_mod.TradingBot(db, settings)
                await tb.start()
                await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="t"))
                # pretend a 3-lot buy is working at the venue
                tb._working["w1"] = bot_mod.Order(id="w1", ts=utcnow(), symbol="USO", side="buy", qty=3332, type="market",
                                                  broker="paper", status="submitted")
                assert tb._working_qty("USO") == 3332
                n = len(await db.orders())
                await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=1, direction="long", strength=1.0))
                assert len(await db.orders()) == n                                   # target 3 already covered
                await tb.stop()
            finally:
                await db.close()
        run(go())

    def test_reversal_flattens_first_even_under_daily_loss_limit(self, tmp_path, settings, ready_briefing):
        """trading-reversal-blocked-cannot-flatten"""
        async def go():
            db = await Database(tmp_path / "r.sqlite").connect()
            try:
                tb = bot_mod.TradingBot(db, settings)
                await tb.start()
                await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="t"))
                await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=1, direction="long", strength=1.0))
                assert (await tb.portfolio()).positions[0].qty == 3332
                # -8% day on a 25% position (~ -2% of equity): daily loss limit now blocks increases
                await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=69.5, source="t"))
                tb._last_observe = None
                await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=68.9, source="t"))
                ok, reason = tb.risk.check(bot_mod.Order(id="q", ts=utcnow(), symbol="USO", side="sell", qty=1, type="market",
                                                         broker="paper"), await tb.portfolio(), 68.9)
                assert ok and "reducing" in reason
                await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=-1, direction="short", strength=1.0))
                pf = await tb.portfolio()
                qty = pf.positions[0].qty if pf.positions else 0
                assert qty <= 0, "the flatten leg must always get through"
                orders = await db.orders()
                assert any("flatten" in (o.note or "") and o.status == "filled" for o in orders)
                await tb.stop()
            finally:
                await db.close()
        run(go())

    def test_risk_state_persisted_on_fill(self, tmp_path, settings, ready_briefing):
        """trading-risk-state-not-persisted-until-stop"""
        async def go():
            db = await Database(tmp_path / "p.sqlite").connect()
            try:
                tb = bot_mod.TradingBot(db, settings)
                await tb.start()
                await tb.on_price("price", PricePoint(symbol="USO", ts=utcnow(), close=75.0, source="t"))
                await tb.on_signal("signal", Signal(ts=utcnow(), name="x", value=1, direction="long", strength=1.0))
                raw = await db.get_kv(bot_mod.RISK_STATE_KEY)
                assert raw and json.loads(raw)["peak_equity"]                      # without stop()
                await tb.stop()
            finally:
                await db.close()
        run(go())

    def test_rebuild_broker_applies_config_change(self, tmp_path, settings):
        """trading-broker-config-change-not-applied / api-ui-05"""
        async def go():
            db = await Database(tmp_path / "b.sqlite").connect()
            try:
                tb = bot_mod.TradingBot(db, settings)
                assert tb.broker.name == "paper"
                settings.data["trading"]["broker"] = "alpaca"
                b = await tb.rebuild_broker()
                assert b.name == "alpaca" and tb.broker is b
                settings.data["trading"]["broker"] = "paper"
                assert (await tb.rebuild_broker()).name == "paper"
            finally:
                await db.close()
        run(go())

    def test_ibkr_zero_contract_order_rejected_before_placing(self, settings):
        """trading-ibkr-zero-qty-order"""
        class _IB:
            def placeOrder(self, *a, **k):  # noqa: N802
                raise AssertionError("placeOrder must not be called for a 0-lot order")

        async def go():
            br = IBKRBroker(settings=settings)
            br._connected, br._ib = True, _IB()
            import sys, types
            fake = types.ModuleType("ib_insync")
            fake.LimitOrder = fake.MarketOrder = lambda *a, **k: None
            sys.modules.setdefault("ib_insync", fake)
            with pytest.raises(OrderRejected):
                await br.submit(bot_mod.Order(id="z", ts=utcnow(), symbol="CL=F", side="buy", qty=0.3, type="market", broker="ibkr"))
        run(go())


# ============================================================================ API
def live_path() -> Path:
    from tankerwatch.config import settings as live
    return live.path


@pytest.fixture(scope="module")
def api_client():
    import tankerwatch.db as dbmod
    from fastapi.testclient import TestClient
    from tankerwatch import api as api_mod
    from tankerwatch.config import settings as live
    live.data.setdefault("app", {})["no_scheduler"] = "1"
    live.data["app"]["data_dir"] = str(_TMP / "data")
    live.data["data_mode"] = "simulation"
    live.path = _TMP / "config.yaml"
    dbmod._db = None
    app = api_mod.create_app()
    with TestClient(app) as c:
        yield c
    dbmod._db = None


class TestApi:
    def test_manual_order_goes_through_risk_gate(self, api_client):
        """trading-api-order-bypasses-risk-gate: an over-cap order is refused with 422, not filled."""
        r = api_client.post("/api/trading/order", json={"symbol": "CL=F", "side": "buy", "qty": 500, "type": "market"})
        assert r.status_code == 422 and "R1" in r.text                          # futures: never tradable
        r = api_client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 50_000, "type": "market"})
        assert r.status_code in (422, 503), r.text
        if r.status_code == 422:
            assert "rejected" in r.text or "R1" in r.text or "R5" in r.text or "price" in r.text
        # non-paper broker field is refused by validation
        assert api_client.post("/api/trading/order", json={"symbol": "USO", "side": "buy", "qty": 1, "broker": "alpaca"}).status_code == 422

    def test_unhalt_and_reset_are_distinct(self, api_client):
        r = api_client.post("/api/trading/bot/unhalt")
        assert r.status_code in (200, 503)
        r = api_client.post("/api/trading/bot/reset")
        assert r.status_code in (200, 422, 503)
        assert api_client.post("/api/trading/bot/bogus").status_code == 404

    def test_config_put_whitelists_and_validates(self, api_client):
        """api-ui-02 / api-ui-03 / api-ui-06"""
        before = api_client.get("/api/config").json()["app"]
        r = api_client.put("/api/config", json={"app": {"data_dir": "/tmp/evil", "host": "0.0.0.0", "port": 1, "window_title": "X"}})
        assert r.status_code == 200
        after = api_client.get("/api/config").json()["app"]
        # (save() re-reads file + TW_* env, so compare against the attack values, not the in-memory ``before``)
        assert after["data_dir"] != "/tmp/evil" and after["host"] != "0.0.0.0" and after["port"] != 1
        assert "/tmp/evil" not in live_path().read_text()
        assert after["window_title"] == "X"
        assert r.json()["_meta"]["restarted"] is False                      # UI-only change: connectors untouched
        bad = api_client.put("/api/config", json={"cargo": "not-a-section"})
        assert bad.status_code == 422
        bad = api_client.put("/api/config", json={"data_mode": "bogus"})
        assert bad.status_code == 422
        assert api_client.get("/api/config").json()["data_mode"] == "simulation"   # file intact
        ok = api_client.put("/api/config", json={"ui": {"crt": True}})
        assert ok.status_code == 200 and ok.json()["ui"]["crt"] is True and ok.json()["_meta"]["restarted"] is False

    def test_cross_origin_state_change_is_forbidden(self, api_client):
        """api-ui-04"""
        r = api_client.put("/api/config", json={"ui": {"crt": False}}, headers={"Origin": "https://evil.example"})
        assert r.status_code == 403
        r = api_client.post("/api/trading/bot/stop", headers={"Origin": "null"})
        assert r.status_code == 403
        assert api_client.get("/api/status", headers={"Origin": "https://evil.example"}).status_code == 200   # reads are fine
        assert api_client.put("/api/config", json={"ui": {"crt": False}}, headers={"Origin": "http://testserver"}).status_code == 200
        assert api_client.get("/api/status", headers={"Host": "evil.example"}).status_code == 403             # DNS rebinding

    def test_redaction_everywhere(self):
        """api-ui-01"""
        msg = "GET https://api.eia.gov/v2?api_key=EIA-SUPER-SECRET-123&x=1 failed; url=https://a/b?apikey=AV9876543210"
        red = redact_secrets(msg)
        assert "EIA-SUPER-SECRET-123" not in red and "AV9876543210" not in red and "api_key=***" in red
        from tankerwatch.scheduler import make_log_entry, normalise_log
        assert "SECRET" not in make_log_entry(msg)["msg"]
        assert "SECRET" not in normalise_log({"text": msg})["msg"]


# ============================================================================ ingest
class _Flaky(Connector):
    name = "flaky"
    kind = "prices"
    requires_key = False

    def __init__(self):
        super().__init__()
        self.runs = 0
        self.delays: list[float] = []

    async def run(self):
        self.runs += 1
        if self.runs <= 2:
            raise RuntimeError("boom")                   # two consecutive failures without data
        if self.runs == 3:
            self.status.messages += 100                  # healthy session...
            raise RuntimeError("dropped after streaming")
        self._stop.set()

    async def _set(self, state, detail=""):
        if "retry in" in detail:
            self.delays.append(self.current_backoff)
        return await super()._set(state, detail)


class TestIngest:
    def test_backoff_resets_after_healthy_session(self):
        """sim-perf-04"""
        async def go():
            c = _Flaky()
            c.initial_backoff = 0.01
            c.max_backoff = 1.0
            await c._supervise()
            return c.delays
        delays = run(go())
        assert len(delays) == 3
        assert delays[1] > delays[0]                                         # consecutive failures double
        assert delays[2] == pytest.approx(0.01)                              # reset after a session that delivered data

    def test_opensky_interval_derived_from_budget_and_meter_persists(self, tmp_path):
        """sim-perf-05"""
        assert flights.OPENSKY_ANON_INTERVAL_S == pytest.approx(864.0)
        assert 86400 / flights.OPENSKY_ANON_INTERVAL_S * flights.OPENSKY_CREDITS_PER_CALL <= flights.OPENSKY_ANON_DAILY_CREDITS
        m = flights.RequestMeter(daily_budget=100)
        for _ in range(5):
            m.hit()
        raw = m.dump()
        m2 = flights.RequestMeter(daily_budget=100)
        m2.load(raw)
        assert m2.per_day() == 5 and m2.total == 5

    def test_http_error_messages_carry_no_query_string(self):
        from tankerwatch.ingest import datalastic, prices  # noqa: F401
        import inspect
        assert ".raise_for_status()" not in inspect.getsource(prices.PricesConnector._get_json)
        assert ".raise_for_status()" not in inspect.getsource(datalastic._get)


# ============================================================================ db / simulator perf
class TestPerf:
    def test_prune_removes_intraday_and_keeps_daily(self, tmp_path):
        """sim-perf-01"""
        async def go():
            db = await Database(tmp_path / "pr.sqlite").connect()
            try:
                old = NOW - timedelta(days=30)
                await db.add_prices([PricePoint(symbol="CL=F", ts=old, close=70, source="simulator:1d"),
                                     PricePoint(symbol="CL=F", ts=old + timedelta(minutes=5), close=70.1, source="simulator:tick"),
                                     PricePoint(symbol="CL=F", ts=NOW, close=71, source="simulator:tick")])
                res = await db.prune(keep_days=60, keep_intraday_days=7, keep_history_days=400)
                assert res["prices_intraday"] == 1
                left = await db.prices("CL=F", limit=10)
                assert {p.source for p in left} == {"simulator:1d", "simulator:tick"} and len(left) == 2
                cur = await db.conn.execute("SELECT name FROM sqlite_master WHERE type='index' AND name='ix_region_stats_ts'")
                assert await cur.fetchone() is not None
                cur = await db.conn.execute("PRAGMA synchronous")
                assert (await cur.fetchone())[0] == 1                       # NORMAL
            finally:
                await db.close()
        run(go())

    def test_interrupted_backfill_is_discarded_on_restart(self, tmp_path):
        """sim-perf-02"""
        from tankerwatch.ingest.simulator import BACKFILL_FLAG_KEY, SimulatorConnector

        async def go():
            db = await Database(tmp_path / "bf.sqlite").connect()
            try:
                c = SimulatorConnector(fleet_size=6, aircraft=2, seed=5)
                c.BACKFILL_DAYS = 6
                # simulate a crash: run a backfill, then remove the completion marker but leave the flag + rows
                await c.backfill(db, days=6)
                cur = await db.conn.execute("SELECT COUNT(*) FROM positions")
                n_full = (await cur.fetchone())[0]
                await db.conn.execute("DELETE FROM kv WHERE key='sim:backfilled'")
                await db.set_kv(BACKFILL_FLAG_KEY, "x")
                await db.conn.commit()
                c2 = SimulatorConnector(fleet_size=6, aircraft=2, seed=5)
                c2.BACKFILL_DAYS = 6
                assert await c2.ensure_backfilled(db) is True
                cur = await db.conn.execute("SELECT COUNT(*) FROM positions")
                n_after = (await cur.fetchone())[0]
                assert n_after == n_full, "orphans from the interrupted run must be discarded, not duplicated"
                assert await db.get_kv(BACKFILL_FLAG_KEY) is None and await db.get_kv("sim:backfilled")
            finally:
                await db.close()
        run(go())


# ============================================================================ config
def test_config_validate_shape_and_filter(tmp_path):
    with pytest.raises(ValueError):
        validate_shape({"app": "oops"})
    with pytest.raises(ValueError):
        validate_shape({"nope": {}})
    s = Settings(path=tmp_path / "c.yaml")
    assert s.filter_api_update({"app": {"data_dir": "/x", "window_title": "t"}, "bogus": 1, "ui": {"crt": True}}) == \
        {"app": {"window_title": "t"}, "ui": {"crt": True}}
    s.save({"ui": {"crt": True}})
    with pytest.raises(ValueError):
        s.save({"data_mode": "nonsense"})
    assert "nonsense" not in (tmp_path / "c.yaml").read_text()
    assert config_mod.DEFAULTS["trading"]["autostart_paper"] is True
