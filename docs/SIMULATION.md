# Simulation controls (`tankerwatch/api_sim.py`)

Backend for the Simulation screen (SPEC.md "Simulation screen"): speed, pause and status of the offline fleet
simulator, plus the `sim` bus/WebSocket topic. The replay endpoints of "Replay training mode" live in
`tankerwatch/api_replay.py` (`docs/REPLAY.md`); `status.replay` carries the running replay's status or `null`.

The module is self-contained: it never edits `api.py`, `scheduler.py` or `simulator.py`. It finds the
`SimulatorConnector` in `app.state.scheduler.connectors["simulator"]` and assigns its `speed_factor`
attribute, which the simulator's `run()` loop reads on every 1 s real tick (`sim_dt = speed_factor * 60 *
TICK_REAL_SECONDS`), so a change applies on the next tick with no restart.

## Integrator hooks

Either call the one-liner (works before *or* after the static mount; it moves `Mount` routes back to the end
of the route table so `/api/sim/*` is matched first, and extends `WS_TOPICS` in place):

```python
# tankerwatch/api.py, inside create_app() — anywhere after `app = FastAPI(...)`
from . import api_sim
api_sim.install(app)
```

or do the two steps by hand, like the other screen routers:

```python
# tankerwatch/api.py
from . import api_sim
WS_TOPICS = {"position", "static", ..., "log"} | api_sim.SIM_TOPICS      # module level
...
app.include_router(api_sim.router)                                       # before app.mount("/", StaticFiles(...))
```

Optional, recommended:

* **Apply the stored speed at boot.** The factor set through the API is persisted in kv `sim:speed`. It is
  applied lazily on the first `/api/sim/*` request after a restart; to apply it as soon as the simulator is
  up, add after `await sched.start()` in the lifespan: `await api_sim.restore_persisted(app)`.
* **Scheduler job cadence.** `Scheduler.interval()` converts the simulated cadence of region stats / signal /
  equity jobs to real seconds using `Scheduler.sim_speed_factor()`, which reads *config*
  `connectors.simulator.speed_factor`, not the live knob. If the jobs should follow the slider, change that
  method to prefer the live connector:
  `conn = self.connectors.get(SIMULATOR); live = getattr(conn, "speed_factor", 0) or 0; return max(1e-6, live or <config value>)`.
  Not required for correctness (jobs just run at the configured cadence).
* **Position batch thinning** at speed > ×60 (SPEC rule: at most 10 position batches per real second) is a
  simulator/WS concern and is not part of this module.

## Endpoints

All three answer the same status document (below). Controls answer **409** when `data_mode` is not
`simulation` and **503** when the simulator module was skipped by the scheduler; `GET /status` always answers
200 (with `available: false`, `factor: null` when there is no simulator).

| method | path | body | notes |
|---|---|---|---|
| GET | `/api/sim/status` | – | current state; also records a pace sample |
| POST | `/api/sim/speed` | `{"factor": number}` | positive finite number, **clamped** to `[1, 600]` (0.25 → 1, 1000 → 600). `0`, negative, NaN, ±Infinity, null or a non-number → **422**. Sets the connector's `speed_factor` live, persists kv `sim:speed`, publishes `sim {event: "speed"}`. While paused the new factor is stored and applied on resume (the simulator stays paused). |
| POST | `/api/sim/pause` | `{"paused": bool}` | pause: stores the current factor in kv `sim:speed`, sets `speed_factor = 0.0`, kv `sim:paused = "1"`, publishes `sim {event: "paused"}`. resume: restores kv `sim:speed` (default 60), kv `sim:paused = "0"`, publishes `sim {event: "resumed"}`. Idempotent (no event when the state does not change). |

### Status document

```json
{
  "data_mode": "simulation",
  "available": true,
  "running": true,
  "paused": false,
  "factor": 60.0,
  "measured_sim_s_per_real_s": 3555.5,
  "pace_source": "measured",
  "simulated_clock": "2026-12-28T19:46:11.390927+00:00",
  "sim_time": "2026-12-28T19:46:11.390927+00:00",
  "real_ts": "2026-12-28T13:46:11.390927+00:00",
  "clock_offset_s": 21594.6,
  "vessels": 420,
  "min_factor": 1.0,
  "max_factor": 600.0,
  "replay": {"replay_id": null, "clock": "2026-12-28T19:46:11.390927+00:00", "start": null, "end": null, "speed": null, "pct": null}
}
```

* `running` — the connector's supervise task is alive (its `run()` loop ticks). With `TW_APP__NO_SCHEDULER`
  the connector exists but `running` is `false`.
* `paused` — derived from the live connector (`speed_factor <= 0`), never from kv, so it is always truthful.
* `factor` — the speed knob. While paused it is the factor that will apply on resume (kv `sim:speed`).
* `measured_sim_s_per_real_s` — simulated seconds per real second measured over the last ~5 real seconds
  from `models.utcnow()` samples against `time.monotonic()` (a 1 Hz background sampler starts on the first
  `/api/sim/*` request; every status call adds a sample too). `0` while paused or when the loop is not
  running. `pace_source` says what the number is: `measured`, `nominal` (`factor * 60`, until two samples
  ≥ 0.2 s apart exist, e.g. right after resume), `paused`, `stopped`.
* `simulated_clock` / `sim_time` (alias, as in SPEC) — `models.utcnow()`; `real_ts` — wall clock;
  `clock_offset_s` — `models.clock_offset()`.
* `vessels` — `len(connector.fleet)`.
* `replay` — `{replay_id: null, ...}` when nothing replays. kv `sim:replay` (a JSON object) overrides any
  key, so the replay commit only has to maintain that key (or replace this block).

## Bus / WebSocket topic `sim`

Delivered individually on `/ws` (not batched) once `SIM_TOPICS` is in `WS_TOPICS`; the `hello` frame then
lists `sim` in `topics`.

```json
{"topic": "sim", "data": {"event": "speed",   "factor": 600.0, "paused": false, "sim_time": "...", "measured_sim_s_per_real_s": 3525.1}}
{"topic": "sim", "data": {"event": "paused",  "factor": 600.0, "paused": true,  "sim_time": "...", "measured_sim_s_per_real_s": 0.0}}
{"topic": "sim", "data": {"event": "resumed", "factor": 600.0, "paused": false, "sim_time": "...", "measured_sim_s_per_real_s": 36000.0}}
```

The SPEC's per-tick `sim {sim_time, factor, paused}` heartbeat is not emitted by this module (the simulator
would have to publish it from its loop, or the screen polls `/api/sim/status` at 1 Hz, which also feeds the
pace meter). If the integrator adds it to `SimulatorConnector._loop`, the topic name and keys above are the
ones to reuse.

## Pause without a simulator flag: why `speed_factor = 0` is safe

Checked in `tankerwatch/ingest/simulator.py` (`run()` / `_loop()` around lines 1389–1480, `advance` /
`_emit_count` / `step` around 1051–1080, `_advance_ship` 897–995, `_advance_aircraft` 997–1050,
`PriceModel.tick` 508–512):

* `_loop`: `sim_dt = self.speed_factor * 60.0 * TICK_REAL_SECONDS` → `0.0`. `advance_ships_only(0)` adds
  `timedelta(0)` to `sim_time` and calls `_advance_ship(ship, 0.0)`; the only divisions there are by
  constants (`dt_h / 24`, `dt_h / (24 * 2.5)`) and `math.sqrt(dt_h / 24)` → 0. `set_clock_offset(sim_time -
  realnow())` keeps publishing a frozen simulated clock (so `clock_offset_s` shrinks by one second per real
  second while paused — expected).
* `_emit_count(real_seconds)`: `frac = (speed_factor / 60) / 6 * real_seconds` → 0, `max(1, …)` → one ship
  still reports its (unchanged) position each tick. Harmless; a position row per real second with a constant
  timestamp.
* `emit_aircraft(air_sim_accum)` with accumulator 0: `if sim_dt_seconds:` skips the advance;
  `_advance_aircraft(0)` would in any case only multiply/divide by constants (`dt_s / 3600`, `/ 1852`).
* `PriceModel.tick(ts, 0)`: `frac = max(sim_dt_seconds, 1.0) / 86400` — a floor of one simulated second of
  diffusion per price tick (every 10 real s), i.e. negligible price noise while paused, no division by zero.
* `emit_daily` only fires when the date changes, which it cannot while frozen. kv `sim:clock` keeps being
  written with the frozen time.

**No division by `speed_factor` or by `sim_dt` exists**, so no guard is needed in the simulator and pause
uses exactly `0.0`. `tests/test_api_sim.py::test_pause_with_speed_factor_zero_is_safe_for_simulator_math`
exercises the pure step functions with `sim_dt = 0` so a future refactor that introduces a division fails CI.

A pause does **not** survive a restart: the connector always starts at its configured factor (then the stored
kv `sim:speed` is applied, see hooks). kv `sim:paused` is informational.

## Tests

`tests/test_api_sim.py` (21 tests, ~1 s): install/topic registration and mount ordering, status fields and
types, replay kv passthrough, clamping and persistence, 422 domain checks, 409 in live mode, 503 without the
simulator, pause/resume store-and-restore (including a speed change while paused), simulator math with
`sim_dt = 0`, `PaceMeter` unit tests, measured pace through the API with a fake live loop, `sim` frames on
`/ws` and on a raw bus queue, and `restore_persisted`.

```
TW_APP__DATA_DIR=/tmp/tw-sim TW_APP__NO_SCHEDULER=true python -m pytest tests/test_api_sim.py -q
```

Verified live as well (headless boot with the real simulator): ×1 measured ≈ 3 555 sim s per real s, ×600
≈ 35 244, pause froze `simulated_clock`, resume returned to ×600.
