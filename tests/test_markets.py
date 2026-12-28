import asyncio
import math
from datetime import timedelta

import pytest

from tankerwatch.analytics import markets as mk
from tankerwatch.bus import bus
from tankerwatch.config import settings
from tankerwatch.db import Database
from tankerwatch.models import PricePoint, Signal, utcnow


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "path", tmp_path / "config.yaml")
    old = settings.data
    settings.data = {**old, "data_mode": "simulation",
                     "connectors": {**old["connectors"], "prices": {"symbols": ["CL=F", "XOM", "FRO"]}}}
    yield
    settings.data = old


def with_db(tmp_path, fn):
    async def go():
        db = await Database(tmp_path / "t.sqlite").connect()
        try:
            return await fn(db)
        finally:
            await db.close()
    return asyncio.run(go())


def row(ts, c, source, o=None, h=None, low=None, v=None):
    return {"ts": ts, "open": o, "high": h, "low": low, "close": c, "volume": v, "source": source}


def test_normalize_symbols():
    assert mk.normalize_symbols([" xom", "XOM", "cl=f", "BRK.B", "^gspc"]) == ["XOM", "CL=F", "BRK.B", "^GSPC"]
    for bad in (["A B"], ["../x"], [], ["<b>"], [f"T{i}" for i in range(41)]):
        with pytest.raises(ValueError):
            mk.normalize_symbols(bad)


def test_default_watchlist_is_the_spec_list():
    from tankerwatch.config import DEFAULTS
    assert DEFAULTS["connectors"]["prices"]["symbols"] == mk.DEFAULT_WATCHLIST
    assert len(mk.DEFAULT_WATCHLIST) == 20


def test_set_watchlist_persists():
    assert mk.set_watchlist(["fro", "uso"]) == ["FRO", "USO"]
    settings.reload()
    assert mk.watchlist() == ["FRO", "USO"]


def test_daily_and_intraday_rows_do_not_mix():
    d = "2026-12-22T"
    rows = [row(d + "14:30:00+00:00", 10, "yahoo:1d", 9, 12, 8, 1000),
            row(d + "14:30:01+00:00", 9.5, "yahoo:5m", 9, 9.6, 8.9, 10),
            row(d + "14:35:00+00:00", 11, "yahoo:5m", 9.5, 13, 9.4, 20)]
    intra = mk.build_bars(rows, 300)
    assert [b["v"] for b in intra] == [10, 20]
    (day,) = mk.build_bars(rows, 86400)
    assert (day["o"], day["h"], day["l"], day["c"], day["v"]) == (9, 13, 8, 11, 1000)  # newest day follows intraday
    later = rows + [row("2026-12-23T14:30:00+00:00", 12, "yahoo:1d", 11, 12, 11, 5)]
    assert mk.build_bars(later, 86400)[0]["c"] == 10  # a finished day keeps its official close


def test_untagged_rows_are_classified_by_count():
    rows = [row("2026-12-21T20:00:00+00:00", 10, "eia"), row("2026-12-22T15:00:00+00:00", 11, "x"),
            row("2026-12-22T15:05:00+00:00", 12, "x")]
    assert [b["c"] for b in mk.build_bars(rows, 300)] == [11, 12]
    assert [b["c"] for b in mk.build_bars(rows, 86400)] == [10, 12]


def test_untagged_midnight_ohlc_is_daily_and_ticks_are_not():
    d = "2026-12-22T"
    rows = [row(d + "00:00:00+00:00", 11, "simulator", 10, 20, 5), row(d + "00:00:30+00:00", 10.1, "simulator"),
            row(d + "00:01:00+00:00", 10.2, "simulator:tick")]
    (first,) = mk.build_bars(rows, 300)
    assert (first["h"], first["l"], first["c"]) == (10.2, 10.1, 10.2)
    (day,) = mk.build_bars([rows[0]], 86400)
    assert (day["h"], day["l"]) == (20, 5)
    assert mk.build_bars(rows[2:], 300) and not mk.build_bars(rows[:1], 300)  # a lone tick is not a daily bar
    assert [mk.bar_seconds(s) for s in ("a:1d", "a:5m", "a:tick", "a", None)] == [86400, 300, 0, None, None]


def test_live_mode_never_shows_simulated_prices(tmp_path):
    async def go(db):
        now = utcnow()
        await db.add_prices([PricePoint(symbol="XOM", ts=now - timedelta(hours=1), close=5, source="simulator")])
        settings.data["data_mode"] = "live"
        assert (await mk.price_range(db, "XOM", "1d"))["bars"] == []
        assert (await mk.quotes(db, ["XOM"]))[0]["last"] is None
        assert await mk.ensure_simulated(db) == []
        settings.data["data_mode"] = "hybrid"
        assert len(await mk.daily_closes(db, "XOM", 5)) == 1
        await db.add_prices([PricePoint(symbol="XOM", ts=now, close=112, source="yahoo:1d")])
        assert [c for _, c in await mk.daily_closes(db, "XOM", 5)] == [112]
    with_db(tmp_path, go)


def test_simulated_watchlist_every_range(tmp_path, monkeypatch):
    # with the fleet simulator switched off nobody else prices CL=F, so the Markets module fills it in too
    monkeypatch.setitem(settings.data["connectors"], "simulator", {**settings.data["connectors"]["simulator"], "enabled": False})

    async def go(db):
        assert set(await mk.ensure_simulated(db)) == {"CL=F", "XOM", "FRO"}
        assert await mk.ensure_simulated(db) == []  # only fills gaps
        for symbol in ("CL=F", "XOM"):
            for r, lo in (("1d", 1), ("1w", 78), ("1m", 18), ("3m", 60), ("1y", 240)):
                out = await mk.price_range(db, symbol, r)
                bars = out["bars"]
                assert len(bars) >= lo, (symbol, r, len(bars))
                assert [b["t"] for b in bars] == sorted({b["t"] for b in bars})
                assert all(b["l"] <= min(b["o"], b["c"]) <= max(b["o"], b["c"]) <= b["h"] for b in bars)
                assert bars[-1]["t"] <= utcnow().timestamp() * 1000
        q = {x["symbol"]: x for x in await mk.quotes(db)}
        assert q["XOM"]["change_pct"] is not None and len(q["XOM"]["spark"]) > 15
        with pytest.raises(ValueError):
            await mk.price_range(db, "XOM", "5y")
    with_db(tmp_path, go)


def test_simulated_equity_tracks_oil():
    now = utcnow()
    oil = {(now - timedelta(days=300 - i)).date().isoformat(): 0.02 * math.sin(i * 1.7) for i in range(300)}
    bars = [b for b in mk.synth_bars("USO", oil, now, 0) if b.source == "sim:1d"]
    rets = [math.log(b.close / a.close) for a, b in zip(bars, bars[1:])]
    want = [0.97 * oil[b.ts.date().isoformat()] for b in bars[1:]]
    assert sum(abs(a - b) for a, b in list(zip(rets, want))[:-1]) / len(rets) < 0.003


def test_signal_bands(tmp_path):
    async def go(db):
        t0 = utcnow() - timedelta(days=10)
        for day, direction in ((-3, "long"), (2, "long"), (4, "flat"), (5, "short"), (6, "short")):
            await db.add_signal(Signal(ts=t0 + timedelta(days=day), name="composite", value=0, direction=direction))
        ms = lambda d: int((t0 + timedelta(days=d)).timestamp() * 1000)  # noqa: E731
        assert await mk.signal_bands(db, ms(0), ms(8)) == [
            {"start": ms(0), "end": ms(4), "direction": "long"}, {"start": ms(5), "end": ms(8), "direction": "short"}]
    with_db(tmp_path, go)


def test_sim_feed_moves_equities_with_oil(tmp_path):
    async def go(db):
        feed = mk.SimEquityFeed(db)
        await feed.start()
        seen = []
        off = bus.subscribe("price", lambda t, p: seen.append(p))
        try:
            now = utcnow()
            for px in (70.0, 77.0):
                await bus.publish("price", PricePoint(symbol="CL=F", ts=now, close=px, source="simulator"))
            for source in ("yahoo:5m", "simulator:1d"):  # neither is a simulated tick
                await bus.publish("price", PricePoint(symbol="CL=F", ts=now, close=99, source=source))
        finally:
            off()
            await feed.stop()
        assert {p.symbol for p in seen if p.symbol != "CL=F"} == {"XOM", "FRO"}
        xom = next(p for p in seen if p.symbol == "XOM")
        assert xom.close / xom.open == pytest.approx(1.1 ** 0.45, rel=0.01)
        assert (await db.latest_price("XOM")).close == pytest.approx(xom.close)
    with_db(tmp_path, go)


def test_replay_clock_has_no_five_minute_grace(tmp_path):
    """Outside a replay a bar up to 5 min ahead of the clock is feed slack; inside one (clock behind real time) nothing
    after the clock is read: quotes, price_range, daily_closes and the signal name (docs/REPLAY.md, "Leak check")."""
    from tankerwatch.models import set_clock_offset

    async def go(db):
        clock = utcnow().replace(microsecond=0) - timedelta(days=5)
        rows = [PricePoint(symbol="CL=F", ts=clock - timedelta(minutes=10), close=70.0, source="sim:5m"),
                PricePoint(symbol="CL=F", ts=clock, close=71.0, source="sim:5m"),
                PricePoint(symbol="CL=F", ts=clock + timedelta(minutes=2), close=99.0, source="sim:5m")]
        for back in range(1, 15):
            rows.append(PricePoint(symbol="CL=F", ts=(clock - timedelta(days=back)).replace(hour=0, minute=0, second=0), close=60.0 + back,
                                   open=60.0, high=61.0, low=59.0, source="sim:1d"))
        await db.add_prices(rows)
        await db.add_signal(Signal(ts=clock - timedelta(hours=1), name="old", value=1.0, direction="long"))
        await db.add_signal(Signal(ts=clock + timedelta(minutes=1), name="future", value=1.0, direction="short"))
        try:
            set_clock_offset(clock - utcnow())
            assert mk._upto() <= utcnow()
            q = (await mk.quotes(db, ["CL=F"]))[0]
            assert q["last"] == 71.0 and q["ts"] <= clock.isoformat()
            assert (await mk.daily_closes(db, "CL=F", 45))[-1][1] == 71.0
            for rng in mk.RANGES:
                bars = (await mk.price_range(db, "CL=F", rng))["bars"]
                assert bars and bars[-1]["t"] <= clock.timestamp() * 1000, rng
                assert all(b["c"] != 99.0 for b in bars), rng
            assert await mk.latest_signal_name(db) == "old"
        finally:
            set_clock_offset(None)


def test_simulator_owns_its_symbols_and_synth_daily_bars_end_their_day(tmp_path):
    """PR #20 finding 4 (HANDOFF-C): with the fleet simulator enabled the Markets module writes no second, made-up
    series for CL=F/BZ=F/USO/BNO (neither at fill-in nor off WTI ticks), removes an older shadow series once, and
    stamps its own synthetic daily bars at 23:59:59 of their day."""
    settings.data["connectors"] = {**settings.data["connectors"], "prices": {"symbols": ["CL=F", "USO", "XOM"]}}
    assert mk.simulator_symbols() >= {"CL=F", "USO", "BNO", "BZ=F"}
    now = utcnow()
    oil = {(now - timedelta(days=40 - i)).date().isoformat(): 0.01 for i in range(40)}
    daily = [b for b in mk.synth_bars("XOM", oil, now, 2) if b.source == "sim:1d"]
    assert daily and all((b.ts.hour, b.ts.minute, b.ts.second) == (23, 59, 59) for b in daily)

    async def go(db):
        mk._shadow_series_removed = False
        stale = now - timedelta(days=3)
        await db.add_prices([PricePoint(symbol="USO", ts=stale, close=70.0, source="sim:1d"),
                             PricePoint(symbol="USO", ts=stale + timedelta(hours=1), close=70.5, source="sim:5m"),
                             PricePoint(symbol="USO", ts=stale + timedelta(hours=2), close=71.0, source="simulator:1d")])
        assert set(await mk.ensure_simulated(db)) == {"XOM"}            # USO and CL=F are the simulator's
        left = await db.prices("USO")
        assert [p.source for p in left] == ["simulator:1d"]              # the shadow series is gone, the simulator's row stays
        feed = mk.SimEquityFeed(db)
        await feed.start()
        seen = []
        off = bus.subscribe("price", lambda t, p: seen.append(p))
        try:
            for px in (70.0, 77.0):
                await bus.publish("price", PricePoint(symbol="CL=F", ts=now, close=px, source="simulator"))
        finally:
            off()
            await feed.stop()
        assert {p.symbol for p in seen if p.symbol != "CL=F"} == {"XOM"}  # no beta-derived USO bar
        assert [p.source for p in await db.prices("USO")] == ["simulator:1d"]
    with_db(tmp_path, go)
