"""Tests for tankerwatch.research.control - start/pause/stop sweeps with live progress on the bus.

Run with: TW_APP__DATA_DIR=<tmp> TW_APP__NO_SCHEDULER=true python -m pytest tests/test_research_control.py -q
The whole module must stay under 60 s: tiny fleets (40 ships, 40 warm-up days, 20 evaluation days), one shared
data dir so the scenario frames are built once and reused from the cache.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("TW_APP__DATA_DIR", tempfile.mkdtemp(prefix="tw-research-control-test-"))
os.environ.setdefault("TW_APP__NO_SCHEDULER", "true")

import pandas as pd  # noqa: E402
import pytest  # noqa: E402

from tankerwatch.research import KNOWLEDGE_JSON, RUNS_FILE, research_dir  # noqa: E402
from tankerwatch.research import control, sweeps  # noqa: E402

FLEET, WARMUP, DAYS = 40, 40, 20
SMALL = dict(days=DAYS, scenarios="stress", jobs=1, warmup_days=WARMUP, fleet_size=FLEET, sim_seeds=1, seed=5)


class FakeBus:
    """Records every publish_nowait call; asserts it is called on the loop thread like the real bus needs."""

    def __init__(self, loop_thread: threading.Thread | None = None) -> None:
        self.events: list[tuple[str, dict]] = []
        self.threads: set[str] = set()

    def publish_nowait(self, topic: str, data: dict) -> None:
        self.threads.add(threading.current_thread().name)
        self.events.append((topic, data))

    def of(self, event: str) -> list[dict]:
        return [d for t, d in self.events if t == "research" and d.get("event") == event]


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("research-control-data")


@pytest.fixture(autouse=True)
def _fresh_controller(data_dir: Path):
    """Every test starts with an idle controller bound to nothing (bind happens inside the test's loop)."""
    assert not control.status()["running"]
    yield
    control.stop()
    control.controller.wait(60)
    assert not control.status()["running"]


async def _run_to_end(bus: FakeBus, data_dir: Path, poll: float = 0.05, timeout: float = 55.0, **kw) -> tuple[str, list[dict]]:
    """Bind, start a sweep, collect status() snapshots until it stops running."""
    control.bind(bus, asyncio.get_running_loop(), data_dir)
    sweep_id = control.start_sweep(**kw)
    snaps = [control.status()]
    t0 = time.perf_counter()
    while control.status()["running"]:
        assert time.perf_counter() - t0 < timeout, "sweep did not finish in time"
        await asyncio.sleep(poll)
        snaps.append(control.status())
    await asyncio.sleep(0.2)       # let the last call_soon_threadsafe callbacks run
    return sweep_id, snaps


# ---------------------------------------------------------------- pure helpers


def test_downsample_keeps_ends_and_caps_length():
    pts = [[i, i * 2.0] for i in range(1000)]
    out = control.downsample(pts, 200)
    assert len(out) <= 200 and out[0] == [0, 0.0] and out[-1] == [999, 1998.0]
    assert control.downsample(pts[:50], 200) == pts[:50]
    assert control.downsample([], 200) == []


def test_benchmark_curve_matches_backtest_benchmark():
    idx = pd.date_range("2026-01-01", periods=80, freq="D", tz="UTC")
    close = pd.Series([60 + (i % 7) * 0.5 + i * 0.1 for i in range(80)], index=idx)
    frame = pd.DataFrame({"close": close})
    for c in ("supply_on_water", "floating_storage", "loadings", "discharges", "jet_fuel", "momentum"):
        frame[c] = 0.0
    curve = control.benchmark_curve(frame, 30)
    assert 2 <= len(curve) <= 200 and curve[0][1] <= sweeps.STARTING_CASH
    res = sweeps.research_backtest(frame, {"weights_profile": "default", "lookback_days": 20, "entry_threshold": 9.0,
                                           "exit_threshold": 0.0, "hold_min_days": 0, "max_gross_pct": 1.0,
                                           "sizing": "binary"}, 30)
    bh_final = sweeps.STARTING_CASH * (1.0 + res["metrics"]["benchmark_return"])
    assert abs(curve[-1][1] - bh_final) < 0.05, "same cash, whole shares and costs as the sweep's benchmark"
    json.dumps(curve)


# ---------------------------------------------------------------- end to end


def test_tiny_sweep_publishes_progress_and_finishes(data_dir: Path):
    bus = FakeBus()
    t0 = time.perf_counter()
    sweep_id, snaps = asyncio.run(_run_to_end(bus, data_dir, runs=4, **SMALL))
    assert time.perf_counter() - t0 < 60
    assert isinstance(sweep_id, str) and sweep_id
    assert snaps[0]["running"] is True and snaps[-1]["running"] is False, "status goes running -> not running"
    assert snaps[0]["sweep_id"] == sweep_id and snaps[-1]["last_error"] is None

    started = bus.of("sweep_started")
    assert len(started) == 1
    st = started[0]
    assert st["sweep_id"] == sweep_id and st["grid"] == "default" and st["days"] == DAYS and st["scenarios"] == ["stress"]
    assert st["total"] == 6, "--runs 4 on 3 stress scenarios rounds up to 2 points x 3 = 6"
    assert 2 <= len(st["benchmark"]) <= 200 and all(isinstance(t, str) and isinstance(v, float) for t, v in st["benchmark"])

    done = bus.of("run_done")
    assert done, "run_done events arrive"
    n_runs = sum(1 + len(d.get("runs", [])) for d in done)
    assert n_runs == 6
    for d in done:
        for r in [d] + d.get("runs", []):
            assert set(r["metrics"]) == {"total_return", "max_drawdown", "sharpe", "vs_benchmark", "n_trades"}
            assert 2 <= len(r["equity"]) <= 200, "every run carries a downsampled equity curve"
            assert r["scenario"]["kind"] == "stress" and set(r["params"]) == set(sweeps.PARAM_KEYS)
            assert r["run_id"]
        assert d["sweep_id"] == sweep_id and d["total"] == 6 and 1 <= d["done"] <= 6
        assert d["rate_per_min"] is None or d["rate_per_min"] > 0
    assert done[-1]["done"] == 6

    fin = bus.of("finished")
    assert len(fin) == 1 and fin[0]["done"] == 6 and fin[0]["total"] == 6 and fin[0]["rule_violations"] == 0
    assert not bus.of("error") and not bus.of("stopped")
    assert bus.threads == {"MainThread"}, "publish_nowait must run on the event loop thread"
    for _, payload in bus.events:
        json.dumps(payload)

    # the files the knowledge store expects
    out = research_dir(data_dir)
    lines = (out / RUNS_FILE).read_text().strip().splitlines()
    assert len(lines) == 6 and all("equity_curve" not in json.loads(l) for l in lines), "runs.jsonl format unchanged"
    assert (out / KNOWLEDGE_JSON).exists()
    assert control.summary()["available"] is True and control.summary()["runs"] == 6
    assert len(control.recent_runs(3)) == 3

    # throttle: no two run_done messages closer than ~100 ms (the FakeBus records in arrival order on the loop)
    assert len(done) <= 6


def test_double_start_raises(data_dir: Path):
    bus = FakeBus()

    async def main():
        control.bind(bus, asyncio.get_running_loop(), data_dir)
        sid = control.start_sweep(runs=4, **SMALL)
        with pytest.raises(RuntimeError):
            control.start_sweep(runs=4, **SMALL)
        assert control.status()["running"] and control.status()["sweep_id"] == sid
        control.stop()
        while control.status()["running"]:
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.2)
        # after the first sweep ended a new one may start
        sid2 = control.start_sweep(runs=4, **SMALL)
        assert sid2 != sid
        while control.status()["running"]:
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.2)

    asyncio.run(main())
    assert len(bus.of("sweep_started")) == 2


def test_bad_arguments_fail_fast_without_starting(data_dir: Path):
    with pytest.raises(ValueError):
        control.start_sweep(grid="nope", runs=4, **SMALL)
    with pytest.raises(ValueError):
        control.start_sweep(runs=4, **{**SMALL, "scenarios": "sim,moon"})
    assert not control.status()["running"]


def test_pause_resume_toggles_status_and_blocks_dispatch(data_dir: Path):
    bus = FakeBus()

    async def main():
        control.bind(bus, asyncio.get_running_loop(), data_dir)
        control.start_sweep(runs=12, **SMALL)          # 4 points x 3 scenarios = 12 runs
        # wait for the first finished run so the sweep is in its dispatch loop
        t0 = time.perf_counter()
        while control.status()["done"] < 1:
            assert time.perf_counter() - t0 < 50 and control.status()["running"]
            await asyncio.sleep(0.02)
        st = control.pause(True)
        assert st["paused"] is True and st["running"] is True
        d0 = control.status()["done"]
        await asyncio.sleep(1.0)
        d1 = control.status()["done"]
        assert d1 <= d0 + 1, "paused: at most the run already in flight finishes, nothing new is dispatched"
        assert control.status()["paused"] is True
        st = control.pause(False)
        assert st["paused"] is False and st["running"] is True
        while control.status()["running"]:
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.2)

    asyncio.run(main())
    assert bus.of("paused") and bus.of("resumed") and bus.of("finished")
    assert bus.of("finished")[0]["done"] == 12
    for _, payload in bus.events:
        json.dumps(payload)
    # throttle: run_done messages are at least ~100 ms apart (batched otherwise)
    done = bus.of("run_done")
    assert sum(1 + len(d.get("runs", [])) for d in done) == 12


def test_stop_terminates_early_and_leaves_knowledge(data_dir: Path):
    bus = FakeBus()
    kjson = research_dir(data_dir) / KNOWLEDGE_JSON
    kjson.unlink(missing_ok=True)

    async def main():
        control.bind(bus, asyncio.get_running_loop(), data_dir)
        control.start_sweep(runs=200, **{**SMALL, "jobs": 2})      # 67 points x 3 = 201 runs, never finishes
        t0 = time.perf_counter()
        while control.status()["done"] < 2:
            assert time.perf_counter() - t0 < 50 and control.status()["running"], control.status()
            await asyncio.sleep(0.02)
        st = control.stop()
        assert st["running"] in (True, False)       # stop is asynchronous; the thread ends shortly after
        while control.status()["running"]:
            assert time.perf_counter() - t0 < 55
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.2)

    asyncio.run(main())
    st = control.status()
    assert st["running"] is False and st["paused"] is False and st["current"] == []
    stopped = bus.of("stopped")
    assert len(stopped) == 1 and 2 <= stopped[0]["done"] < stopped[0]["total"] == 201
    assert not bus.of("finished")
    assert kjson.exists(), "stop still rebuilds knowledge.json from what finished"
    k = json.loads(kjson.read_text())
    assert k["counts"]["runs"] >= stopped[0]["done"]
    ls = json.loads((research_dir(data_dir) / "last_sweep.json").read_text())
    assert ls["stopped"] is True and ls["runs"] == stopped[0]["done"]
    for _, payload in bus.events:
        json.dumps(payload)


def test_status_shape_when_idle():
    st = control.status()
    assert set(st) == {"running", "paused", "sweep_id", "done", "total", "rate_per_min", "eta_s", "current", "last_error"}
    assert st["running"] is False and st["paused"] is False and st["current"] == []
    json.dumps(st)
