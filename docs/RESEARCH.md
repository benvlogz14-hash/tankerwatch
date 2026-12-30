# Research engine (`tankerwatch/research/`)

Ryan's request from SPEC.md Addendum 3: *thousands of simulations without spending AI tokens*. The engine
runs locally, deterministic per seed, with **no network and no Claude calls anywhere**, and distils what it
learns into three files a Claude session reads in one go instead of re-running anything.

## Proprietary note

`data/research/` is **git-ignored** (`.gitignore`, last line). The repo itself is public, so the knowledge
store (runs, KNOWLEDGE.md, BRIEF.md, knowledge.json, cached scenario frames) stays on the founders'
machines. Do not paste these files into issues, PRs or public chats. If the *method* should be proprietary
too, the owner flips the repo to private in GitHub settings (both collaborators keep access).

## Running it

```
python -m tankerwatch.research sweep                      # default grid, 200 runs, all cores, then report
python -m tankerwatch.research sweep --grid wide --runs 2000 --days 365 --seed 1 --jobs 8
python -m tankerwatch.research sweep --scenarios sim,stress --days 120 --runs 400
python -m tankerwatch.research sweep --scenarios bootstrap --runs 200   # needs real prices in the DB
python -m tankerwatch.research report                     # rebuild knowledge.json / KNOWLEDGE.md / BRIEF.md
python -m tankerwatch.research brief                      # print BRIEF.md (for a Claude session)
```

Options for `sweep`:

| flag | default | meaning |
|---|---|---|
| `--grid default\|wide` | `default` | parameter grid (4,608 vs 71,424 valid points) |
| `--runs N` | 200 | *minimum* total runs; `ceil(N / n_scenarios)` parameter points are sampled with `--seed` and every point is evaluated on every scenario, so the total is rounded up to a multiple of the scenario count (`--runs 0` means one point) |
| `--scenarios` | `sim,stress,bootstrap` | scenario kinds (bootstrap is skipped with a note until the DB holds >= 60 real `CL=F` closes) |
| `--days` | 120 | evaluation window in days |
| `--warmup` | 60 | extra history before the window (flow windows + lookback) |
| `--seed S` | 0 | sampling seed; sim fleets use seeds `S+1 .. S+sim-seeds` |
| `--sim-seeds` | 2 | number of simulated fleets |
| `--fleet` | 120 | ships per simulated fleet |
| `--jobs J` | all cores | worker processes (`spawn` context; `1` = inline) |
| `--data-dir` | `app.data_dir` | where `research/` lives |
| `--no-report` | | skip the knowledge rebuild after the sweep |

Progress: one line per 10 runs on stderr. Exit code 0; `3` if any run reported a rule violation (should
never happen); `2` if no scenario could be built. A 40-run, 60-day sweep on 2 cores takes ~9 s wall; the
default 200 runs x 120 days take ~20 s wall on 4 cores (0 rule violations in that run). The whole engine is pure Python/pandas.

Env var `TW_APP__DATA_DIR=/some/dir` redirects everything (same as the rest of the app).

## What the files mean

All under `<app.data_dir>/research/` (default `data/research/`):

| file | written by | content |
|---|---|---|
| `runs.jsonl` | `sweep` (append) | one JSON line per run: `run_id` (sha1 of scenario id + params + days: the same run always has the same id), `ts`, `git_sha`, `scenario {id, kind, name, seed, stress, note}`, `seed`, `params` (+ the resolved `weights` dict), `window {start, end, days, history_days}`, `metrics`, `rule_violations` (must be 0), `violations` (first 20, with rule + day + reason), `costs`, `elapsed_s` |
| `last_sweep.json` | `sweep` | summary of the last sweep incl. notes (e.g. "bootstrap skipped: 0 real closes") |
| `knowledge.json` | `report` | aggregation: `summary` (for the API), `counts`, `overall`, `robust_regions`, `sensitivity`, `scenarios`, `failures`, `open_questions`, `top_points`, `history` |
| `KNOWLEDGE.md` | `report` | the same as dated sections: Counts, Robust parameter regions, Sensitivity per parameter, By scenario, What failed and why, Open questions, Top parameter points, History |
| `BRIEF.md` | `report` | <= 2000 tokens for a Claude session: "here is what the engine already knows, do not re-run" |
| `cache/*.pkl` | `sweep` | materialised scenario feature frames (deterministic; safe to delete) |

`metrics` per run: `total_return`, `max_drawdown`, `sharpe` (daily, annualised x sqrt(252)), `hit_rate`
(winning round-trips / round-trips), `day_hit_rate`, `n_trades` (fills incl. trims), `round_trips`, `buys`,
`sells`, `trims`, `exposure` (mean invested fraction), `benchmark_return` (buy-and-hold the USO proxy),
`vs_benchmark` (= total_return - benchmark_return), `final_equity`, `min_equity`, `n_days`, `stale_days`.

`report` is idempotent: the same `runs.jsonl` rewrites identical files and adds no `history` entry; a changed
`runs.jsonl` appends one history row (ts, n_runs, digest, best params).

## What a run does (Addendum 3 rules, enforced and checked)

A run = one parameter point x one scenario frame. The frame is the live signal's daily feature frame
(`analytics.signals.build_frame`: laden bbl at sea, floating storage, loadings, discharges, flights, CL=F
close and the six trailing features). Every day `t` in the window the signal is computed from rows strictly
before `t` with `analytics.signals.signal_from_frame` (the same walk-forward construction as
`signals.backtest_frame`, whose `clamp(value, -1, 1)` long/short position rule is *not* used because it would
break R1/R2). The account then follows:

* **R1/R2** cash instrument, long-only, whole shares: traded instrument is a USO proxy = `WTI close × 1.1`
  (`sweeps.USO_PER_WTI`) less 8.8 % a year (`sweeps.ROLL_COST`), the average cost of the fund's monthly contract
  switch from April 2006 to April 2024. Real years varied widely, and holding pays this cost while cash does not, so part of any lead over holding is built in.
  Runs saved without `costs.roll_cost` used the old price and are left out of the findings. `value > entry_threshold` and feed fresh -> buy up to `max_gross_pct` of equity (`sizing`
  `binary` = full cap, `scaled` = cap x min(1, value)); `value < exit_threshold` -> sell everything to cash
  (after `hold_min_days`). A buy never spends more cash than there is.
* **R3** whole-account ceiling: grid values of `max_gross_pct` are <= 1.0 and hard-clamped; if a price move
  pushes exposure above the cap, the next day sells down to <= cap *before* anything else (a `trim`).
* **R4** equity cannot go negative by construction; checked every day anyway.
* **R5** stale feed (close unchanged for 3 days or missing) => no new entry.
* **R6** costs: 0.1 % fee + 0.05 % half-spread on every fill; benchmark = buy-and-hold the same proxy with
  the same costs over the same window.

After every day the engine re-checks R1 (cash >= 0, no shorts, gross <= equity), R3 (gross <= cap x equity),
R4 (equity > 0) and R5 (no entry on a stale day) and counts any breach in `rule_violations`.

### Grid (`sweeps.GRIDS`)

`weights_profile` (8 named weight vectors incl. sign flips: default, supply_heavy, storage_heavy,
momentum_heavy, no_momentum, flipped_supply, contrarian_momentum, equal), `lookback_days`, `entry_threshold`,
`exit_threshold` (< entry), `hold_min_days`, `max_gross_pct` (<= 1.0), `sizing`. The only trading-rule knob
that varies is `max_gross_pct`; everything else in R1-R5 is fixed.

### Scenarios (`scenarios.py`)

* `sim-sN`: the simulator's history backfill (`SimulatorConnector.backfill`, reused directly - never the live
  loop) for `warmup + days` days with seed N into a throw-away SQLite DB (db.py schema), read back as
  region_stats + prices + aircraft counts. Fixed end date `2026-12-01` so results never depend on the clock.
* `stress-gap_down-sN` (one-day gap of 10-30 %), `stress-vol_x3-sN` (daily vol x3 for 20 days),
  `stress-flat_feed-sN` (closes frozen for 15 days): built from the `sim` frame of the same seed, shocks
  inside the evaluation window, momentum recomputed. They exercise R3/R4/R5.
* `bootstrap-sN`: block bootstrap (10-day blocks) of the *real* daily `CL=F` closes in the main DB (rows whose
  `source != 'simulator'`). Price-only (ship features NaN -> only momentum can fire); this is R6's "price-side
  backtest over real prices". Skipped with a note until >= 60 real closes exist.

## How the app wires it in (status of the original integration hooks)

The research package touches no existing file; the app reaches it through `tankerwatch/api_research.py`
(routes) and `research/control.py` (controller, bound in `api.py` at start-up). Status of each hook:

1. **Config — do not add a `research:` section to `config.yaml`.** `config.DEFAULTS` has no `research` key
   and `config.validate_shape()` rejects unknown sections, so a `research:` block makes every Settings save
   and `PUT /api/config` fail. `sweeps.run_default()` falls back to 200 runs; the Simulation screen's form
   and the CLI (`--runs`) set the count per sweep.

2. **API — built** (`tankerwatch/api_research.py`: `GET /api/research/summary`, `GET /api/research/runs`,
   `POST /api/research/sweep`, `POST /api/research/pause`, `POST /api/research/stop`,
   `GET /api/research/status`). The original sketch, kept for the return shapes:
   ```python
   from .research import knowledge as research_knowledge

   @app.get("/api/research/summary")
   async def research_summary():
       # knowledge.json 'summary' + last report time; {"available": False, ...} before the first report
       return research_knowledge.summary()

   @app.get("/api/research/runs")
   async def research_runs(limit: int = 100):
       # newest `limit` records of runs.jsonl (no equity curves), max 5000
       return research_knowledge.recent_runs(limit=limit)
   ```
   Both are file reads only (fast, no DB). `summary()` returns `{"available": true, "last_report_ts": ...,
   "runs", "parameter_points", "scenarios", "scenario_kinds", "rule_violations", "median_vs_benchmark",
   "share_beating_benchmark", "median_max_drawdown", "best_params", "best_median_vs_benchmark",
   "best_std_vs_benchmark", "most_sensitive_param", "open_questions", "last_sweep_ts", "last_sweep_notes"}`.

3. **Scheduler — not built.** There is no nightly job; sweeps start from the Simulation screen or the CLI.
   If one is added later, gate it on a config key that is also added to `DEFAULTS`, e.g.:
   ```python
   if settings.get("research.nightly", False):
       from .research import knowledge as research_knowledge, sweeps as research_sweeps
       await asyncio.to_thread(research_sweeps.run_default)   # blocking: multiprocessing pool, ~1 min
       await asyncio.to_thread(research_knowledge.build)
   ```
   Run it once a day (e.g. 03:00 local). `run_default()` uses every core; keep it off the event loop
   (`asyncio.to_thread`) and never run two sweeps at once (they append to the same `runs.jsonl`).
   The app entry point must guard server start-up with `if __name__ == "__main__":` because the research
   pool uses the spawn context (workers re-import `__main__`); a script that starts the server at top level
   would be re-run by every pool worker.

4. **Research screen — built** as the **Findings** tab of the Simulation screen (`web/research.js`): KPI
   tiles from `/api/research/summary`, the run table from `/api/research/runs?limit=200`, and the plain
   warning that simulations on past or made-up prices do not predict profit.

## Controller (`research/control.py`): start / pause / stop from the API, live progress on the bus

The Simulation screen (SPEC.md "Simulation screen") drives sweeps through `tankerwatch/research/control.py`. It is the
one import Donald's `api_research.py` needs:

```python
from tankerwatch.research import control

control.bind(bus, loop, data_dir=None)   # once at start-up: the EventBus and the loop it lives on
sweep_id = control.start_sweep(grid="default", runs=200, days=120, scenarios="sim,stress", jobs=None)
control.pause(True) / control.pause(False)   # -> status()
control.stop()                                # -> status()
control.status()   # {running, paused, sweep_id, done, total, rate_per_min, eta_s, current: [...], last_error}
control.summary()            # == knowledge.summary()      (GET /api/research/summary)
control.recent_runs(limit)   # == knowledge.recent_runs()  (GET /api/research/runs)
```

* `start_sweep` runs `sweeps.run_sweep` in a background **daemon thread** (the sweep still uses its `spawn` pool
  internally) and returns at once; it raises `RuntimeError` while a sweep is running (two sweeps would append to the
  same `runs.jsonl`) and `ValueError` for an unknown grid / scenario kind. Extra keyword arguments (`seed`,
  `warmup_days`, `fleet_size`, `sim_seeds`) are passed through to `run_sweep` (tests use tiny fleets).
* **Pause** = finished work is kept and no new run is dispatched (runs already in flight finish and are recorded).
  **Stop** = the pool is terminated, the `runs.jsonl` lines already appended stay, then `knowledge.build()` runs so
  BRIEF.md reflects what finished. A sweep that runs to the end rebuilds the knowledge files too.
* `status().current` lists one short line per in-flight run (`<scenario id> | <profile> lb.. in.. out.. hold.. cap.. sizing`);
  `rate_per_min` / `eta_s` exclude paused time and are `null` before the first run finishes.
* Publishing happens from the sweep thread via `loop.call_soon_threadsafe(bus.publish_nowait, "research", payload)`,
  so `bind()` must receive the loop the bus lives on. Without `bind()` the controller still works, it just logs.

Bus payloads, topic `research` (all `json.dumps`-able; `t` is an ISO day, `v` equity in USD):

| event | fields |
|---|---|
| `sweep_started` | `sweep_id, total, grid, days, scenarios, benchmark: [[t, v], ...]` (<= 200 points: buy-and-hold USO proxy of the first scenario frame, starting cash 100 000, whole shares, the sweep's fee + half-spread) |
| `run_done` | `sweep_id, run_id, scenario, params` (grid keys only), `metrics: {total_return, max_drawdown, sharpe, vs_benchmark, n_trades}, equity: [[t, v], ...]` (<= 200 points), `done, total, rate_per_min, eta_s`. At most **10 per second**: runs finishing faster are batched into the same message under `runs: [{run_id, scenario, params, metrics, equity}, ...]` (the top-level fields are the first run of the batch, `runs` holds the *others*; absent when there is only one) |
| `paused` / `resumed` / `stopped` / `finished` | `sweep_id, done, total` (`finished`/`stopped` add `rule_violations`) |
| `error` | `sweep_id, message`; always followed by a terminal `finished`, and `status().last_error` keeps the message |

`sweeps.run_sweep` gained four optional, backward-compatible keyword arguments for this: `on_run(record)` (called
in the calling thread for every finished run with the `runs.jsonl` record plus an `equity_curve` that is *not* written
to the file), `on_dispatch(task)`, `pause_event` and `stop_event` (`threading.Event`). The pool is now fed with a
bounded number of in-flight runs (`2 x jobs`) through `apply_async` instead of `imap_unordered`, so a pause really
stops new work and a stop loses at most `2 x jobs` runs. `last_sweep.json` carries two new keys, `planned_runs` and
`stopped`. The CLI and `run_default()` are unchanged.

### Controller wiring (all built; kept as the reference for what the app does)

1. `tankerwatch/api.py` (or Donald's `api_research.py`) at start-up, after the bus exists and inside the running loop:
   ```python
   from .research import control as research_control
   research_control.bind(bus, asyncio.get_running_loop())      # data_dir defaults to app.data_dir
   ```
2. `WS_TOPICS` in `api.py` must include `"research"` so the WebSocket fan-out forwards the payloads above.
3. Routes: `POST /api/research/sweep {grid, runs, days, scenarios, jobs}` -> `{"sweep_id": control.start_sweep(...)}`
   (map `RuntimeError` to 409, `ValueError` to 400), `POST /api/research/pause {paused}` -> `control.pause(paused)`,
   `POST /api/research/stop` -> `control.stop()`, `GET /api/research/status` -> `control.status()`.
4. The nightly scheduler job should check `control.status()["running"]` before calling `run_default()` (never two
   sweeps at once), or simply go through `control.start_sweep()` itself.

Tests: `tests/test_research_control.py` (8 tests, ~5 s): helper curves, an end-to-end 6-run sweep with a fake bus
(benchmark + equity curves, finished, status running -> idle, files, summary/recent_runs), double start raises,
bad arguments fail before the thread starts, pause blocks dispatch and resume completes, stop on a 201-run pool
sweep ends early and still leaves `knowledge.json`, idle status shape.

## Reading the results honestly

* Simulated prices carry the simulator's own supply->price link (weak, 3-7 day lag). A parameter region that
  wins on `sim` has learned the simulator, not the market. Only `bootstrap` (real prices) and the live
  practice run (R6) can confirm anything.
* `vs_benchmark` compares against *holding USO*. A long-only cash strategy will lag buy-and-hold in steadily
  rising markets and beat it in gap-downs (it sits in cash). Look at `max_drawdown` alongside it.
* `max_gross_pct < 1.0` produces a trim fill on almost every up-day under R3 as written (no tolerance band);
  the knowledge report says so under "What failed and why". That is a finding about the rule, not a bug.
* Determinism: same seed + params => identical metrics; the test suite checks this from a fresh cache.

## Tests

`tests/test_research.py` (20 tests, ~12 s): grid constraints, seeded sampling, scenario construction and the
bootstrap skip note, bootstrap on fake "real" prices (simulator rows excluded, block structure preserved),
stress shocks confined to the evaluation window, rule checks + determinism of the backtest, R5 on a frozen
feed, degenerate frames, hard cap clamp, a 6-run end-to-end sweep in a temp data dir (< 60 s) producing
runs.jsonl / knowledge.json / KNOWLEDGE.md / BRIEF.md with zero violations, BRIEF.md under 2000 tokens, stress
runs never negative, idempotent report, CLI (`report`, `brief`, subprocess), and a source scan that forbids
AI/network imports in the package.
