"""Aggregate ``runs.jsonl`` into ``knowledge.json``, ``KNOWLEDGE.md`` and ``BRIEF.md``.

What the aggregation computes
-----------------------------
* **parameter points**: runs are grouped by their canonical parameter JSON; for each point the median, mean,
  std, min of ``vs_benchmark`` *across scenarios*, mean Sharpe, median drawdown, trims and violations.
* **robust regions**: the top decile of parameter points (at least 3) by median ``vs_benchmark`` across
  scenarios, restricted to points seen on >= 2 scenarios whose std of ``vs_benchmark`` is at or below the
  median std of all points ("low variance"). For every parameter, which values dominate that set vs the
  whole grid (lift).
* **sensitivity**: for every parameter and value, counts and median/mean metrics; ``spread`` = max - min of
  the per-value medians, so the parameters are ranked by how much they matter.
* **by scenario kind / by scenario**: how the rules behaved under sim, stress and bootstrap data.
* **failures**: runs with ``rule_violations > 0`` (there must be none), scenario kinds where the median run
  lost to buy-and-hold, bootstrap skipped notes from the last sweep.
* **open questions**: generated from gaps in the evidence (few seeds, no real prices, disagreement between
  sim and stress, low hit rates ...).

:func:`build` is idempotent: re-running it on the same ``runs.jsonl`` rewrites identical content and does
not add a second ``history`` entry (entries are keyed by a digest of the run ids).
"""
from __future__ import annotations

import hashlib
import json
import logging
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from . import BRIEF_MD, KNOWLEDGE_JSON, KNOWLEDGE_MD, LAST_SWEEP_JSON, RUNS_FILE, research_dir
from .sweeps import PARAM_KEYS, canonical_params

log = logging.getLogger("tankerwatch.research.knowledge")

KNOWLEDGE_VERSION = 1
METRIC_KEYS = ("total_return", "max_drawdown", "sharpe", "hit_rate", "n_trades", "vs_benchmark", "benchmark_return",
               "exposure", "trims")


def _median(xs: Iterable[float]) -> float:
    xs = [float(x) for x in xs if x is not None]
    return float(statistics.median(xs)) if xs else 0.0


def _mean(xs: Iterable[float]) -> float:
    xs = [float(x) for x in xs if x is not None]
    return float(statistics.fmean(xs)) if xs else 0.0


def _std(xs: Iterable[float]) -> float:
    xs = [float(x) for x in xs if x is not None]
    return float(statistics.pstdev(xs)) if len(xs) > 1 else 0.0


def _r(x: float, nd: int = 4) -> float:
    return round(float(x), nd)


def _param_subset(params: dict[str, Any]) -> dict[str, Any]:
    return {k: params[k] for k in PARAM_KEYS if k in params}


# --------------------------------------------------------------------------------------------------------------
# loading
# --------------------------------------------------------------------------------------------------------------
def load_runs(path: Path) -> list[dict[str, Any]]:
    """Read ``runs.jsonl``; malformed lines are skipped, duplicate ``run_id`` keeps the latest line.

    Runs priced before ``sweeps.ROLL_COST`` existed are left out: they ignore a cost, so they cannot be compared with newer ones."""
    path = Path(path)
    if not path.exists():
        return []
    by_id: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict) or "run_id" not in rec or "metrics" not in rec:
                continue
            costs = rec.get("costs")
            if isinstance(costs, dict) and "uso_per_wti" in costs and "roll_cost" not in costs:
                continue
            rid = str(rec["run_id"])
            if rid not in by_id:
                order.append(rid)
            by_id[rid] = rec
    return [by_id[r] for r in order]


def runs_digest(runs: list[dict[str, Any]]) -> str:
    h = hashlib.sha1()
    for r in sorted(str(r.get("run_id")) for r in runs):
        h.update(r.encode())
    return h.hexdigest()[:12]


# --------------------------------------------------------------------------------------------------------------
# aggregation
# --------------------------------------------------------------------------------------------------------------
def _metric_summary(runs: list[dict[str, Any]]) -> dict[str, Any]:
    m = [r["metrics"] for r in runs]
    return {
        "n": len(runs),
        "median_vs_benchmark": _r(_median(x.get("vs_benchmark", 0.0) for x in m)),
        "mean_vs_benchmark": _r(_mean(x.get("vs_benchmark", 0.0) for x in m)),
        "share_beating_benchmark": _r(sum(1 for x in m if x.get("vs_benchmark", 0.0) > 0) / len(m)) if m else 0.0,
        "median_total_return": _r(_median(x.get("total_return", 0.0) for x in m)),
        "median_benchmark_return": _r(_median(x.get("benchmark_return", 0.0) for x in m)),
        "mean_sharpe": _r(_mean(x.get("sharpe", 0.0) for x in m)),
        "median_max_drawdown": _r(_median(x.get("max_drawdown", 0.0) for x in m)),
        "mean_hit_rate": _r(_mean(x.get("hit_rate", 0.0) for x in m)),
        "mean_n_trades": _r(_mean(x.get("n_trades", 0) for x in m), 2),
        "mean_trims": _r(_mean(x.get("trims", 0) for x in m), 2),
        "mean_exposure": _r(_mean(x.get("exposure", 0.0) for x in m)),
        "rule_violations": int(sum(int(r.get("rule_violations", 0)) for r in runs)),
    }


def aggregate_points(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in runs:
        groups[canonical_params(_param_subset(r.get("params", {})))].append(r)
    points = []
    for key, rs in groups.items():
        vs = [r["metrics"].get("vs_benchmark", 0.0) for r in rs]
        points.append({
            "key": key,
            "params": _param_subset(rs[0].get("params", {})),
            "n_runs": len(rs),
            "n_scenarios": len({r["scenario"]["id"] for r in rs}),
            "scenario_kinds": sorted({r["scenario"]["kind"] for r in rs}),
            "median_vs_benchmark": _r(_median(vs)),
            "mean_vs_benchmark": _r(_mean(vs)),
            "std_vs_benchmark": _r(_std(vs)),
            "min_vs_benchmark": _r(min(vs)) if vs else 0.0,
            "mean_sharpe": _r(_mean(r["metrics"].get("sharpe", 0.0) for r in rs)),
            "median_max_drawdown": _r(_median(r["metrics"].get("max_drawdown", 0.0) for r in rs)),
            "mean_hit_rate": _r(_mean(r["metrics"].get("hit_rate", 0.0) for r in rs)),
            "mean_n_trades": _r(_mean(r["metrics"].get("n_trades", 0) for r in rs), 2),
            "mean_trims": _r(_mean(r["metrics"].get("trims", 0) for r in rs), 2),
            "rule_violations": int(sum(int(r.get("rule_violations", 0)) for r in rs)),
            "run_ids": sorted(r["run_id"] for r in rs)[:12],   # stable across --jobs
        })
    points.sort(key=lambda p: (-p["median_vs_benchmark"], p["std_vs_benchmark"], p["key"]))
    return points


def robust_regions(points: list[dict[str, Any]]) -> dict[str, Any]:
    multi = [p for p in points if p["n_scenarios"] >= 2]
    pool = multi if multi else points
    if not pool:
        return {"n_points_considered": 0, "n_robust": 0, "points": [], "value_lift": {}, "criteria": ""}
    k = max(3, len(pool) // 10)
    top = pool[:k]
    median_std = _median(p["std_vs_benchmark"] for p in pool)
    robust = [p for p in top if p["std_vs_benchmark"] <= median_std + 1e-12] or top[:1]
    overall = {key: Counter(str(p["params"].get(key)) for p in pool) for key in PARAM_KEYS}
    lift: dict[str, list[dict[str, Any]]] = {}
    for key in PARAM_KEYS:
        c = Counter(str(p["params"].get(key)) for p in robust)
        rows = []
        for val, n in c.most_common():
            share_robust = n / len(robust)
            share_all = overall[key][val] / len(pool) if pool else 0.0
            rows.append({"value": val, "n_robust": n, "share_robust": _r(share_robust), "share_grid": _r(share_all),
                         "lift": _r(share_robust / share_all) if share_all > 0 else 0.0})
        lift[key] = rows
    return {
        "criteria": (f"top decile (>= 3) of {len(pool)} parameter points by median vs_benchmark across scenarios"
                     f"{' (points seen on >= 2 scenarios)' if multi else ''}, keeping those with std <= median std "
                     f"{median_std:.4f}"),
        "n_points_considered": len(pool),
        "n_robust": len(robust),
        "points": [{k2: v for k2, v in p.items() if k2 != "key"} for p in robust],
        "value_lift": lift,
    }


def sensitivity(runs: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in PARAM_KEYS:
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in runs:
            if key in r.get("params", {}):
                groups[str(r["params"][key])].append(r)
        if not groups:
            continue
        rows = []
        for val, rs in groups.items():
            s = _metric_summary(rs)
            rows.append({"value": val, **s})

        def _sort_key(row: dict[str, Any]) -> tuple:
            try:
                return (0, float(row["value"]))
            except ValueError:
                return (1, row["value"])

        rows.sort(key=_sort_key)
        meds = [row["median_vs_benchmark"] for row in rows]
        out[key] = {"rows": rows, "spread": _r(max(meds) - min(meds)) if meds else 0.0,
                    "best_value": max(rows, key=lambda row: row["median_vs_benchmark"])["value"] if rows else None}
    ranked = sorted(out.keys(), key=lambda k: -out[k]["spread"])
    return {"by_param": out, "ranked_by_spread": ranked}


def by_scenario(runs: list[dict[str, Any]]) -> dict[str, Any]:
    kinds: dict[str, list[dict[str, Any]]] = defaultdict(list)
    names: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in runs:
        kinds[r["scenario"]["kind"]].append(r)
        names[r["scenario"]["name"]].append(r)
    return {"by_kind": {k: _metric_summary(v) for k, v in sorted(kinds.items())},
            "by_name": {k: {**_metric_summary(v), "kind": v[0]["scenario"]["kind"], "stress": v[0]["scenario"].get("stress"),
                            "window": v[0].get("window", {})} for k, v in sorted(names.items())}}


def failures(runs: list[dict[str, Any]], scen: dict[str, Any], last_sweep: Optional[dict[str, Any]]) -> dict[str, Any]:
    bad = [r for r in runs if int(r.get("rule_violations", 0)) > 0]
    items: list[dict[str, Any]] = []
    for r in bad[:10]:
        items.append({"run_id": r["run_id"], "scenario": r["scenario"]["name"], "params": _param_subset(r.get("params", {})),
                      "rule_violations": r["rule_violations"], "first": (r.get("violations") or [{}])[0]})
    losing_kinds = [k for k, s in scen["by_kind"].items() if s["median_vs_benchmark"] < 0]
    losing_scenarios = [k for k, s in scen["by_name"].items() if s["median_vs_benchmark"] < 0]
    worst = sorted(runs, key=lambda r: (r["metrics"].get("vs_benchmark", 0.0), r["run_id"]))[:5]   # stable across --jobs
    notes = list((last_sweep or {}).get("notes", []))
    trims_by_cap: dict[str, float] = {}
    for r in runs:
        cap = str(r.get("params", {}).get("max_gross_pct"))
        trims_by_cap.setdefault(cap, []).append(float(r["metrics"].get("trims", 0)))  # type: ignore[arg-type]
    trims_by_cap = {c: _mean(v) for c, v in trims_by_cap.items()}  # type: ignore[misc]
    churn = {c: t for c, t in trims_by_cap.items() if t > 5}
    why: list[str] = []
    if bad:
        why.append(f"{len(bad)} run(s) breached a trading rule - this must be investigated before anything else.")
    for k in losing_kinds:
        s = scen["by_kind"][k]
        why.append(f"On '{k}' data the median run trailed buy-and-hold by {abs(s['median_vs_benchmark']):.1%}: "
                   f"a long-only cash strategy that sits out gives up the drift of rising markets and still pays "
                   f"{s['mean_n_trades']:.0f} fills of fees per run.")
    if churn:
        why.append("A whole-account cap below 100 % trims on almost every up-day ("
                   + ", ".join(f"cap {c}: {t:.0f} trims/run" for c, t in sorted(churn.items()))
                   + f"; cap 1.0: {trims_by_cap.get('1.0', 0.0):.0f}). Each trim pays the fee + spread; R3 as written has no tolerance band.")
    return {"rule_violation_runs": len(bad), "examples": items, "losing_kinds": losing_kinds,
            "losing_scenarios": losing_scenarios, "worst_runs": [{"run_id": r["run_id"], "scenario": r["scenario"]["name"],
                                                                   "vs_benchmark": r["metrics"].get("vs_benchmark"),
                                                                   "params": _param_subset(r.get("params", {}))} for r in worst],
            "sweep_notes": notes, "why": why}


def open_questions(runs: list[dict[str, Any]], scen: dict[str, Any], robust: dict[str, Any], sens: dict[str, Any],
                   last_sweep: Optional[dict[str, Any]]) -> list[str]:
    qs: list[str] = []
    kinds = set(scen["by_kind"].keys())
    seeds = {r["seed"] for r in runs if r["scenario"]["kind"] == "sim"}
    if "bootstrap" not in kinds:
        qs.append("No bootstrap (real price) scenarios yet: every result below is on simulated prices whose supply->price "
                  "link is built into the simulator (weak, 3-7 day lag). Does any of it survive on real CL=F closes?")
    if len(seeds) < 3:
        qs.append(f"Only {len(seeds)} simulated fleet seed(s) so far; robust regions need >= 3 seeds before they mean much.")
    if "stress" in kinds and "sim" in kinds:
        a = scen["by_kind"]["sim"]["median_vs_benchmark"]
        b = scen["by_kind"]["stress"]["median_vs_benchmark"]
        if (a > 0) != (b > 0):
            qs.append(f"Sim and stress disagree on whether the rules beat buy-and-hold (sim {a:+.1%}, stress {b:+.1%}): "
                      f"which regime should the default parameters be tuned for?")
    hit = _mean(r["metrics"].get("hit_rate", 0.0) for r in runs if r["metrics"].get("round_trips", 0) > 0)
    if runs and hit < 0.5:
        qs.append(f"Round-trip hit rate averages {hit:.0%}: entries are more often wrong than right. Is the entry threshold "
                  f"too low, or is the signal's sign convention wrong for some features (see 'flipped_supply' rows)?")
    if sens["ranked_by_spread"]:
        top = sens["ranked_by_spread"][0]
        qs.append(f"'{top}' moves the median vs_benchmark by {sens['by_param'][top]['spread']:.1%} across its values - "
                  f"the largest sensitivity; worth a finer grid on it alone ('--grid wide').")
    if robust.get("n_robust", 0) and robust["points"]:
        best = robust["points"][0]
        if best["min_vs_benchmark"] < 0:
            qs.append(f"Even the best robust point loses to buy-and-hold on its worst scenario ({best['min_vs_benchmark']:+.1%}). "
                      f"Is beating buy-and-hold in every regime the right bar, or is lower drawdown the point?")
    if last_sweep and last_sweep.get("days", 0) < 250:
        qs.append(f"Evaluation windows are {last_sweep.get('days')} days; R6 asks for >= 3 months of real data and years of "
                  f"price-side backtests. Longer sim windows (--days 365) are cheap - run them.")
    return qs


# --------------------------------------------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------------------------------------------
def aggregate(runs: list[dict[str, Any]], last_sweep: Optional[dict[str, Any]] = None,
              previous: Optional[dict[str, Any]] = None, now: Optional[datetime] = None) -> dict[str, Any]:
    """Pure aggregation of run records into the knowledge dict (no files touched)."""
    now = now or datetime.now(timezone.utc)
    points = aggregate_points(runs)
    robust = robust_regions(points)
    sens = sensitivity(runs)
    scen = by_scenario(runs)
    fails = failures(runs, scen, last_sweep)
    qs = open_questions(runs, scen, robust, sens, last_sweep)
    digest = runs_digest(runs)
    overall = _metric_summary(runs) if runs else {"n": 0, "rule_violations": 0}
    shas = Counter(str(r.get("git_sha", "unknown")) for r in runs)
    ts_list = sorted(str(r.get("ts", "")) for r in runs if r.get("ts"))
    best = robust["points"][0] if robust.get("points") else (points[0] if points else None)
    history = list((previous or {}).get("history", []))
    if not history or history[-1].get("digest") != digest:
        history.append({"ts": now.isoformat(timespec="seconds"), "n_runs": len(runs), "digest": digest,
                        "git_shas": sorted(shas.keys()), "rule_violations": overall.get("rule_violations", 0),
                        "best_params": best["params"] if best else None,
                        "best_median_vs_benchmark": best["median_vs_benchmark"] if best else None})
    counts = {
        "runs": len(runs),
        "parameter_points": len(points),
        "scenarios": len({r["scenario"]["id"] for r in runs}),
        "by_kind": {k: v["n"] for k, v in scen["by_kind"].items()},
        "sim_seeds": len({r["seed"] for r in runs if r["scenario"]["kind"] == "sim"}),
        "rule_violations": overall.get("rule_violations", 0),
        "git_shas": dict(shas),
        "first_run_ts": ts_list[0] if ts_list else None,
        "last_run_ts": ts_list[-1] if ts_list else None,
        "reports": len(history),
    }
    summary = {
        "generated_at": now.isoformat(timespec="seconds"),
        "runs": len(runs),
        "parameter_points": len(points),
        "scenarios": counts["scenarios"],
        "scenario_kinds": sorted(scen["by_kind"].keys()),
        "rule_violations": counts["rule_violations"],
        "median_vs_benchmark": overall.get("median_vs_benchmark", 0.0),
        "share_beating_benchmark": overall.get("share_beating_benchmark", 0.0),
        "median_max_drawdown": overall.get("median_max_drawdown", 0.0),
        "best_params": best["params"] if best else None,
        "best_median_vs_benchmark": best["median_vs_benchmark"] if best else None,
        "best_std_vs_benchmark": best["std_vs_benchmark"] if best else None,
        "most_sensitive_param": sens["ranked_by_spread"][0] if sens["ranked_by_spread"] else None,
        "open_questions": len(qs),
        "last_sweep_ts": (last_sweep or {}).get("ts"),
        "last_sweep_notes": list((last_sweep or {}).get("notes", [])),
    }
    return {
        "version": KNOWLEDGE_VERSION,
        "generated_at": now.isoformat(timespec="seconds"),
        "digest": digest,
        "summary": summary,
        "counts": counts,
        "overall": overall,
        "robust_regions": robust,
        "sensitivity": sens,
        "scenarios": scen,
        "failures": fails,
        "open_questions": qs,
        "top_points": [{k: v for k, v in p.items() if k != "key"} for p in points[:15]],
        "bottom_points": [{k: v for k, v in p.items() if k != "key"} for p in points[-5:]] if len(points) > 15 else [],
        "last_sweep": {k: last_sweep[k] for k in ("ts", "grid", "runs", "days", "warmup_days", "seed", "jobs", "fleet_size",
                                                   "elapsed_s", "notes", "runs_by_kind") if last_sweep and k in last_sweep},
        "history": history,
    }


def load_knowledge(data_dir: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    path = research_dir(data_dir) / KNOWLEDGE_JSON
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def build(data_dir: Optional[str | Path] = None, now: Optional[datetime] = None) -> dict[str, Any]:
    """Aggregate ``runs.jsonl`` and (re)write ``knowledge.json``, ``KNOWLEDGE.md`` and ``BRIEF.md``.

    Idempotent: identical input produces identical files and no extra ``history`` entry.
    """
    from .report import render_brief_md, render_knowledge_md

    out_dir = research_dir(data_dir)
    runs = load_runs(out_dir / RUNS_FILE)
    last_sweep = None
    ls = out_dir / LAST_SWEEP_JSON
    if ls.exists():
        try:
            last_sweep = json.loads(ls.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            last_sweep = None
    previous = load_knowledge(data_dir)
    if previous and previous.get("digest") == runs_digest(runs) and now is None:
        # nothing changed: keep the previous generation timestamp so the files are byte-identical
        try:
            now = datetime.fromisoformat(previous["generated_at"])
        except (KeyError, ValueError):
            now = None
    k = aggregate(runs, last_sweep=last_sweep, previous=previous, now=now)
    (out_dir / KNOWLEDGE_JSON).write_text(json.dumps(k, indent=2, default=str), encoding="utf-8")
    (out_dir / KNOWLEDGE_MD).write_text(render_knowledge_md(k), encoding="utf-8")
    (out_dir / BRIEF_MD).write_text(render_brief_md(k), encoding="utf-8")
    log.info("research: knowledge built from %d runs -> %s", len(runs), out_dir)
    return k


def summary(data_dir: Optional[str | Path] = None) -> dict[str, Any]:
    """What ``GET /api/research/summary`` should return: ``knowledge.json['summary']`` + last report time."""
    k = load_knowledge(data_dir)
    if not k:
        return {"available": False, "runs": 0, "last_report_ts": None,
                "hint": "run: python -m tankerwatch.research sweep && python -m tankerwatch.research report"}
    return {"available": True, "last_report_ts": k.get("generated_at"), **k.get("summary", {})}


def recent_runs(limit: int = 100, data_dir: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """What ``GET /api/research/runs?limit=`` should return: the newest ``limit`` run records (no equity curves)."""
    runs = load_runs(research_dir(data_dir) / RUNS_FILE)
    limit = max(1, min(int(limit), 5000))
    return list(reversed(runs))[:limit]


__all__ = ["load_runs", "runs_digest", "aggregate_points", "robust_regions", "sensitivity", "by_scenario", "failures",
           "open_questions", "aggregate", "build", "load_knowledge", "summary", "recent_runs", "KNOWLEDGE_VERSION"]
