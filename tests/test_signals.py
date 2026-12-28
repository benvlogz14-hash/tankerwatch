"""Tests for tankerwatch.analytics.signals and tankerwatch.analytics.jetfuel.

Uses a temp-dir Database (never the real data dir) and asyncio.run (no pytest-asyncio dependency).
"""
from __future__ import annotations

import asyncio
import math
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

_TMP_DATA = tempfile.mkdtemp(prefix="tw-signals-")
os.environ.setdefault("TW_APP__DATA_DIR", _TMP_DATA)
os.environ.setdefault("TW_CONFIG", str(Path(_TMP_DATA) / "config.yaml"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402

from tankerwatch.bus import bus  # noqa: E402
from tankerwatch.db import Database  # noqa: E402
from tankerwatch.models import PricePoint, RegionStats, Signal  # noqa: E402
from tankerwatch.analytics import jetfuel, signals  # noqa: E402

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
EXPORT = "Persian Gulf"
IMPORT = "China"


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------------------------------------------
# synthetic data helpers
# ---------------------------------------------------------------------------------------------------------------
def make_rows(days: int, laden: list[float] | None = None, storage: list[float] | None = None,
              loadings: list[float] | None = None, closes: list[float] | None = None,
              flights: list[int] | None = None, start: datetime = T0):
    """Build region_stats, prices and flight history for `days` consecutive days."""
    laden = laden or [1.0e9] * days
    storage = storage or [1.0e8] * days
    loadings = loadings or [4.0e7] * days
    closes = closes or [70.0] * days
    flights = flights or [9000] * days
    rs, px, fl = [], [], []
    for i in range(days):
        ts = start + timedelta(days=i)
        rs.append(RegionStats(region="GLOBAL", ts=ts, vessels=400, laden_vessels=200, laden_tonnes=laden[i] / 7.33,
                              laden_bbl=laden[i], floating_storage_bbl=storage[i], loadings_bbl_per_day=0.0,
                              discharges_bbl_per_day=0.0, avg_laden_speed_kn=12.0))
        rs.append(RegionStats(region=EXPORT, ts=ts, vessels=60, laden_vessels=30, laden_tonnes=0, laden_bbl=0,
                              floating_storage_bbl=0, loadings_bbl_per_day=loadings[i], discharges_bbl_per_day=0.0))
        rs.append(RegionStats(region=IMPORT, ts=ts, vessels=60, laden_vessels=30, laden_tonnes=0, laden_bbl=0,
                              floating_storage_bbl=0, loadings_bbl_per_day=0.0, discharges_bbl_per_day=3.5e7))
        px.append(PricePoint(symbol="CL=F", ts=ts, close=closes[i], source="test"))
        fl.append((ts, flights[i]))
    return rs, px, fl


async def make_db(tmp_path: Path, rs, px, fl, name: str = "t.sqlite") -> Database:
    db = await Database(tmp_path / name).connect()
    await db.add_region_stats(rs)
    await db.add_prices(px)
    for ts, n in fl:
        await db.record_aircraft_count(ts, n)
    return db


def random_walk(n: int, seed: int, start: float = 70.0, vol: float = 0.015) -> list[float]:
    rng = np.random.default_rng(seed)
    return list(start * np.cumprod(1 + rng.normal(0, vol, n)))


# ---------------------------------------------------------------------------------------------------------------
# jetfuel
# ---------------------------------------------------------------------------------------------------------------
def test_jetfuel_daily_mean_and_zscore():
    hist = []
    for d in range(40):
        for h in (0, 2, 4, 6):  # T0 is 12:00 UTC, so stay inside the same UTC day
            hist.append((T0 + timedelta(days=d, hours=h), 8000 + (d % 3) * 10 + (h // 2)))
    # a spike on the last day
    hist += [(T0 + timedelta(days=40, hours=h), 12000) for h in (0, 2, 4, 6)]
    res = jetfuel.proxy_from_history(hist)
    assert res["days"] == 41
    assert res["value"] == pytest.approx(12000.0)
    assert res["flights"] == 12000
    assert res["zscore"] > 2.5
    assert len(res["history"]) == 41 and isinstance(res["history"][0][0], str)
    # first day mean is the mean of its four samples
    assert res["history"][0][1] == pytest.approx(np.mean([8000, 8001, 8002, 8003]))


def test_jetfuel_empty_and_flat():
    assert jetfuel.proxy_from_history([]) == {"value": 0.0, "zscore": 0.0, "flights": 0, "history": [], "days": 0,
                                              "window_days": 30}
    flat = [(T0 + timedelta(days=d), 5000) for d in range(20)]
    res = jetfuel.proxy_from_history(flat)
    assert res["zscore"] == 0.0 and res["value"] == 5000.0


def test_jetfuel_rolling_zscore_is_trailing_only():
    s = pd.Series(np.arange(50, dtype=float), index=pd.date_range("2026-01-01", periods=50, tz="UTC"))
    z_full = jetfuel.rolling_zscore(s, 30)
    z_cut = jetfuel.rolling_zscore(s.iloc[:35], 30)
    pd.testing.assert_series_equal(z_full.iloc[:35], z_cut)


def test_jet_fuel_proxy_from_db(tmp_path):
    async def go():
        db = await Database(tmp_path / "j.sqlite").connect()
        for d in range(35):
            await db.record_aircraft_count(T0 + timedelta(days=d), 7000 + (200 if d == 34 else 0))
        res = await jetfuel.jet_fuel_proxy(db)
        await db.close()
        return res
    res = run(go())
    assert set(res) >= {"value", "zscore", "flights", "history"}
    assert res["flights"] == 7200 and res["zscore"] > 0


# ---------------------------------------------------------------------------------------------------------------
# signal
# ---------------------------------------------------------------------------------------------------------------
def test_rising_laden_bbl_gives_short_signal(tmp_path):
    days = 70
    laden = [1.0e9] * 60 + [1.0e9 * (1.01 ** k) for k in range(1, 11)]  # +1%/day for the last 10 days
    rs, px, fl = make_rows(days, laden=laden)

    async def go():
        db = await make_db(tmp_path, rs, px, fl)
        received = []
        unsub = bus.subscribe("signal", lambda topic, data: received.append((topic, data)))
        try:
            sig = await signals.compute_signal(db)
            stored = await db.signals(signals.SIGNAL_NAME)
        finally:
            unsub()
            await db.close()
        return sig, stored, received

    sig, stored, received = run(go())
    assert isinstance(sig, Signal)
    assert sig.name == "oil_supply_composite"
    assert sig.direction == "short"
    assert sig.value < -0.25
    assert 0 < sig.strength <= 1
    comp = sig.components["supply_on_water"]
    assert comp["raw"] > 5.0                      # ~7% 7-day change
    assert comp["zscore"] == pytest.approx(3.0)   # clamped
    assert comp["weight"] == pytest.approx(-0.35)
    assert comp["contribution"] == pytest.approx(-1.05)
    for f in signals.FEATURES:
        assert {"raw", "zscore", "weight", "contribution"} <= set(sig.components[f])
    assert "Laden crude at sea rose" in sig.explanation and "bearish" in sig.explanation
    assert 2 <= sig.explanation.count(".") <= 4
    # stored + published
    assert len(stored) == 1 and stored[0].direction == "short"
    assert received and received[0][0] == "signal" and received[0][1].value == pytest.approx(sig.value)


def test_falling_laden_and_storage_drawdown_gives_long():
    days = 70
    laden = [1.0e9] * 60 + [1.0e9 * (0.99 ** k) for k in range(1, 11)]
    storage = [1.0e8] * 60 + [1.0e8 * (0.97 ** k) for k in range(1, 11)]
    rs, px, fl = make_rows(days, laden=laden, storage=storage)
    frame = signals.build_frame(rs, px, fl, export_regions={EXPORT}, import_regions={IMPORT})
    res = signals.signal_from_frame(frame, signals.DEFAULT_WEIGHTS, lookback_days=60)
    assert res["direction"] == "long" and res["value"] > 0.25
    assert "Floating storage fell" in res["explanation"] or "Laden crude at sea fell" in res["explanation"]


def test_sparse_data_is_flat(tmp_path):
    rs, px, fl = make_rows(5)

    async def go():
        db = await make_db(tmp_path, rs, px, fl)
        try:
            return await signals.compute_signal(db)
        finally:
            await db.close()

    sig = run(go())
    assert sig.direction == "flat"
    assert sig.strength == 0.0 and sig.value == 0.0
    assert "nsufficient" in sig.explanation


def test_empty_db_is_flat(tmp_path):
    async def go():
        db = await Database(tmp_path / "e.sqlite").connect()
        try:
            sig = await signals.compute_signal(db)
            bt = await signals.backtest(db, days=30)
            frame = await signals.feature_frame(db, 30)
            return sig, bt, frame
        finally:
            await db.close()

    sig, bt, frame = run(go())
    assert sig.direction == "flat" and sig.strength == 0.0
    assert bt["days"] == 0 and bt["equity_curve"] == [] and bt["sharpe"] == 0.0
    assert list(frame.columns) == list(signals.UNDERLYING) + list(signals.FEATURES) and frame.empty


def test_feature_frame_columns_and_values(tmp_path):
    days = 45
    loadings = [4.0e7] * 35 + [5.0e7] * 10
    closes = [70.0] * 35 + [70.0 * 1.1] * 10
    rs, px, fl = make_rows(days, loadings=loadings, closes=closes)

    async def go():
        db = await make_db(tmp_path, rs, px, fl)
        try:
            return await signals.feature_frame(db, days=days)
        finally:
            await db.close()

    frame = run(go())
    assert isinstance(frame, pd.DataFrame)
    assert len(frame) == days
    assert set(signals.FEATURES) <= set(frame.columns)
    assert frame.index.tz is not None
    assert frame["momentum"].iloc[-1] == pytest.approx(10.0)                 # 10-day return 10%
    assert frame["supply_on_water"].iloc[-1] == pytest.approx(0.0)
    assert frame["loadings"].iloc[-1] > 5.0                                   # 7d mean above 30d mean
    assert frame["loadings_bbl_per_day"].iloc[-1] == pytest.approx(5.0e7)     # only export region counted
    assert frame["discharges_bbl_per_day"].iloc[-1] == pytest.approx(3.5e7)


def test_weights_and_clamp():
    days = 80
    laden = [1.0e9] * 70 + [1.0e9 * (1.05 ** k) for k in range(1, 11)]
    rs, px, fl = make_rows(days, laden=laden)
    frame = signals.build_frame(rs, px, fl)
    only_supply = {f: 0.0 for f in signals.FEATURES} | {"supply_on_water": -1.0}
    res = signals.signal_from_frame(frame, only_supply, lookback_days=60)
    assert res["value"] == pytest.approx(-3.0)                 # clamped z * weight
    assert res["strength"] == 1.0
    assert all(abs(res["components"][f]["zscore"]) <= 3.0 for f in signals.FEATURES)


# ---------------------------------------------------------------------------------------------------------------
# backtest
# ---------------------------------------------------------------------------------------------------------------
def test_backtest_returns_finite_stats(tmp_path):
    days = 120
    rng = np.random.default_rng(3)
    laden = list(1.0e9 * np.cumprod(1 + rng.normal(0, 0.004, days)))
    storage = list(1.0e8 * np.cumprod(1 + rng.normal(0, 0.01, days)))
    loadings = list(4.0e7 * (1 + rng.normal(0, 0.05, days)))
    flights = [int(x) for x in 9000 + rng.normal(0, 150, days)]
    rs, px, fl = make_rows(days, laden=laden, storage=storage, loadings=loadings, closes=random_walk(days, 5),
                           flights=flights)

    async def go():
        db = await make_db(tmp_path, rs, px, fl)
        try:
            return await signals.backtest(db, days=60)
        finally:
            await db.close()

    bt = run(go())
    for key in ("equity_curve", "returns", "sharpe", "max_drawdown", "hit_rate", "trades", "exposure", "params", "days"):
        assert key in bt
    assert bt["days"] == 60 and len(bt["returns"]) == 60 and len(bt["equity_curve"]) == 61
    for k in ("sharpe", "max_drawdown", "hit_rate", "exposure"):
        assert math.isfinite(bt[k]), k
    assert 0.0 <= bt["max_drawdown"] <= 1.0 and 0.0 <= bt["hit_rate"] <= 1.0 and 0.0 <= bt["exposure"] <= 1.0
    assert bt["trades"] >= 1
    assert all(math.isfinite(e[1]) and isinstance(e[0], str) for e in bt["equity_curve"])
    assert bt["params"]["lookback_days"] == 60 and "weights" in bt["params"]
    assert all(abs(p[1]) <= 1.0 for p in bt["positions"])


def test_backtest_never_uses_future_data(tmp_path):
    """DB B == DB A plus 20 later days of a violent laden-bbl surge (which would flip the sign if any
    full-sample statistic leaked). Signals/equity for the shared dates must be identical."""
    base_days = 100
    rng = np.random.default_rng(11)
    laden = list(1.0e9 * np.cumprod(1 - abs(rng.normal(0.002, 0.003, base_days))))   # gentle decline -> long-ish
    storage = list(1.0e8 * np.cumprod(1 + rng.normal(0, 0.01, base_days)))
    closes = random_walk(base_days + 20, 9)
    rs_a, px_a, fl_a = make_rows(base_days, laden=laden, storage=storage, closes=closes[:base_days])
    extra_laden = [laden[-1] * (1.08 ** k) for k in range(1, 21)]                       # +8%/day surge
    rs_b, px_b, fl_b = make_rows(20, laden=extra_laden, storage=[storage[-1]] * 20, closes=closes[base_days:],
                                 start=T0 + timedelta(days=base_days))

    async def go():
        db_a = await make_db(tmp_path, rs_a, px_a, fl_a, "a.sqlite")
        db_b = await make_db(tmp_path, rs_a + rs_b, px_a + px_b, fl_a + fl_b, "b.sqlite")
        try:
            bt_a = await signals.backtest(db_a, days=40)
            bt_b = await signals.backtest(db_b, days=60)
            sig_a = await signals.compute_signal(db_a)
            sig_b = await signals.compute_signal(db_b)
        finally:
            await db_a.close()
            await db_b.close()
        return bt_a, bt_b, sig_a, sig_b

    bt_a, bt_b, sig_a, sig_b = run(go())
    # the surge really does flip the sign once it is in the past...
    assert sig_a.value > 0 and sig_b.direction == "short"
    # ...but it must not alter anything computed for earlier dates
    sig_b_by_date = dict(bt_b["signals"])
    eq_b_by_date = dict(bt_b["equity_curve"])
    assert all(d in sig_b_by_date for d, _ in bt_a["signals"])
    for d, v in bt_a["signals"]:
        assert v == pytest.approx(sig_b_by_date[d], abs=1e-12), d
    for d, e in bt_a["equity_curve"]:
        assert e == pytest.approx(eq_b_by_date[d], rel=1e-12), d
    assert any(abs(v) > 1e-6 for _, v in bt_a["signals"])  # non-trivial comparison


def test_backtest_pure_function_slices_strictly_before_t(monkeypatch):
    days = 80
    rs, px, fl = make_rows(days, closes=random_walk(days, 2))
    frame = signals.build_frame(rs, px, fl)
    seen: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    orig = signals.signal_from_frame

    def spy(hist, *a, **k):
        seen.append(hist.index.max())
        return orig(hist, *a, **k)

    monkeypatch.setattr(signals, "signal_from_frame", spy)
    bt = signals.backtest_frame(frame, signals.DEFAULT_WEIGHTS, lookback_days=60, days=20)
    assert bt["days"] == 20 and len(seen) == 20
    for last_hist, (iso, _) in zip(seen, bt["signals"]):
        assert last_hist < pd.Timestamp(iso)


def test_backtest_costs_and_pnl_arithmetic():
    """Hand-check one step: constant signal weights=0 except momentum, deterministic prices."""
    days = 40
    closes = [70.0] * 30 + [70.0 * 1.02 ** k for k in range(1, 11)]
    rs, px, fl = make_rows(days, closes=closes)
    frame = signals.build_frame(rs, px, fl)
    w = {f: 0.0 for f in signals.FEATURES} | {"momentum": 1.0}
    bt = signals.backtest_frame(frame, w, lookback_days=60, days=5, cost_per_trade=0.0002, starting_cash=1000.0)
    eq = 1000.0
    pos_prev = 0.0
    for (iso, pos), r in zip(bt["positions"], bt["returns"]):
        expected = pos * 0.02 - abs(pos - pos_prev) * 0.0002
        assert r == pytest.approx(expected, abs=1e-12)
        eq *= 1 + r
        pos_prev = pos
    assert bt["equity_curve"][-1][1] == pytest.approx(eq)
    assert bt["positions"][-1][1] > 0  # rising prices -> long momentum


# ---------------------------------------------------------------------------------------------------------------
# replay isolation (builder A): a signal computed during a replay is that replay's row
# ---------------------------------------------------------------------------------------------------------------
def test_signal_computed_in_a_replay_is_invisible_outside_it(tmp_path, monkeypatch):
    from tankerwatch import replay

    class _Replay:
        id = "rp-x"
        status = "running"

    rs, px, fl = make_rows(70)

    async def go():
        db = await make_db(tmp_path, rs, px, fl)
        try:
            monkeypatch.setattr(replay, "_active", _Replay())
            sig = await signals.compute_signal(db, now=T0 + timedelta(days=69))
            inside = await db.signals(signals.SIGNAL_NAME)
            monkeypatch.setattr(replay, "_active", None)
            outside = await db.signals(signals.SIGNAL_NAME)
            cur = await db.conn.execute("SELECT replay_id FROM signals")
            stamps = [r[0] for r in await cur.fetchall()]
            # the region_stats the test seeded are history; the replay's own computed signal is the only replay row
            plain = await signals.compute_signal(db, now=T0 + timedelta(days=69))
            after = await db.signals(signals.SIGNAL_NAME)
        finally:
            await db.close()
        return sig, inside, outside, stamps, plain, after

    sig, inside, outside, stamps, plain, after = run(go())
    assert sig is not None and len(inside) == 1 and inside[0].ts == sig.ts
    assert outside == [] and stamps == ["rp-x"]
    assert len(after) == 1 and after[0].value == plain.value        # the live row, computed from the same history
