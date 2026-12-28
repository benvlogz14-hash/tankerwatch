"""Markdown renderers for the knowledge store: ``KNOWLEDGE.md`` (full, dated sections) and ``BRIEF.md``
(<= 2000 tokens, written for a Claude session that should read it instead of re-running anything)."""
from __future__ import annotations

from typing import Any, Iterable

from .sweeps import PARAM_KEYS

BRIEF_MAX_CHARS = 7000   # ~1750 tokens at 4 chars/token, leaving headroom under the 2000-token budget


def _pct(x: Any) -> str:
    try:
        return f"{float(x):+.1%}"
    except (TypeError, ValueError):
        return "n/a"


def _upct(x: Any) -> str:
    """Unsigned percent for shares, drawdowns and hit rates."""
    try:
        return f"{float(x):.1%}"
    except (TypeError, ValueError):
        return "n/a"


def _num(x: Any, nd: int = 2) -> str:
    try:
        return f"{float(x):.{nd}f}"
    except (TypeError, ValueError):
        return "n/a"


def _params_inline(p: dict[str, Any] | None) -> str:
    if not p:
        return "n/a"
    return ", ".join(f"{k}={p[k]}" for k in PARAM_KEYS if k in p)


def _table(headers: list[str], rows: Iterable[list[Any]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


# --------------------------------------------------------------------------------------------------------------
# KNOWLEDGE.md
# --------------------------------------------------------------------------------------------------------------
def render_knowledge_md(k: dict[str, Any]) -> str:
    date = str(k.get("generated_at", ""))[:19].replace("T", " ")
    c = k.get("counts", {})
    o = k.get("overall", {})
    s = k.get("summary", {})
    parts: list[str] = []
    parts.append(f"# TankerWatch research knowledge\n\nGenerated {date} UTC from `runs.jsonl` (digest `{k.get('digest')}`). "
                 f"Proprietary: `data/research/` is git-ignored; do not paste this file into a public place.\n")
    parts.append("## How to read this\n\n"
                 "Every run = one parameter point x one scenario, evaluated with the Addendum 3 rules "
                 "(cash USO proxy, long-only, no leverage, whole-account cap, 0.1 % fee + spread). "
                 "`vs_benchmark` = strategy total return minus buy-and-hold of the same USO proxy over the same window. "
                 "Positive = the rules beat holding. `rule_violations` must be 0 everywhere.\n")

    parts.append(f"## Counts ({date})\n")
    parts.append(_table(["metric", "value"], [
        ["runs", c.get("runs", 0)], ["parameter points", c.get("parameter_points", 0)], ["scenarios", c.get("scenarios", 0)],
        ["runs by kind", ", ".join(f"{a}: {b}" for a, b in (c.get("by_kind") or {}).items()) or "-"],
        ["simulated fleet seeds", c.get("sim_seeds", 0)], ["rule violations (must be 0)", c.get("rule_violations", 0)],
        ["git shas", ", ".join((c.get("git_shas") or {}).keys()) or "-"], ["first / last run", f"{c.get('first_run_ts')} / {c.get('last_run_ts')}"],
        ["reports built", c.get("reports", 0)],
    ]))
    if o.get("n"):
        parts.append("\n### Overall\n")
        parts.append(_table(["metric", "value"], [
            ["median vs_benchmark", _pct(o.get("median_vs_benchmark"))], ["share of runs beating buy-and-hold", _upct(o.get("share_beating_benchmark"))],
            ["median total return", _pct(o.get("median_total_return"))], ["median buy-and-hold return", _pct(o.get("median_benchmark_return"))],
            ["mean Sharpe", _num(o.get("mean_sharpe"))], ["median max drawdown", _upct(o.get("median_max_drawdown"))],
            ["mean round-trip hit rate", _upct(o.get("mean_hit_rate"))], ["mean fills per run", _num(o.get("mean_n_trades"), 1)],
            ["mean trims per run", _num(o.get("mean_trims"), 1)], ["mean exposure", _upct(o.get("mean_exposure"))],
        ]))

    rr = k.get("robust_regions", {})
    parts.append(f"\n## Robust parameter regions ({date})\n\n{rr.get('criteria', '')}\n")
    pts = rr.get("points", [])
    if pts:
        parts.append(_table(["#", "params", "scenarios", "median vs_bh", "std", "worst", "Sharpe", "max DD", "hit", "trims"],
                            [[i + 1, _params_inline(p["params"]), p["n_scenarios"], _pct(p["median_vs_benchmark"]), _num(p["std_vs_benchmark"], 4),
                              _pct(p["min_vs_benchmark"]), _num(p["mean_sharpe"]), _upct(p["median_max_drawdown"]), _upct(p["mean_hit_rate"]),
                              _num(p["mean_trims"], 1)] for i, p in enumerate(pts)]))
        parts.append("\n### Which values dominate the robust set (lift = share in robust set / share in grid)\n")
        for key, rows in (rr.get("value_lift") or {}).items():
            if rows:
                parts.append(f"- **{key}**: " + "; ".join(f"{r['value']} x{r['lift']:.2f} ({r['n_robust']})" for r in rows[:4]))
    else:
        parts.append("_No runs yet._")

    sens = k.get("sensitivity", {})
    parts.append(f"\n## Sensitivity per parameter ({date})\n\nRanked by spread of the per-value median vs_benchmark.\n")
    for key in sens.get("ranked_by_spread", []):
        blk = sens["by_param"][key]
        parts.append(f"\n### {key} (spread {_upct(blk['spread'])}, best `{blk['best_value']}`)\n")
        parts.append(_table(["value", "runs", "median vs_bh", "beat bh", "mean Sharpe", "median max DD", "hit", "fills", "trims", "viol"],
                            [[r["value"], r["n"], _pct(r["median_vs_benchmark"]), _upct(r["share_beating_benchmark"]), _num(r["mean_sharpe"]),
                              _upct(r["median_max_drawdown"]), _upct(r["mean_hit_rate"]), _num(r["mean_n_trades"], 1), _num(r["mean_trims"], 1),
                              r["rule_violations"]] for r in blk["rows"]]))

    sc = k.get("scenarios", {})
    parts.append(f"\n## By scenario ({date})\n")
    if sc.get("by_name"):
        parts.append(_table(["scenario", "kind", "runs", "median vs_bh", "beat bh", "median return", "median bh", "mean Sharpe", "median max DD", "trims", "viol"],
                            [[n, v.get("kind"), v["n"], _pct(v["median_vs_benchmark"]), _upct(v["share_beating_benchmark"]), _pct(v["median_total_return"]),
                              _pct(v["median_benchmark_return"]), _num(v["mean_sharpe"]), _upct(v["median_max_drawdown"]), _num(v["mean_trims"], 1),
                              v["rule_violations"]] for n, v in sc["by_name"].items()]))

    f = k.get("failures", {})
    parts.append(f"\n## What failed and why ({date})\n")
    if f.get("rule_violation_runs"):
        parts.append(f"**{f['rule_violation_runs']} run(s) with rule violations** (examples):\n")
        for e in f.get("examples", []):
            parts.append(f"- `{e['run_id']}` {e['scenario']} {_params_inline(e['params'])}: {e['first']}")
    else:
        parts.append("- Rule violations: **none** across all runs (R1-R5 held in every simulation).")
    for w in f.get("why", []):
        parts.append(f"- {w}")
    for n in f.get("sweep_notes", []):
        parts.append(f"- Note from the last sweep: {n}")
    if f.get("worst_runs"):
        parts.append("\nWorst runs vs buy-and-hold:\n")
        parts.append(_table(["run", "scenario", "vs_bh", "params"], [[w["run_id"], w["scenario"], _pct(w["vs_benchmark"]), _params_inline(w["params"])]
                                                                        for w in f["worst_runs"]]))

    parts.append(f"\n## Open questions ({date})\n")
    qs = k.get("open_questions", [])
    parts.extend(f"{i + 1}. {q}" for i, q in enumerate(qs)) if qs else parts.append("_None generated._")

    tp = k.get("top_points", [])
    if tp:
        parts.append(f"\n## Top parameter points ({date})\n")
        parts.append(_table(["params", "scen", "median vs_bh", "std", "worst", "Sharpe", "max DD", "fills"],
                            [[_params_inline(p["params"]), p["n_scenarios"], _pct(p["median_vs_benchmark"]), _num(p["std_vs_benchmark"], 4),
                              _pct(p["min_vs_benchmark"]), _num(p["mean_sharpe"]), _upct(p["median_max_drawdown"]), _num(p["mean_n_trades"], 1)] for p in tp]))

    ls = k.get("last_sweep", {})
    if ls:
        parts.append(f"\n## Last sweep\n\n`{ls.get('ts')}` grid `{ls.get('grid')}`, {ls.get('runs')} runs, {ls.get('days')} eval days "
                     f"(+{ls.get('warmup_days')} warm-up), seed {ls.get('seed')}, {ls.get('jobs')} job(s), fleet {ls.get('fleet_size')}, "
                     f"{ls.get('elapsed_s')} s.")
    hist = k.get("history", [])
    parts.append("\n## History\n")
    parts.append(_table(["report", "runs", "violations", "best median vs_bh", "best params"],
                        [[h.get("ts"), h.get("n_runs"), h.get("rule_violations"), _pct(h.get("best_median_vs_benchmark")), _params_inline(h.get("best_params"))]
                         for h in hist]))
    return "\n".join(parts) + "\n"


# --------------------------------------------------------------------------------------------------------------
# BRIEF.md
# --------------------------------------------------------------------------------------------------------------
def render_brief_md(k: dict[str, Any]) -> str:
    s = k.get("summary", {})
    c = k.get("counts", {})
    o = k.get("overall", {})
    rr = k.get("robust_regions", {})
    sens = k.get("sensitivity", {})
    sc = k.get("scenarios", {})
    f = k.get("failures", {})
    date = str(k.get("generated_at", ""))[:16].replace("T", " ")
    lines: list[str] = []
    lines.append(f"# TankerWatch research BRIEF ({date} UTC)")
    lines.append("")
    lines.append("Read this instead of re-running sweeps. It was produced locally by `python -m tankerwatch.research` with zero AI "
                 "tokens from `data/research/runs.jsonl` (git-ignored, proprietary). Full detail: `KNOWLEDGE.md` / `knowledge.json`.")
    lines.append("")
    lines.append("## What the engine already knows")
    if not c.get("runs"):
        lines.append("- No runs yet. Run `python -m tankerwatch.research sweep` then `report`.")
        return "\n".join(lines) + "\n"
    lines.append(f"- {c['runs']} runs over {c['parameter_points']} parameter points x {c['scenarios']} scenarios "
                 f"({', '.join(f'{a} {b}' for a, b in (c.get('by_kind') or {}).items())}); {c.get('sim_seeds', 0)} sim seed(s); "
                 f"rule violations: **{c.get('rule_violations', 0)}**.")
    lines.append(f"- Rules tested: cash USO proxy (1.1 x WTI), long-only, go-to-cash when bearish, no leverage, whole-account cap <= 100 %, "
                 f"R3 trim next day, R5 no entry on a stale feed, 0.1 % fee + 0.05 % half-spread per fill.")
    lines.append(f"- Overall: median vs buy-and-hold {_pct(o.get('median_vs_benchmark'))}, {_upct(o.get('share_beating_benchmark'))} of runs beat holding, "
                 f"median max drawdown {_upct(o.get('median_max_drawdown'))} (buy-and-hold median return {_pct(o.get('median_benchmark_return'))}), "
                 f"mean Sharpe {_num(o.get('mean_sharpe'))}, round-trip hit rate {_upct(o.get('mean_hit_rate'))}, {_num(o.get('mean_trims'), 1)} trims/run.")
    for kind, v in (sc.get("by_kind") or {}).items():
        lines.append(f"- {kind}: {v['n']} runs, median vs_bh {_pct(v['median_vs_benchmark'])}, beat bh {_upct(v['share_beating_benchmark'])}, "
                     f"median max DD {_upct(v['median_max_drawdown'])}, violations {v['rule_violations']}.")
    lines.append("")
    lines.append("## Robust parameter region (top decile by median vs_bh across scenarios, low variance)")
    pts = rr.get("points", [])[:5]
    if pts:
        for p in pts:
            lines.append(f"- {_params_inline(p['params'])} -> median {_pct(p['median_vs_benchmark'])}, std {_num(p['std_vs_benchmark'], 3)}, "
                         f"worst {_pct(p['min_vs_benchmark'])}, Sharpe {_num(p['mean_sharpe'])}, DD {_upct(p['median_max_drawdown'])} ({p['n_scenarios']} scen)")
        lifts = []
        for key, rows in (rr.get("value_lift") or {}).items():
            if rows and rows[0]["lift"] >= 1.2:
                lifts.append(f"{key}={rows[0]['value']} (x{rows[0]['lift']:.1f})")
        if lifts:
            lines.append(f"- Over-represented values: {', '.join(lifts)}.")
    else:
        lines.append("- Not enough multi-scenario points yet.")
    lines.append("- Caveat: this region is picked on the same runs it is scored on (in-sample selection), so its numbers are optimistic; confirm on unseen seeds (--seed) or real prices before trusting them.")
    lines.append("")
    lines.append("## Sensitivity (spread of median vs_bh across a parameter's values; best value)")
    for key in sens.get("ranked_by_spread", [])[:7]:
        blk = sens["by_param"][key]
        lines.append(f"- {key}: spread {_upct(blk['spread'])}, best `{blk['best_value']}`")
    lines.append("")
    lines.append("## What failed")
    if f.get("rule_violation_runs"):
        lines.append(f"- {f['rule_violation_runs']} run(s) violated a rule - see KNOWLEDGE.md before trusting anything.")
    else:
        lines.append("- No rule violations in any run; equity never went negative; stale feeds never produced an entry.")
    for w in (f.get("why") or [])[:3]:
        lines.append(f"- {w}")
    for n in (f.get("sweep_notes") or [])[:2]:
        lines.append(f"- {n}")
    lines.append("")
    lines.append("## Open questions (do not answer by re-running; propose new scenarios/grids instead)")
    for q in (k.get("open_questions") or [])[:6]:
        lines.append(f"- {q}")
    lines.append("")
    lines.append("## Do not re-run")
    ls = k.get("last_sweep", {})
    lines.append(f"- Last sweep: {ls.get('ts')} grid `{ls.get('grid')}`, {ls.get('runs')} runs, {ls.get('days')}-day windows, seed {ls.get('seed')}. "
                 f"Runs are deterministic per seed: the same grid+seed reproduces these numbers exactly. New evidence needs a new seed, "
                 f"a new grid, more days, or real prices (bootstrap).")
    text = "\n".join(lines) + "\n"
    if len(text) > BRIEF_MAX_CHARS:
        text = text[:BRIEF_MAX_CHARS - 40].rstrip() + "\n\n_(truncated to stay under 2000 tokens)_\n"
    return text


__all__ = ["render_knowledge_md", "render_brief_md", "BRIEF_MAX_CHARS"]
