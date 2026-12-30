"""Tests for tankerwatch.research - scenarios, the Addendum-3-constrained backtest, sweeps, knowledge files, CLI.

Run with: TW_APP__DATA_DIR=<tmp> python -m pytest tests/test_research.py -q
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("TW_APP__DATA_DIR", tempfile.mkdtemp(prefix="tw-research-test-"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402

from tankerwatch.research import BRIEF_MD, KNOWLEDGE_JSON, KNOWLEDGE_MD, RUNS_FILE, research_dir  # noqa: E402
from tankerwatch.research import knowledge, scenarios, sweeps  # noqa: E402
from tankerwatch.research.__main__ import main as cli_main  # noqa: E402

# small, fast worlds for the tests (the defaults are 120 ships / 60 warm-up days)
FLEET, WARMUP, DAYS = 40, 40, 30


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("research-data")


@pytest.fixture(scope="module")
def tiny_sweep(data_dir: Path) -> dict:
    """8 runs (2 points x 4 scenarios; --runs 6 rounds up), 30 days, 1 job, sim + stress, end to end, then the
    knowledge build. Must finish in < 60 s."""
    t0 = time.perf_counter()
    summary = sweeps.run_sweep(grid="default", runs=6, scenarios="sim,stress", days=DAYS, seed=3, jobs=1,
                               data_dir=data_dir, warmup_days=WARMUP, fleet_size=FLEET, sim_seeds=1, progress=None)
    k = knowledge.build(data_dir)
    return {"summary": summary, "knowledge": k, "elapsed": time.perf_counter() - t0}


# ---------------------------------------------------------------- grid


def test_grid_respects_addendum_3_constraints():
    for name in sweeps.GRIDS:
        pts = sweeps.enumerate_grid(name)
        assert pts, name
        for p in pts:
            assert 0 < p["max_gross_pct"] <= 1.0, "R3: whole-account cap never above 100%"
            assert p["exit_threshold"] < p["entry_threshold"], "hysteresis: exit below entry"
            assert p["weights_profile"] in sweeps.WEIGHT_PROFILES
    assert len(sweeps.enumerate_grid("default")) >= 2000
    assert len(sweeps.enumerate_grid("wide")) > len(sweeps.enumerate_grid("default"))


def test_sample_params_is_seeded_and_distinct():
    a = sweeps.sample_params("default", 25, seed=11)
    b = sweeps.sample_params("default", 25, seed=11)
    c = sweeps.sample_params("default", 25, seed=12)
    assert a == b and a != c
    assert len({sweeps.canonical_params(p) for p in a}) == 25
    assert len(sweeps.sample_params("default", 10 ** 6, seed=0)) == len(sweeps.enumerate_grid("default"))


def test_plan_runs_rounds_up_and_never_silently_defaults():
    assert sweeps.plan_runs(None, 4) == (50, 200)
    assert sweeps.plan_runs(200, 5) == (40, 200)
    assert sweeps.plan_runs(6, 4) == (2, 8), "--runs is a minimum: the last point still sees every scenario"
    assert sweeps.plan_runs(1, 4) == (1, 4)
    assert sweeps.plan_runs(0, 4) == (1, 4), "--runs 0 must not turn into the 200-run default"
    assert sweeps.plan_runs(-3, 1) == (1, 1)


def test_weight_profiles_cover_all_features_and_flip_signs():
    from tankerwatch.analytics.signals import FEATURES

    for name, w in sweeps.WEIGHT_PROFILES.items():
        assert set(w) == set(FEATURES), name
    assert sweeps.WEIGHT_PROFILES["default"]["supply_on_water"] < 0 < sweeps.WEIGHT_PROFILES["flipped_supply"]["supply_on_water"]
    assert sweeps.WEIGHT_PROFILES["contrarian_momentum"]["momentum"] < 0


# ---------------------------------------------------------------- scenarios


def test_build_scenarios_and_bootstrap_skip_note(tmp_path: Path):
    scs, notes = scenarios.build_scenarios(["sim", "stress", "bootstrap"], days=DAYS, seed=0, sim_seeds=2, warmup_days=WARMUP,
                                           fleet_size=FLEET, main_db=tmp_path / "missing.sqlite")
    names = [s.name for s in scs]
    assert names == ["sim-s1", "sim-s2", "stress-gap_down-s1", "stress-vol_x3-s1", "stress-flat_feed-s1"]
    assert len(notes) == 1 and "bootstrap scenarios skipped" in notes[0] and "0 real" in notes[0]
    assert all(s.total_days == DAYS + WARMUP for s in scs)
    assert len({s.id for s in scs}) == len(scs)
    with pytest.raises(ValueError):
        scenarios.build_scenarios(["nope"], days=DAYS)


def test_bootstrap_uses_only_real_prices(tmp_path: Path):
    import asyncio

    from tankerwatch.db import Database
    from tankerwatch.models import PricePoint

    db_path = tmp_path / "main.sqlite"
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    rng = np.random.default_rng(1)
    rows = []
    px = 70.0
    for i in range(90):
        px *= float(np.exp(rng.normal(0, 0.015)))
        ts = start + timedelta(days=i)
        rows.append(PricePoint(symbol="CL=F", ts=ts, open=px, high=px, low=px, close=round(px, 2), volume=None, source="yahoo"))
        rows.append(PricePoint(symbol="CL=F", ts=ts + timedelta(hours=12), open=px, high=px, low=px, close=round(px * 1.5, 2),
                               volume=None, source="simulator"))

    async def fill():
        db = await Database(db_path).connect()
        await db.add_prices(rows)
        await db.close()

    asyncio.run(fill())
    closes = scenarios.real_daily_closes(db_path)
    assert len(closes) == 90 and closes.max() < 70 * 1.5 * 0.9, "simulator rows must be excluded"

    scs, notes = scenarios.build_scenarios(["bootstrap"], days=DAYS, seed=0, sim_seeds=2, warmup_days=WARMUP, main_db=db_path)
    assert len(scs) == 2 and not notes and all(s.kind == "bootstrap" for s in scs)
    frame = scenarios.build_frame_for(scs[0])
    assert len(frame) == DAYS + WARMUP and frame["close"].notna().all()
    assert frame.index[-1] == pd.Timestamp(scenarios.ANCHOR_END)
    assert frame["momentum"].notna().sum() > 0 and frame["supply_on_water"].isna().all(), "price-only frame"
    again = scenarios.build_frame_for(scs[0])
    pd.testing.assert_frame_equal(frame, again)
    # block structure: consecutive bootstrapped log-returns reproduce consecutive real returns
    real = np.diff(np.log(closes.to_numpy()))
    boot = np.diff(np.log(frame["close"].to_numpy()))
    pairs = {(round(a, 6), round(b, 6)) for a, b in zip(real, real[1:])}
    hits = sum((round(a, 6), round(b, 6)) in pairs for a, b in zip(boot, boot[1:]))
    assert hits >= 0.7 * (len(boot) - 1)


def test_stress_shocks_hit_the_eval_window_only():
    idx = pd.date_range(end=scenarios.ANCHOR_END, periods=100, freq="D", tz="UTC", name="date")
    base = pd.DataFrame({c: np.nan for c in ("laden_bbl", "floating_storage_bbl", "loadings_bbl_per_day", "discharges_bbl_per_day",
                                             "flights", "supply_on_water", "floating_storage", "loadings", "discharges", "jet_fuel")},
                        index=idx, dtype=float)
    base["close"] = np.round(70.0 * np.exp(np.cumsum(np.random.default_rng(3).normal(0.001, 0.015, 100))), 2)
    base["momentum"] = np.nan
    gap = scenarios.apply_stress(base, "gap_down", seed=5, eval_days=40)
    assert (gap["close"].iloc[:60] == base["close"].iloc[:60]).all()
    ratio = (gap["close"] / base["close"]).iloc[60:]
    assert 0.69 <= ratio.min() <= 0.91 and ratio.max() <= 1.0
    flat = scenarios.apply_stress(base, "flat_feed", seed=5, eval_days=40)
    stale = sweeps.stale_mask(flat["close"])
    # 15 frozen days repeat the previous print -> a 16-print constant run, stale from the STALE_DAYS-th repeat on
    assert stale.sum() == 16 - sweeps.STALE_DAYS and not sweeps.stale_mask(base["close"]).any()
    vol = scenarios.apply_stress(base, "vol_x3", seed=5, eval_days=40)
    assert np.diff(np.log(vol["close"].iloc[60:])).std() > 2.0 * np.diff(np.log(base["close"].iloc[60:])).std()
    for f in (gap, flat, vol):
        assert f["momentum"].notna().sum() >= 80 and (f["close"] > 0).all()
    with pytest.raises(ValueError):
        scenarios.apply_stress(base, "earthquake", 1, 10)


# ---------------------------------------------------------------- the constrained backtest


def _synthetic_frame(n: int = 90, seed: int = 0) -> pd.DataFrame:
    from tankerwatch.analytics.signals import build_frame
    from tankerwatch.models import PricePoint, RegionStats

    rng = np.random.default_rng(seed)
    start = scenarios.ANCHOR_END - timedelta(days=n - 1)
    px, laden, stor = 70.0, 50e6, 2e6
    prices, stats = [], []
    for i in range(n):
        ts = start + timedelta(days=i)
        px *= float(np.exp(rng.normal(0.0005, 0.02)))
        laden *= float(np.exp(rng.normal(0, 0.03)))
        stor *= float(np.exp(rng.normal(0, 0.05)))
        prices.append(PricePoint(symbol="CL=F", ts=ts, open=px, high=px, low=px, close=round(px, 2), volume=None, source="t"))
        stats.append(RegionStats(region="GLOBAL", ts=ts, vessels=100, laden_vessels=50, laden_tonnes=laden / 7.33, laden_bbl=laden,
                                 floating_storage_bbl=stor, loadings_bbl_per_day=1e6 * rng.uniform(0.5, 1.5),
                                 discharges_bbl_per_day=1e6 * rng.uniform(0.5, 1.5)))
    return build_frame(stats, prices, [])


def test_backtest_obeys_rules_and_is_deterministic():
    frame = _synthetic_frame()
    pts = sweeps.sample_params("default", 30, seed=2)
    for p in pts:
        a = sweeps.research_backtest(frame, p, days=40)
        b = sweeps.research_backtest(frame, p, days=40)
        assert a["metrics"] == b["metrics"] and a["equity_curve"] == b["equity_curve"]
        assert a["rule_violations"] == 0, a["violations"]
        m = a["metrics"]
        assert m["min_equity"] > 0 and m["n_days"] == 40
        assert all(np.isfinite(v) for v in m.values())
        assert 0.0 <= m["exposure"] <= p["max_gross_pct"] + 1e-9
        assert m["n_trades"] == m["buys"] + m["sells"]
    # a trivially bullish signal must not break the cap either
    p = {"weights_profile": "default", "lookback_days": 20, "entry_threshold": -10.0, "exit_threshold": -11.0,
         "hold_min_days": 0, "max_gross_pct": 1.0, "sizing": "binary"}
    r = sweeps.research_backtest(frame, p, days=40)
    assert r["rule_violations"] == 0 and r["metrics"]["exposure"] > 0.95 and r["metrics"]["trims"] == 0


def test_trim_that_closes_the_position_counts_as_a_round_trip_win():
    """A gap-up that pushes a 1-share book over the R3 cap is trimmed to zero: that is a (winning) round trip."""
    frame = _synthetic_frame().copy()
    eval_days = 20
    closes = frame["close"].to_numpy(dtype=float).copy()
    k = len(closes) - eval_days
    closes[k:] = 70.0 * (1.0 + 1e-3 * np.arange(eval_days))      # gently drifting (never stale) ...
    closes[k + 5:] *= 3.0                                           # ... then the price triples overnight
    frame["close"] = np.round(closes, 4)
    price0 = float(frame["close"].iloc[k]) * sweeps.USO_PER_WTI
    always_long = {"weights_profile": "default", "lookback_days": 20, "entry_threshold": -10.0, "exit_threshold": -11.0,
                   "hold_min_days": 0, "max_gross_pct": 0.5, "sizing": "binary"}
    r = sweeps.research_backtest(frame, always_long, days=eval_days, starting_cash=3.0 * price0)   # room for exactly 1 share
    m = r["metrics"]
    assert r["rule_violations"] == 0, r["violations"]
    assert m["buys"] == 1 and m["trims"] == 1 and m["sells"] == 1 and m["round_trips"] == 1
    assert m["hit_rate"] == 1.0, "the trim sold the whole position at 3x cost: a win, not an unscored exit"
    assert m["final_equity"] > 3.0 * price0


def test_holding_pays_the_monthly_switch_cost_and_cash_does_not():
    frame = _synthetic_frame().copy()
    frame["close"] = 70.0 + 0.01 * (np.arange(len(frame)) % 2)           # oil goes nowhere (and is never a stale feed)
    p = {"weights_profile": "default", "lookback_days": 20, "entry_threshold": 9.0, "exit_threshold": 0.0,
         "hold_min_days": 0, "max_gross_pct": 1.0, "sizing": "binary"}     # never buys
    m = sweeps.research_backtest(frame, p, days=40)["metrics"]
    years = 39 / 365.25
    assert m["total_return"] == 0 and m["benchmark_return"] == pytest.approx(np.exp(-sweeps.ROLL_COST * years) - 1 - sweeps.BUY_COST, abs=5e-4)


def test_runs_saved_with_the_old_price_are_left_out(tmp_path: Path):
    p = tmp_path / "runs.jsonl"
    p.write_text("".join(json.dumps({"run_id": i, "metrics": {}, "costs": {"uso_per_wti": 1.1, **c}}) + "\n" for i, c in (("old", {}), ("new", {"roll_cost": 0.088}))))
    assert [r["run_id"] for r in knowledge.load_runs(p)] == ["new"]


def test_backtest_r5_blocks_entries_on_a_stale_feed():
    frame = _synthetic_frame()
    frozen = scenarios.apply_stress(frame, "flat_feed", seed=1, eval_days=40)
    always_long = {"weights_profile": "default", "lookback_days": 20, "entry_threshold": -10.0, "exit_threshold": -11.0,
                   "hold_min_days": 0, "max_gross_pct": 1.0, "sizing": "binary"}
    stale = sweeps.stale_mask(frozen["close"])
    stale_days = list(frozen.index[stale])
    assert stale_days
    # start flat right before the stale window and check nothing is bought while it lasts
    sub = frozen.loc[: stale_days[-1]]
    r = sweeps.research_backtest(sub, always_long, days=len(stale_days))
    assert r["metrics"]["buys"] == 0 and r["rule_violations"] == 0 and r["metrics"]["stale_days"] == len(stale_days)


def test_backtest_handles_degenerate_frames():
    empty = sweeps.research_backtest(pd.DataFrame(), {"weights_profile": "default"}, days=10)
    assert empty["rule_violations"] == 0 and empty["metrics"]["n_trades"] == 0 and empty["metrics"]["final_equity"] == sweeps.STARTING_CASH
    frame = _synthetic_frame(n=12)
    r = sweeps.research_backtest(frame, sweeps.sample_params("default", 1, 0)[0], days=100)
    assert r["metrics"]["n_days"] == 11 and r["rule_violations"] == 0


def test_cap_above_one_is_hard_clamped():
    frame = _synthetic_frame()
    p = {"weights_profile": "default", "lookback_days": 20, "entry_threshold": -10.0, "exit_threshold": -11.0,
         "hold_min_days": 0, "max_gross_pct": 3.0, "sizing": "binary"}
    r = sweeps.research_backtest(frame, p, days=40)
    assert r["rule_violations"] == 0 and r["metrics"]["exposure"] <= 1.0
    assert not sweeps.valid_params(p)


# ---------------------------------------------------------------- end to end


def test_tiny_sweep_end_to_end(tiny_sweep: dict, data_dir: Path):
    s = tiny_sweep["summary"]
    assert tiny_sweep["elapsed"] < 60, f"tiny sweep took {tiny_sweep['elapsed']:.1f}s"
    assert s["ok"] and s["runs"] == 8 and s["param_points"] == 2 and s["rule_violations"] == 0
    assert s["runs_by_kind"] == {"sim": 2, "stress": 6}, "every parameter point is evaluated on every scenario"
    out = research_dir(data_dir)
    lines = (out / RUNS_FILE).read_text().strip().splitlines()
    assert len(lines) == 8
    for line in lines:
        rec = json.loads(line)
        for key in ("run_id", "ts", "git_sha", "scenario", "seed", "params", "window", "metrics", "rule_violations"):
            assert key in rec, key
        for mk in ("total_return", "max_drawdown", "sharpe", "hit_rate", "n_trades", "vs_benchmark"):
            assert mk in rec["metrics"], mk
        assert rec["rule_violations"] == 0
        assert rec["metrics"]["min_equity"] > 0
        assert rec["window"]["days"] == DAYS and rec["params"]["max_gross_pct"] <= 1.0
        assert "weights" in rec["params"]
    for name in (KNOWLEDGE_JSON, KNOWLEDGE_MD, BRIEF_MD):
        assert (out / name).exists(), name
    k = tiny_sweep["knowledge"]
    assert k["counts"]["runs"] == 8 and k["counts"]["rule_violations"] == 0
    assert k["summary"]["best_params"] is not None and k["robust_regions"]["n_robust"] >= 1
    assert "weights_profile" in k["sensitivity"]["by_param"]
    assert len(k["history"]) == 1
    md = (out / KNOWLEDGE_MD).read_text()
    for section in ("Robust parameter regions", "Sensitivity per parameter", "What failed and why", "Open questions", "Counts", "History"):
        assert section in md, section


def test_brief_is_short_and_for_claude(tiny_sweep: dict, data_dir: Path):
    brief = (research_dir(data_dir) / BRIEF_MD).read_text()
    assert len(brief) / 4 < 2000, f"BRIEF.md ~{len(brief) / 4:.0f} tokens"
    assert "do not" in brief.lower() and "re-run" in brief.lower()
    assert "rule violations: **0**" in brief


def test_stress_runs_never_go_negative(tiny_sweep: dict, data_dir: Path):
    runs = knowledge.load_runs(research_dir(data_dir) / RUNS_FILE)
    stress = [r for r in runs if r["scenario"]["kind"] == "stress"]
    assert stress
    for r in stress:
        assert r["metrics"]["min_equity"] > 0 and r["metrics"]["final_equity"] > 0 and r["rule_violations"] == 0
    # plus every stress kind directly, with every parameter point of a wider sample
    cache = research_dir(data_dir) / "cache"
    for kind in scenarios.STRESS_KINDS:
        sc = scenarios.Scenario("stress", 4, DAYS, WARMUP, FLEET, scenarios.DEFAULT_AIRCRAFT, stress=kind)
        frame = scenarios.load_frame(scenarios.materialize(sc, cache))
        for p in sweeps.sample_params("default", 12, seed=7):
            r = sweeps.research_backtest(frame, p, DAYS)
            assert r["metrics"]["min_equity"] > 0 and r["rule_violations"] == 0, (kind, p, r["violations"])


def test_same_seed_same_metrics(tiny_sweep: dict, data_dir: Path, tmp_path: Path):
    """Determinism: the same scenario seed + params reproduce the metrics, even from a fresh cache."""
    runs = knowledge.load_runs(research_dir(data_dir) / RUNS_FILE)
    rec = next(r for r in runs if r["scenario"]["kind"] == "sim")
    sc = scenarios.Scenario("sim", rec["seed"], DAYS, WARMUP, FLEET, scenarios.DEFAULT_AIRCRAFT)
    assert sc.id == rec["scenario"]["id"]
    path = scenarios.materialize(sc, tmp_path / "fresh-cache")       # rebuilt from scratch, not the sweep's cache
    params = {k: rec["params"][k] for k in sweeps.PARAM_KEYS}
    again = sweeps.run_one({"scenario": sc.to_dict(), "frame_path": str(path), "params": params, "days": DAYS, "git_sha": "x"})
    assert again["metrics"] == rec["metrics"] and again["run_id"] == rec["run_id"]


def test_knowledge_build_is_idempotent(tiny_sweep: dict, data_dir: Path):
    out = research_dir(data_dir)
    before = {n: (out / n).read_text() for n in (KNOWLEDGE_JSON, KNOWLEDGE_MD, BRIEF_MD)}
    k2 = knowledge.build(data_dir)
    after = {n: (out / n).read_text() for n in (KNOWLEDGE_JSON, KNOWLEDGE_MD, BRIEF_MD)}
    assert before == after and len(k2["history"]) == 1
    s = knowledge.summary(data_dir)
    assert s["available"] and s["runs"] == 8 and s["last_report_ts"] == k2["generated_at"]
    recent = knowledge.recent_runs(limit=3, data_dir=data_dir)
    assert len(recent) == 3 and all("metrics" in r for r in recent)
    assert knowledge.summary(data_dir / "nowhere")["available"] is False


def test_sweep_appends_and_history_grows(tiny_sweep: dict, data_dir: Path):
    s2 = sweeps.run_sweep(grid="default", runs=2, scenarios="sim", days=DAYS, seed=9, jobs=1, data_dir=data_dir,
                          warmup_days=WARMUP, fleet_size=FLEET, sim_seeds=1, progress=None)
    assert s2["ok"] and s2["runs"] == 2
    k = knowledge.build(data_dir)
    assert k["counts"]["runs"] == 10 and len(k["history"]) == 2


def test_worst_runs_order_is_deterministic_on_ties():
    def rec(run_id: str, vs: float) -> dict:
        return {"run_id": run_id, "metrics": {"vs_benchmark": vs, "trims": 0}, "scenario": {"id": "s", "kind": "sim", "name": "sim-s1"},
                "params": {"max_gross_pct": 0.5}, "seed": 1, "rule_violations": 0}

    runs = [rec("c", -0.1), rec("a", -0.1), rec("b", -0.1), rec("d", 0.3)]
    scen = knowledge.by_scenario(runs)
    first = knowledge.failures(runs, scen, None)["worst_runs"]
    second = knowledge.failures(list(reversed(runs)), scen, None)["worst_runs"]
    assert [r["run_id"] for r in first] == ["a", "b", "c", "d"] and first == second


def test_load_runs_skips_garbage_and_dedups(tmp_path: Path):
    p = tmp_path / "runs.jsonl"
    good = {"run_id": "a", "metrics": {"vs_benchmark": 0.1}, "scenario": {"id": "s", "kind": "sim", "name": "sim-s1"}, "params": {}, "seed": 1}
    newer = dict(good, metrics={"vs_benchmark": 0.2})
    p.write_text(json.dumps(good) + "\nnot json\n{\"x\": 1}\n" + json.dumps(newer) + "\n")
    runs = knowledge.load_runs(p)
    assert len(runs) == 1 and runs[0]["metrics"]["vs_benchmark"] == 0.2
    k = knowledge.aggregate([], None, None)
    assert k["counts"]["runs"] == 0 and k["summary"]["best_params"] is None
    from tankerwatch.research.report import render_brief_md, render_knowledge_md

    assert "No runs yet" in render_brief_md(k) and "History" in render_knowledge_md(k)


# ---------------------------------------------------------------- CLI


def test_cli_brief_and_report(tiny_sweep: dict, data_dir: Path, capsys: pytest.CaptureFixture):
    assert cli_main(["--data-dir", str(data_dir), "report"]) == 0
    out = capsys.readouterr().out
    assert json.loads(out)["runs"] >= 8
    assert cli_main(["--data-dir", str(data_dir), "brief"]) == 0
    assert capsys.readouterr().out.startswith("# TankerWatch research BRIEF")
    assert cli_main(["--data-dir", str(data_dir / "empty"), "brief"]) == 1


def test_cli_subprocess_brief(tiny_sweep: dict, data_dir: Path):
    env = dict(os.environ, TW_APP__DATA_DIR=str(data_dir))
    res = subprocess.run([sys.executable, "-m", "tankerwatch.research", "brief"], capture_output=True, text=True, env=env,
                         cwd=str(Path(__file__).resolve().parent.parent), timeout=60)
    assert res.returncode == 0 and "## Do not re-run" in res.stdout


def test_no_ai_or_network_imports():
    """The whole point of the engine: zero AI tokens, zero network."""
    pkg = Path(sweeps.__file__).parent
    src = "\n".join(p.read_text() for p in pkg.glob("*.py"))
    for forbidden in ("anthropic", "ai_analyst", "httpx", "websockets", "requests", "urllib.request", "aiohttp"):
        assert forbidden not in src, forbidden


def test_sim_scenario_backfill_publishes_nothing_on_the_process_bus(tmp_path):
    """A research sweep started from the Simulation screen builds its 'sim' scenario in the app process. The
    throw-away simulator writes history into its own SQLite file but must not publish price bars on the shared bus:
    the live bot marked its USO position at those past-stamped, other-world prices and tripped the kill switch
    ('equity ... 18.9% below peak 127,974') seconds after 'research: sweep ... started'."""
    import asyncio
    from tankerwatch.bus import bus
    from tankerwatch.research import scenarios

    async def go():
        seen: list = []
        unsub = bus.subscribe("price", lambda t, d: seen.append(d))
        try:
            frame = await scenarios._sim_backfill_frame(1, 12, 20, 5, tmp_path)
            await asyncio.sleep(0.05)
        finally:
            unsub()
        return len(frame), len(seen)

    rows, published = asyncio.run(go())
    assert rows == 12 and published == 0
