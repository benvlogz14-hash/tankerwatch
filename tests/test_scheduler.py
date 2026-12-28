"""Scheduler glue for the first build: optional SimEquityFeed lifecycle and paper-bot autostart (SPEC Paper Desk)."""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import types
from pathlib import Path

os.environ.setdefault("TW_APP__DATA_DIR", tempfile.mkdtemp(prefix="tw-sched-test-"))

import pytest  # noqa: E402

from tankerwatch.config import settings  # noqa: E402
from tankerwatch.scheduler import Scheduler  # noqa: E402

MARKETS = "tankerwatch.analytics.markets"


def run(coro):
    return asyncio.run(coro)


class FakeFeed:
    instances: list["FakeFeed"] = []

    def __init__(self, db):
        self.db = db
        self.started = False
        self.stopped = False
        FakeFeed.instances.append(self)

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True


class FakeBot:
    def __init__(self, fail: bool = False):
        self.running = False
        self.starts = 0
        self.fail = fail

    async def start(self):
        self.starts += 1
        if self.fail:
            raise RuntimeError("broker down")
        self.running = True

    async def stop(self):
        self.running = False


@pytest.fixture
def sim_settings(monkeypatch):
    monkeypatch.setitem(settings.data, "data_mode", "simulation")
    trading = dict(settings.data.get("trading", {}))
    trading.pop("autostart_paper", None)
    trading["broker"] = "paper"
    monkeypatch.setitem(settings.data, "trading", trading)
    return trading


@pytest.fixture
def fake_markets(monkeypatch):
    FakeFeed.instances = []
    mod = types.ModuleType(MARKETS)
    mod.SimEquityFeed = FakeFeed
    monkeypatch.setitem(sys.modules, MARKETS, mod)
    return mod


# ---------------------------------------------------------------- SimEquityFeed


def test_sim_feed_is_skipped_when_markets_module_is_absent(sim_settings, monkeypatch):
    monkeypatch.setitem(sys.modules, MARKETS, None)  # import -> ImportError
    s = Scheduler(db=object())
    run(s._start_sim_feed())
    assert s.sim_feed is None and s.summary()["sim_feed"] is False


def test_sim_feed_starts_and_stops_in_simulation(sim_settings, fake_markets):
    db = object()
    s = Scheduler(db=db)
    run(s._start_sim_feed())
    assert isinstance(s.sim_feed, FakeFeed) and s.sim_feed.started and s.sim_feed.db is db
    feed = s.sim_feed
    run(s._stop_sim_feed())
    assert feed.stopped and s.sim_feed is None
    run(s._stop_sim_feed())  # idempotent


def test_sim_feed_not_started_outside_simulation(sim_settings, fake_markets, monkeypatch):
    for mode in ("live", "hybrid"):
        monkeypatch.setitem(settings.data, "data_mode", mode)
        s = Scheduler(db=object())
        run(s._start_sim_feed())
        assert s.sim_feed is None and not FakeFeed.instances


def test_sim_feed_start_failure_does_not_raise(sim_settings, fake_markets):
    async def boom(self):
        raise RuntimeError("no watchlist")
    fake_markets.SimEquityFeed = type("BoomFeed", (FakeFeed,), {"start": boom})  # subclass: keep FakeFeed intact for other tests
    s = Scheduler(db=object())
    run(s._start_sim_feed())
    assert s.sim_feed is None


def test_spawned_sim_feed_runs_in_background_and_is_cancelled_on_stop(sim_settings, fake_markets):
    async def main():
        s = Scheduler(db=object())
        s._spawn_sim_feed()
        assert s._sim_feed_task is not None
        await asyncio.sleep(0.01)
        assert s.sim_feed is not None and s.sim_feed.started
        await s._stop_sim_feed()
        assert s.sim_feed is None and s._sim_feed_task is None and FakeFeed.instances[0].stopped
    run(main())


# ---------------------------------------------------------------- paper autostart


def test_autostart_paper_defaults_true_in_simulation_with_paper_broker(sim_settings):
    s = Scheduler(db=object())
    assert "autostart_paper" not in settings.data["trading"]  # missing => treated as true
    assert s.paper_autostart_wanted() is True
    assert s.summary()["paper_autostart"] is True


@pytest.mark.parametrize("override", [{"broker": "alpaca"}, {"autostart_paper": False}, {"autostart_paper": "no"}])
def test_autostart_paper_disabled_by_config(sim_settings, override):
    settings.data["trading"].update(override)
    s = Scheduler(db=object())
    s.bot = FakeBot()
    assert s.paper_autostart_wanted() is False
    assert run(s._autostart_bot()) is False and s.bot.starts == 0


def test_autostart_paper_off_in_live_and_hybrid(sim_settings, monkeypatch):
    for mode in ("live", "hybrid"):
        monkeypatch.setitem(settings.data, "data_mode", mode)
        s = Scheduler(db=object()); s.bot = FakeBot()
        assert s.paper_autostart_wanted() is False and run(s._autostart_bot()) is False and s.bot.starts == 0


def test_autostart_paper_starts_bot_once(sim_settings):
    s = Scheduler(db=object())
    s.bot = FakeBot()
    assert run(s._autostart_bot()) is True and s.bot.running and s.bot.starts == 1
    assert any("auto-started (trading.autostart_paper)" in e["msg"] for e in s.logs)
    assert run(s._autostart_bot()) is False and s.bot.starts == 1        # already running: idempotent


def test_autostart_paper_without_bot_or_with_failing_broker(sim_settings):
    s = Scheduler(db=object())
    assert run(s._autostart_bot()) is False  # no bot module
    s.bot = FakeBot(fail=True)
    assert run(s._autostart_bot()) is False and s.bot.starts == 1 and not s.bot.running
    assert not any("auto-started" in e["msg"] for e in s.logs)


def test_computed_signal_does_not_start_bot(sim_settings, monkeypatch):
    """Autostart lives in Scheduler.start() only: a computed signal never starts (or restarts) the bot,
    so a manual Stop sticks."""
    sig_mod = types.ModuleType("tankerwatch.analytics.signals")

    async def compute_signal(db):
        return {"direction": "long"}
    sig_mod.compute_signal = compute_signal
    monkeypatch.setitem(sys.modules, "tankerwatch.analytics.signals", sig_mod)
    s = Scheduler(db=object())
    s.bot = FakeBot()
    assert run(s.recompute_signal()) == {"direction": "long"} and s.bot.starts == 0 and not s.bot.running


def test_legacy_trading_autostart_flag(sim_settings):
    """trading.autostart (boot-time start for any broker) keeps its default of False and shares the one
    implementation with autostart_paper."""
    assert settings.get("trading.autostart", False) is False
    settings.data["trading"].update({"broker": "alpaca", "autostart": True})
    s = Scheduler(db=object()); s.bot = FakeBot()
    assert s.paper_autostart_wanted() is False
    assert run(s._autostart_bot()) is True and s.bot.starts == 1
    assert any("auto-started (trading.autostart)" in e["msg"] for e in s.logs)


def test_api_does_not_start_the_bot_itself():
    """Single owner: api.py has no autostart code of its own (it used to duplicate the scheduler's)."""
    from tankerwatch import api as api_mod
    src = Path(api_mod.__file__).read_text()
    assert "autostart" not in src and "_autostart_paper" not in src


def test_analytics_timers_stand_down_while_a_replay_runs(monkeypatch):
    """Donald's finding 14: the bot's signal must come only from the replay's hold-point recompute, never from the
    real-time timers, or two replays over the same data differ."""
    from tankerwatch import replay, scheduler as sched_mod
    assert sched_mod.Scheduler._replay_owns_analytics() is False
    monkeypatch.setattr(replay, "active", lambda: object())
    assert sched_mod.Scheduler._replay_owns_analytics() is True


def test_equity_timer_stands_down_while_a_replay_runs(monkeypatch):
    """A replay book is snapshotted at every replayed bar by the broker; the real-time equity timer must not add
    points in between, or two identical replays get different curves."""
    import asyncio
    from tankerwatch import replay, scheduler as sched_mod
    calls = []
    sched = sched_mod.Scheduler.__new__(sched_mod.Scheduler)
    ticks = iter([None, None])

    async def fake_sleep(_):
        try:
            next(ticks)
        except StopIteration:
            raise asyncio.CancelledError

    async def fake_snapshot():
        calls.append(1)
    sched._sleep = fake_sleep  # type: ignore[method-assign]
    sched.snapshot_equity = fake_snapshot  # type: ignore[method-assign]
    sched.interval = lambda name: 0  # type: ignore[method-assign]
    monkeypatch.setattr(replay, "active", lambda: object())
    try:
        asyncio.run(sched._job_equity())
    except asyncio.CancelledError:
        pass
    assert calls == []
    monkeypatch.setattr(replay, "active", lambda: None)
    ticks = iter([None])
    try:
        asyncio.run(sched._job_equity())
    except asyncio.CancelledError:
        pass
    assert calls == [1]


def test_replay_takeover_flushes_cargo_and_waits_for_the_running_job(monkeypatch):
    """Donald's finding 16: when a replay takes the clock, buffered live cargo estimates are flushed as history
    first and a region/signal/equity write already in flight finishes before the replay registers."""
    import asyncio
    from tankerwatch import scheduler as sched_mod
    events = []

    class Engine:
        async def flush(self):
            events.append("flush")
            return 3

    async def go():
        sched = sched_mod.Scheduler.__new__(sched_mod.Scheduler)
        sched.cargo_engine = Engine()
        lock = sched._analytics_lock
        await lock.acquire()                 # a job mid-write

        async def takeover():
            async with sched.replay_takeover():
                events.append("took clock")
        t = asyncio.create_task(takeover())
        await asyncio.sleep(0.05)
        assert events == ["flush"]          # flushed, then waiting for the job
        events.append("job done")
        lock.release()
        await asyncio.wait_for(t, 2)
    asyncio.run(go())
    assert events == ["flush", "job done", "took clock"]


def test_region_rows_are_stamped_at_sim_time_while_the_simulator_is_paused():
    """Donald's 17: paused, utcnow() jitters by ms; region rows must refresh one instant, not pile up."""
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from tankerwatch import scheduler as sched_mod
    sched = sched_mod.Scheduler.__new__(sched_mod.Scheduler)
    t = datetime(2026, 12, 13, 12, tzinfo=timezone.utc)
    sched.simulator = SimpleNamespace(paused=True, sim_time=t)
    assert sched._paused_sim_time() == t
    sched.simulator = SimpleNamespace(paused=False, sim_time=t)
    assert sched._paused_sim_time() is None
    sched.simulator = None
    sched.connectors = {}
    assert sched._paused_sim_time() is None
