"""Research screen API: empty, normal, corrupt and huge files."""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="tw-research-"))
os.environ["TW_CONFIG"] = str(_TMP / "config.yaml")
os.environ.setdefault("TW_APP__DATA_DIR", str(_TMP / "data"))

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tankerwatch import api_research  # noqa: E402
from tankerwatch.config import settings  # noqa: E402


@pytest.fixture
def box(tmp_path, monkeypatch):
    """(client, research folder) on a data dir of its own."""
    monkeypatch.setitem(settings.data["app"], "data_dir", str(tmp_path))
    api_research._counted.clear()
    app = FastAPI()
    app.include_router(api_research.router)
    return TestClient(app), tmp_path / "research"


def row(i, **kw):
    return {"ts": f"2026-12-28T00:00:{i % 60:02d}Z", "seed": i, "params": {"lookback": 60}, "metrics": {"total_return": i / 100}, **kw}


def write(folder, rows, tail=""):
    folder.mkdir(exist_ok=True)
    (folder / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows) + tail)


def test_empty(box):
    c, folder = box
    s = c.get("/api/research/summary").json()
    assert s["empty"] is True and s["run_count"] == 0 and s["last_run"] is None and s["knowledge"] is None and s["brief"] is None
    assert c.get("/api/research/runs").json()["runs"] == []
    write(folder, [])
    assert c.get("/api/research/summary").json()["empty"] is True
    assert not list(folder.glob("*.sqlite"))


def test_normal(box):
    c, folder = box
    write(folder, [row(i) for i in range(50)])
    (folder / "knowledge.json").write_text(json.dumps({"what_failed": ["x"], "date": "2026-12-28"}))
    (folder / "BRIEF.md").write_text("# Brief\n<b>hi</b>")
    s = c.get("/api/research/summary").json()
    assert (s["empty"], s["run_count"], s["last_run"]) == (False, 50, "2026-12-28T00:00:49Z")
    assert s["knowledge"]["what_failed"] == ["x"] and s["brief"].startswith("# Brief")
    assert [r["seed"] for r in c.get("/api/research/runs?limit=3").json()["runs"]] == [49, 48, 47]
    assert len(c.get("/api/research/runs?limit=1000").json()["runs"]) == 50


@pytest.mark.parametrize("limit", ["0", "1001", "-1", "x"])
def test_limit_bounds(box, limit):
    assert box[0].get(f"/api/research/runs?limit={limit}").status_code == 422


def test_corrupt(box):
    c, folder = box
    write(folder, [row(1)], 'garbage\n[1,2]\n\n{"seed": 2, "metrics": {"sharpe": NaN, "r": 1e999}, "s": "\\ud800"}\n'
          + '{"a":' * 5000 + "1" + "}" * 5000 + "\n" + '{"seed": 3, "par')
    with (folder / "runs.jsonl").open("ab") as f:
        f.write(b"\xff\xfe")
    rows = c.get("/api/research/runs").json()["runs"]
    assert [r["seed"] for r in rows if "seed" in r] == [2, 1]
    assert next(r for r in rows if r.get("seed") == 2)["metrics"] == {"sharpe": None, "r": None}
    (folder / "knowledge.json").write_text('{"robust": [')
    s = c.get("/api/research/summary").json()
    assert s["knowledge"] is None and "half written" in s["knowledge_error"] and s["empty"] is False


@pytest.mark.parametrize("odd", ["[1, 2]", '"text"', "7", '{"robust_regions": 5, "x": {"y": [null, NaN]}}'])
def test_odd_knowledge_types(box, odd):
    c, folder = box
    folder.mkdir()
    (folder / "knowledge.json").write_text(odd)
    r = c.get("/api/research/summary")
    assert r.status_code == 200 and r.json()["empty"] is False


def test_files_that_are_folders(box):
    c, folder = box
    for n in ("runs.jsonl", "knowledge.json", "BRIEF.md"):
        (folder / n).mkdir(parents=True)
    assert c.get("/api/research/summary").json()["empty"] is True


def test_rows_split_across_blocks(box, monkeypatch):
    c, folder = box
    for block in (1, 7, 64):
        monkeypatch.setattr(api_research, "BLOCK", block)
        write(folder, [row(i, note="é" * i) for i in range(20)])
        assert [r["seed"] for r in c.get("/api/research/runs").json()["runs"]] == list(range(19, -1, -1))


def test_count_follows_growth_and_replacement(box):
    c, folder = box
    count = lambda: c.get("/api/research/summary").json()["run_count"]  # noqa: E731
    write(folder, [row(i) for i in range(10)])
    assert count() == 10
    with (folder / "runs.jsonl").open("a") as f:
        f.write(json.dumps(row(11)) + "\n")
    assert count() == 11
    write(folder, [row(100 + i) for i in range(30)])   # a new, longer file
    assert count() == 30
    write(folder, [row(1)])
    assert count() == 1


def test_huge_file_tail_reads_only_the_end(box, monkeypatch):
    c, folder = box
    folder.mkdir()
    chunk = "".join(json.dumps(row(i, pad="x" * 400)) + "\n" for i in range(2000))
    with (folder / "runs.jsonl").open("w") as f:
        for _ in range(200):
            f.write(chunk)
        f.write(json.dumps(row(777)) + "\n" + '{"seed": 7')
    assert (folder / "runs.jsonl").stat().st_size > 150e6
    t = time.perf_counter()
    rows = c.get("/api/research/runs?limit=500").json()["runs"]
    assert time.perf_counter() - t < 1.5
    assert len(rows) == 500 and rows[0]["seed"] == 777 and rows[1]["seed"] == 1999
    assert c.get("/api/research/summary").json()["run_count"] == 400_001


def test_one_endless_line_is_bounded(box, monkeypatch):
    c, folder = box
    monkeypatch.setattr(api_research, "MAX_TAIL", 1000)
    write(folder, [row(1)], "x" * 5000)
    assert c.get("/api/research/runs").json()["runs"] == []


def test_sweep_controls(monkeypatch):
    import sys
    import types
    calls = []

    def start_sweep(**kw):
        calls.append(kw)
        if len(calls) > 1:
            raise RuntimeError("A sweep is already running.")
        return "s1"
    control = types.SimpleNamespace(start_sweep=start_sweep, pause=lambda p: {"paused": p}, stop=lambda: {"running": False}, status=lambda: {"running": True})
    app = FastAPI()
    app.include_router(api_research.router)
    c = TestClient(app)
    monkeypatch.setitem(sys.modules, "tankerwatch.research", None)
    assert c.get("/api/research/status").json() == {"detail": "Not Found"}          # not in this build
    pkg = types.ModuleType("tankerwatch.research")
    pkg.control = control
    monkeypatch.setitem(sys.modules, "tankerwatch.research", pkg)
    body = {"grid": "wide", "runs": 5, "days": 30, "scenarios": ["sim", "stress"], "jobs": 2}
    assert c.post("/api/research/sweep", json=body).json() == {"sweep_id": "s1"} and calls[0]["scenarios"] == "sim,stress"
    r = c.post("/api/research/sweep", json=body)
    assert r.status_code == 409 and "already running" in r.json()["detail"]
    assert c.post("/api/research/sweep", json={**body, "runs": 0}).status_code == 422
    assert c.post("/api/research/pause", json={"paused": True}).json() == {"paused": True}
    assert c.post("/api/research/stop").json() == {"running": False} and c.get("/api/research/status").json() == {"running": True}


def test_reads_what_the_engine_really_writes(box):
    """The Findings page relies on these names; this fails if the engine's files change shape."""
    c, folder = box
    pytest.importorskip("tankerwatch.research")
    import subprocess
    import sys
    subprocess.run([sys.executable, "-m", "tankerwatch.research", "--data-dir", str(folder.parent), "sweep", "--runs", "4", "--jobs", "1",
                    "--scenarios", "sim", "--sim-seeds", "1", "--fleet", "20", "--days", "40"],
                   check=True, capture_output=True, timeout=120, cwd=Path(__file__).resolve().parent.parent)
    k = c.get("/api/research/summary").json()["knowledge"]
    assert k["version"] == 1 and k["counts"]["runs"] >= 4 and isinstance(k["open_questions"], list)
    assert {"n", "median_vs_benchmark", "share_beating_benchmark", "median_max_drawdown"} <= set(k["overall"])
    assert {"points"} <= set(k["robust_regions"]) and {"rule_violation_runs", "losing_kinds", "worst_runs"} <= set(k["failures"])
    assert all({"spread", "rows"} <= set(v) for v in k["sensitivity"]["by_param"].values()) and k["scenarios"]["by_kind"]
    run = c.get("/api/research/runs").json()["runs"][0]
    assert run["scenario"]["kind"] in ("sim", "stress", "bootstrap") and {"total_return", "max_drawdown", "sharpe", "vs_benchmark"} <= set(run["metrics"])
