# Data modes, the clock cap and replay training mode

Builder B's part of the rules-engine commit (SPEC.md Addendum 3, Donald's findings 1, 2 and 5). The code
lives in `tankerwatch/db.py`, `tankerwatch/models.py`, `tankerwatch/replay.py`, `tankerwatch/api_replay.py`,
`tankerwatch/scheduler.py`, `tankerwatch/ingest/simulator.py` and `tankerwatch/ingest/prices.py`.

## Data modes: one database per mode

The SQLite file is **`<app.data_dir>/tankerwatch-<data_mode>.sqlite`**: `tankerwatch-simulation.sqlite`,
`tankerwatch-live.sqlite`, `tankerwatch-hybrid.sqlite` (`db.db_path_for_mode(mode)`). A synthetic fleet and
synthetic prices never share a file with real AIS/Yahoo/EIA history, so `data_mode: live` starts from real
data only and the research engine's bootstrap scenarios can tell real closes from simulated ones.

- **Migration.** A `tankerwatch.sqlite` from a build before this one held simulated data; on first start it is
  renamed to `tankerwatch-simulation.sqlite` (with its `-wal`/`-shm` side files) when that file does not exist
  yet, and a WARNING line says so. Nothing is copied or deleted; an existing per-mode file is never overwritten.
- **Switching at runtime.** `PUT /api/config {"data_mode": "live"}` restarts the connectors
  (`Scheduler.restart()`); that path now calls `Scheduler.apply_data_mode_db()`, which re-points the shared
  `Database` object *in place* (`Database.switch_mode(mode)`: close, new path, connect, migrate). Every holder
  of the instance (`app.state.db`, `get_db()`, the scheduler, the bot, the paper broker) follows without being
  told. The bot's paper books were replayed from the old file, so the scheduler calls `bot.rebuild_broker()`
  afterwards; a running replay is stopped first. `/api/status` reports the open file under `scheduler.db`.
- **CLI.** `python app.py --mode live` writes `TW_DATA_MODE=live`, so the launcher opens the live file and logs
  `database: .../tankerwatch-live.sqlite`.
- **Tests / tools** that pass an explicit path (`Database(tmp / "x.sqlite")`) are unaffected: `mode` is `None`
  and no migration runs. `Database(mode="live")` opens another mode's file deliberately.
- The research engine's bootstrap scenarios read real closes from the per-mode files:
  `tankerwatch/research/__init__.py::main_db_path()` returns `tankerwatch-live.sqlite`, else
  `tankerwatch-hybrid.sqlite`, else the legacy `tankerwatch.sqlite`; never the simulation file.

## The read cap: nothing after the clock is ever read

`models.read_cap()` returns the simulated/replay clock (`utcnow()`; one cheap call per query). **Every
time-series read in `db.py` ignores rows with `ts > read_cap()`**: `latest_positions`, `track`,
`positions_between` (end clamped), `latest_cargo`, `cargo_history`, `list_aircraft`, `aircraft_count_history`,
`prices`/`latest_price`, `price_bars_between`, `daily_closes` (end clamped), `signals`, `region_stats`. So a
simulator or a replay that has rows ahead of the clock can never leak the future to analytics, the signal, the
bot, the briefing or the UI, and a replay's charts stop at the replay clock.

Deliberately **not capped**:

- `vessels` statics (`get_vessel`, `list_vessels`): reference data with no history to hide. During a replay the
  statics carry a recent `updated_at`; capping them would blank every vessel's dimensions and class, which the
  cargo physics and the briefing need to interpret the replayed positions. The API hides what *is* voyage data,
  though: while the app clock is behind real time `GET /api/vessels` and `/api/vessels/{mmsi}` answer `destination`
  and `eta` as `null` (`hidden_during_replay: true`) and `updated_at` no later than the clock (`api.py::_blind_statics`).
- the order/fill ledger (`orders`, `fills`): the paper broker rebuilds every book from *all* stored fills at
  connect; hiding "future" fills would corrupt cash and positions. Replay scoring filters by `replay_id` **and**
  by time (`ts <= clock`, findings 1-3). **Display reads are capped anyway:** `GET /api/trading/orders` and `/fills`
  pass `upto=read_cap()` to `db.orders` / `db.fills` while the app clock is behind real time, and `db.equity_curve()`
  (the Paper Desk's curve) is always `ts <= read_cap()` and partitioned by `replay_id` (findings 3 and 8); the
  broker's rebuild and `equity_between` (scoring) never use those paths.
- `price_span()` (MIN/MAX timestamps, no values) and `price_bars_between(..., uncapped=True)`, which exist for
  the replay driver only: it must pre-load the bars it is about to play. Nothing else may use them.
- `kv`.

Writes are never capped. Analytics computed *during* a replay (region stats, signal, equity snapshots) carry
the replay clock as their `ts`, which is what makes the bot's and Donald's replay equity scorable.

### `realnow_capped()`

`models.realnow_capped()` is `min(realnow(), utcnow())`: the wall clock, but never past the simulated/replay
clock. Modules that decide *what the user may see* from the wall clock should use it so a replay in the past
hides later items:

- `tankerwatch/analytics/news.py` (Donald's news reader: "items in the last 24 h", `latest_ts`, freshness) —
  not on this branch; when it lands, replace `realnow()` with `realnow_capped()` wherever it decides which
  items are "recent" or stamps `latest_ts`, e.g. `cutoff = realnow_capped() - timedelta(hours=24)` and
  `items = [i for i in items if cutoff <= i.ts <= realnow_capped()]`, so a replay in the past hides later news;
- the fallback briefing (`analytics/briefing_fallback.py`) caps its raw `MAX(ts)` reads on `positions` and
  `region_stats` at `read_cap()` too, so a briefing built during a replay sees only the replayed past;
- the briefing's "as of" and freshness checks if they ever compare against `realnow()`;
- any "today" / market-hours decision in the Paper Desk or Markets code.

Uptime, rate limits against real APIs, log stamps and the scheduler's real-second cadence keep `realnow()`.

## Replay training mode

A blind walk-forward replay of stored history (`tankerwatch/replay.py`, routes in `api_replay.py`). Real
history means Yahoo/EIA bars and AIS positions recorded by the live connectors; in simulation mode the stored
simulator history replays just the same, which is how it is tested offline.

### API

| Route | Body / result |
|---|---|
| `POST /api/sim/replay` | `{start: "YYYY-MM-DD" or ISO, end?: same, speed: 1..600, symbols?: [...]}` → the session status incl. `replay_id`. `speed` is **simulated minutes per real second** (the simulator's unit; ×600 = 10 simulated hours per real second). Default symbols `USO, BNO, CL=F, BZ=F`; default `end` = end of stored history, at most 365 days. |
| | **409** while `trading.live_enabled` is true or another replay runs; **422** when the stored history does not cover `start` (the detail names the earliest available day) or holds no bars in the window; 400 for a bad date. The busy guard is **atomic** (founders audit BR-1): a second start arriving while the first one is still preparing (its coverage check and bar pre-load await the database) is refused too, and `start_session()` re-checks after `prepare()`, so one session ever owns the clock. |
| `GET /api/sim/replay/status` | the running (else the last) session: `{replay_id, status, running, final, start, end, ended_at, speed, clock, pct, mode, waiting, hold_clock, step_target, steps, day, symbols, bars_total, bars_published, positions_published, signals_published, started_real, finished_real, history: {earliest, latest}}` |
| `POST /api/sim/replay/stop` | stop **every** running session (normally one; 404 when none). `replay.stop_active()` and `running_sessions()` do the same from code, so no session can survive a stop and keep driving the clock (BR-1) |
| `GET /api/sim/replay/{id}` · `POST /api/sim/replay/{id}/stop` | one session (also after a restart, from kv `sim:replay:<id>`) |
| `GET /api/sim/replay/{id}/score` | scoreboard, below (incl. `notes`); works on a running replay too (`final: false`, "so far" to the clock; never 409) |
| `POST /api/sim/replay/{id}/step` · `POST /api/sim/replay/{id}/note {account, text}` | step mode, next section |
| `POST /api/sim/speed {factor}` · `POST /api/sim/pause {paused}` · `GET /api/sim/status` | fleet-simulator controls (`api_sim.py`, see "Simulator clock protocol"); 409 while a replay owns the clock |
| `POST /api/connectors/{name}/start` · `.../stop` | **409 while a replay runs** (BR-2): a connector (re)started under a replay would take the clock back and write/publish present-day rows into the blind window. `test` stays allowed. |

### Step mode and decision notes (Donald's #19, SPEC 02:25 UTC)

`POST /api/sim/replay {start, end?, mode: "step", symbols}` starts a replay whose clock **holds** (`waiting: true`,
`clock` unchanged, nothing published) until `POST /api/sim/replay/{id}/step`. **Hold points are end-of-day instants**
(Donald's PR #20, finding 4b): the start hold is **23:59:59 UTC of the start day** (`hold_clock`; the whole start day
is visible, incl. its daily bar, which is stamped 23:59:59 since finding 4a), and a step plays exactly one trading day:
to 23:59:59 of the first day after the clock that has a stored bar (days without a bar — weekends, holidays — are
skipped), at ×600 = ~2.4 real seconds, then holds again (`sim` events `replay_step` → `replay_tick`… →
`replay_waiting`). An order placed at a hold rests and fills at the next day's bar (the first bar strictly after the
decision). A step is refused with **409** and a plain message while there is no `donald` note **stamped with the
current hold clock** (`has_note_at_hold`: the exact instant, not the date — finding 6; notes carry the hold clock, so
a note written at this hold always matches and a note from an earlier hold never does), or while the day is still
playing, or on a free-running replay. `POST /api/sim/replay/{id}/note {account, text}` appends a row to
`replay_notes(replay_id, ts, account, text)` stamped with the **replay clock** (`db.add_replay_note`; there is no
update or delete), 422 on empty text, 409 once the replay is over; `/score` returns `notes: [{ts, account, text}]`.
The status carries `mode: free|step`, `waiting`, `hold_clock`, `step_target`, `steps`, `day`, `final`, `ended_at`.
**A hold is exact** (finding 8): the offset clock (`utcnow()`) keeps drifting forward in real time between the
driver's ticks (up to `TICK_REAL_SECONDS`), so at every hold the session pins `models.read_cap()` at the hold clock
(`set_read_cap_pin`; cleared when the clock moves again and when the replay ends) and a replay fill plus its equity
snapshot are stamped with the bar they were taken at (`fills.ts == fills.bar_ts`). Nothing stamped after 23:59:59
is readable while the clock officially holds there. **`models.utcnow()` holds at the pin too** (BR-6): every "as of"
stamp a route puts in its reply (briefing, portfolio, cargo summary, signal features, `/api/status.ts`) is the hold
instant itself, never a few milliseconds past it, so `utcnow() == read_cap()` at a hold; `realnow()` keeps the wall clock. The session is registered as the active replay
(`current_id()`) before its first publish, so the bot reacting to the start-hold signal trades the replay book.
`GET /api/sim/replay/{unknown}` answers 404 with detail `"no replay with id <id>"` (never the bare "Not Found").
Protocol: `docs/REPLAY-PROTOCOL.md` (Donald).

**Analytics at the clock (finding 11).** The scheduler computes fleet totals and the composite score on real-time
timers, so during a replay (a day in 2.4 s) they went stale and the briefing said NOT READY. The session now
recomputes them itself, as-of the replay clock, **at every hold point (the start included) and in free mode at least
once per simulated day**, before `waiting` turns true and before `replay_waiting` is published:
`analytics.fleet.compute_region_stats(db, now=clock)` (rows stamped at the clock, read through the capped `db`),
then `analytics.signals.compute_signal(db, now=clock)` (`now=` added for this: the row sits exactly at the hold, never
a few ms ahead of the capped reads), then `region_stats` (the rows) and `signal` go out on the bus (the signal once:
the driver does not re-publish a signal it computed itself as stored history). A failing analytics module is logged
and the replay goes on. Verified on the simulated 60-day history: `GET /api/trading/briefing?symbol=USO` is
`ready: true` at the start hold and at every step (regions/price/signal ≈ 0.2 s old; finding 9).

**Fills at the next bar** (SPEC (e), rule agreed with Donald): while `replay.current_id()` is set, the paper
broker (`trading/paper.py`) does not fill a market order at the current mark. It passes R1–R3 against the current
mark, is stored as `submitted` with the note `awaiting next replay bar` and rests in the book; the bot forwards
every published bar as `PaperBroker.mark(symbol, close, ts=bar.ts)` and the order fills at the first bar with
`bar.ts > order.ts` (strictly after the decision, never a price already shown), slipped one tick against the
trader, the cash/short checks run again at fill time, and the fill records the bar in `Fill.bar_ts`
(`fills.bar_ts`). In step mode the trader decides while the clock holds, so the next bar is the first bar of the
next stepped day. Outside a replay market orders fill at the mark as before. **A replay order still resting when
the replay ends (done or stopped) is cancelled** (finding 10): the session runs the end hooks registered with
`replay.register_end_hook(async fn(session))` (the paper broker's `on_replay_end` cancels its in-memory resting
orders) and then sweeps the `orders` table itself (`db.cancel_replay_orders(replay_id)` when present, else row by
row): status `cancelled`, note `… | replay ended`, an `order` event per cancelled order. The broker also refuses to
fill any order whose `replay_id` differs from the current replay (`None` outside a replay), so nothing left over
from a replay can fill at a practice price.

**Books per replay (finding 3).** The paper broker keeps one book per `(account, replay_id)`: during a replay every
account (bot, jeffrey, donald, any) trades a fresh book with `trading.starting_cash` and no positions; the practice
books (`replay_id` NULL) are untouched and come back when the replay ends. The session exposes the id as
`replay.current_id()` / `ReplaySession.id`; `db.upsert_order`, `db.add_fill` and `db.add_equity` stamp it, and the
ledger reads (`db.orders/fills/equity_curve/equity_between`) take `replay_id` (default: the active book). Scoring
reads only this replay's fills and equity rows.

### What a session does

1. Guards, coverage check (`db.price_span`), pre-load of the bars in the window (uncapped read). In step mode the
   clock is placed at the start hold (23:59:59 of the start day) and the analytics are recomputed at it before the
   start returns (finding 11).
2. Records kv `sim:replay` and `sim:replay:<id>` (`{replay_id, start, end, speed, started_real, status, ...}`,
   refreshed every 2 s and on finish).
3. Takes the clock: remembers the offset in force, tells a running simulator to `release_clock()` (its speed
   goes to 0 and its loop stops touching the offset; see below) and calls `models.set_clock_offset(start - realnow())`,
   so `utcnow() == start` everywhere.
4. Drives the clock every 0.25 real seconds by `speed × 60 × elapsed` seconds, clamped to `end`. As the clock
   passes each stored bar it is **re-published on the bus topic `price` as the very `PricePoint` the prices
   connector would have published** (so the Markets screen, the paper broker's marks and the bot see it live, in
   timestamp order, never beyond the clock); stored positions in `(previous clock, clock]` go out on `position`
   (batched, ≤ 10 batches per real second) and stored signals on `signal`, so the bot's account runs the same
   replay. Every tick publishes `sim` `{event: 'replay_tick', replay_id, clock, pct, speed, start, end, status}`
   (`replay_started`, `replay_done`, `replay_stopped`, `replay_error` bracket it).
5. Orders placed meanwhile get `orders.replay_id` (and fills `fills.replay_id`): `db.upsert_order` /
   `db.add_fill` stamp `replay.current_id()` when the caller left the field `None`, and a later status update
   never wipes it. The risk engine makes them paper-only (R1–R4); the replay itself places nothing.
6. On `end`, stop or error: `ended_at = clock` is recorded (finding 2), the replay's resting orders are cancelled
   (finding 10), the clock goes back to what it was — the simulator's own persisted `sim_time` (and its speed is
   restored) when it runs, else the previous offset — the kv record (incl. `ended_at`, `hold_clock`, `final`) and a
   final `sim` frame are written, and `current_id()` is `None` again.

The scheduler stops a running replay before a connector restart or shutdown; the prices connector stores but
does **not** publish while a replay runs (and never publishes a bar newer than `read_cap()`). A `SimulatorConnector`
whose `run()` starts while it does not own the clock (`owns_clock` false: a replay holds it) neither writes the
offset nor sweeps/publishes the fleet at t0, and its `finally` leaves the offset alone; it stands still until
`reclaim_clock()` (BR-2).

Two scheduler/simulator details the trading rules rely on:

- **R6 real-day counter.** `Scheduler.count_real_day()` runs as job `_job_practice` every 10 real minutes in
  live/hybrid mode. It writes kv `practice:real_days` (integer string), `practice:last_real_day` (wall-clock UTC
  date, so a day counts once) and `practice:started_at` the first time, only when a live AIS connector (never the
  simulator) is `live` and the latest price of `trading.instrument` is within a day of the **wall** clock and not
  from the simulator. Simulated days never count, and neither does replayed history: the job stands down while a
  replay owns the clock (like the region-stats, signal and equity timers) and `count_real_day()` returns False
  whenever `models.clock_offset()` is non-zero, so a replay that moves the clock into the past can never have
  historical dates counted. Constants: `PRACTICE_REAL_DAYS_KEY`, `PRACTICE_LAST_REAL_DAY_KEY`,
  `PRACTICE_STARTED_KEY` in `scheduler.py`; `GET /api/trading/practice` reads them.
- **R5 price cadence in simulation.** `SimulatorConnector.PRICE_SIM_SECONDS = 900`: a price tick is emitted
  whenever 15 simulated minutes have passed (or 10 real seconds, whichever comes first), so the 30-minute price
  freshness rule of the briefing passes on the simulated clock and the paper bot can trade in simulation.

### What a replay writes (Donald, PR #20 thread, 06:47 UTC)

Donald ran the same 9-day step replay three times and got three bot results (-0.145 %, -0.077 %, -0.078 %; 2, 6, 6
trades): **a replay wrote into the shared history and the next replay read it** — `signals` rows at every hold
(re-published by the next run, which traded on them twice at one stop), `region_stats` rows at every hold, and
about 4,940 `cargo` rows from re-published positions being estimated and stored again. The rule now:

| what | written? | where it goes |
|---|---|---|
| bars, positions, stored signals the replay **re-publishes** | never | they *are* history; the events go out on the bus marked as replayed (`replay.mark_replayed` / `replay.is_replayed`, a side attribute that survives `model_copy`) |
| cargo estimates for re-published positions | never | `CargoEngine.on_position` computes and publishes them (`cargo` topic, rate-limited, so the map and the tracker follow the replay) but they never reach `flush()`: the position's cargo row already exists in history. The engine keeps a separate draught memory per replay id (empty at every start) so the live memory and the next run are untouched; `engine.replayed` / `engine.replayed_published` count them |
| `region_stats` and the `signal` the replay **computes** at its hold points | yes, stamped | `db.add_region_stats` / `db.add_signal` stamp `replay.current_id()` into the nullable `replay_id` column (migration: `ALTER TABLE ... ADD COLUMN replay_id TEXT` + an index), exactly as the ledger writes already did |
| orders, fills, equity snapshots | yes, stamped | `replay_id`, as before (finding 3) |
| `replay_notes`, kv `sim:replay*` | yes | the replay's own records |

**Every read** of `signals`, `region_stats` and `cargo` (`db.signals`, `db.region_stats`, `db.latest_cargo`,
`db.cargo_history` and the raw SQL in the briefing, Compare, Markets, fleet, signals, research and the leak check)
carries one predicate, `db.replay_filter(column)`: `replay_id IS NULL` outside a replay, `replay_id IS NULL OR
replay_id = <current>` inside one. A replay therefore sees the stored history plus what it computed itself, never
another replay's rows, and the normal screens never see any replay's rows. **Nothing is deleted at replay end**: the
rows stay for audit (`SELECT ... WHERE replay_id = 'rp-...'`), and a new session has a new id that matches none of
them, so every replay starts from a clean slate automatically; `db.prune` leaves replay rows alone. The cargo
engine's draught-memory seed at process start (`_seed_draught`, raw SQL on `cargo`) carries the same predicate.
The leak check reports `history.replay_rows_hidden`: rows with `replay_id NOT NULL` per table, and that the capped
reads return none of them outside their replay.

`region_stats` and `equity_curve` are keyed with the partition: `PRIMARY KEY(region, ts, replay_key)` and
`PRIMARY KEY(account, ts, replay_key)`, where `replay_key TEXT NOT NULL` is `replay_id` or `''` (the migration recreates
both tables once, copying every row with `replay_key = COALESCE(replay_id, '')`). Two step replays over the same window
hold at the same instants (23:59:59 of each trading day); with the old `(region, ts)` key run 2's hold rows collided with
run 1's and were dropped, its briefing went stale and R5 blocked its bot, and a replay's equity snapshot at a bar
instant replaced the practice book's or an earlier replay's row. Now every partition keeps its own row at every instant;
inside a replay the reads return the history's row at an instant *and* the replay's own (the predicate is history + own).

Donald's acceptance test, automated: `tests/test_replay.py::test_two_identical_step_replays_match_and_leave_the_history_unchanged`
runs the signal bot and the cargo engine on the process bus through two identical step replays over one trading week
with a hold-point signal that flips sign daily (so the bot buys, sells, buys, sells, each order filling at the next
day's bar) and asserts equal bot `end_equity` and `n_trades`, the same `COUNT(*) ... WHERE replay_id IS NULL` of
`signals`, `region_stats` and `cargo` before run 1, after run 1 and after run 2, not one cargo row stored (tagged or
not), the replay's own region row visible at every hold of both runs, and run 1's score unchanged by run 2.
`tests/test_cargo.py::TestEngine::test_replayed_positions_are_published_but_never_stored` covers the engine alone.

**Known gap, live mode only:** while a replay runs in live/hybrid mode the AIS connector keeps publishing real
positions; their cargo estimates are stored and stamped with the replay id, so they are hidden from the normal
history afterwards (a gap of the replay's real duration). In simulation mode the simulator is paused and nothing
live is written.

### Readers capped at the replay clock (founders audit, dimension blind-replay-leaks)

Besides the `db.py` reads above, these readers were found to answer past the clock and now stop at it:

| reader | while a replay runs |
|---|---|
| `GET /api/logs` (the Terminal / dashboard log ring) | only ring entries stamped `<= read_cap()` (`Scheduler.log_lines(upto=)`); a line is stamped with the app clock and carries what the bot/broker saw at that clock (prices, fills), so lines logged in the present are hidden. The `log` WS topic streams live lines, which are stamped at the replay clock. (BR-4) |
| `GET /api/trading/practice` | `verdict: "unavailable"`, `started_at`, `days_elapsed`, the returns and the benchmark `null`, `replay_id` set: the practice start is the present and the benchmark's first USO bar would be a price from after the clock. Also whenever `practice:started_at` lies after `read_cap()` (the CLI leak check). The benchmark's first-bar read is capped at `read_cap()` in every case. (BR-3) |
| Markets screen reads (`analytics/markets._upto()`) and the ledger's display reads (`api._blind_upto()`) | exactly `read_cap()` whenever `replay.active()` is set **or** the clock is behind wall time; the 5-minute feed slack applies only outside a replay. Keyed on the replay, not on the sign of the offset, because a rehearsal on simulated data runs with a clock *ahead* of wall time. (BR-5) |
| `GET /api/status` counts, `connectors[].last_message_at` (also `/api/connectors` and the WS `status` frames) | counts are `COUNT(*) ... WHERE ts <= read_cap()` (the table sizes outside a replay); a connector's last-message stamp is capped at the clock. (BR-6) |
| `GET /api/sim/replay/{id}` / `/status` | `history.latest` (the newest stored bar, i.e. the present) is `null` while the session runs and visible again once it is over. (BR-6) |

`GET /api/sim/replay/{id}/leakcheck` now runs the `http.*` probes too: `api_replay.py` hands `leakcheck.run` an
in-process `httpx.AsyncClient` (ASGI transport, same event loop, no socket), so `HTTP_ROUTES` — the original eight
plus status, connectors, logs, prices, the five trading ledger routes, practice, the trading briefing, cargo summary,
fleet regions, vessels, signal features, compare, sim status, replay status and research summary — are probed at the
session's clock. `research.runs` / `research.summary` are informational there as in the DB probes
(`HTTP_INFO_ROUTES`: their stamps are when the engine ran). Timestamp keys walked: `ts, quote_ts, bar_ts, date, day,
last_report_ts, clock, latest_ts, last_message_at, updated_at, latest, newest_ts, as_of`.

### Simulator clock protocol (`ingest/simulator.py`)

`SimulatorConnector.set_speed(factor)` clamps to 0..600 and applies to the running loop at once (0 = paused,
the clock freezes at `sim_time`); `pause()` / `resume()`; `release_clock()` / `reclaim_clock(resume=True)` hand the
process clock to the replay and back; `clock_state()` → `{factor, paused, sim_time, vessels, owns_clock, running}`
backs the Simulation screen's controls in `tankerwatch/api_sim.py`: `POST /api/sim/speed {factor}` (clamped
1..600; pausing is its own verb), `POST /api/sim/pause {paused}` (resume continues at the speed before the pause)
and `GET /api/sim/status` (`clock_state()` plus `replay`: the running replay's status or `null`). `speed` and
`pause` answer **404** without a simulator (live/hybrid) and **409** while a replay owns the clock; the replay
restores the speed it found when it hands the clock back. While released or paused the loop writes and
publishes nothing, and `kv sim:clock` keeps the simulator's own time, so a replay never moves the simulation.

### Score

`GET /api/sim/replay/{id}/score` →

```json
{"replay_id": "rp-…", "status": "done", "mode": "step", "final": true, "ended_at": "…", "hold_clock": "…",
 "window": {"start", "end", "ended_at", "clock", "as_of", "bars", "bars_total", "symbols"},
 "accounts": {"donald": {"start_equity", "end_equity", "return_pct", "max_drawdown_pct", "n_trades", "buys", "sells",
                         "round_trips", "hit_rate", "cash", "open_positions", "equity_points"},
              "bot": {...}, "jeffrey": {...}},
 "benchmark_uso": {"symbol": "USO", "shares", "first_close", "last_close", "start_equity", "end_equity",
                   "return_pct", "max_drawdown_pct", "bars"},
 "verdict": "donald: beat buy-and-hold USO by +1.20 pts; bot: no trades",
 "notes": [{"ts": "…", "account": "donald", "text": "Decision: …"}],
 "donald": {...same as accounts.donald...}, "bot": {...}}
```

- **As-of rule (findings 1, 2).** Everything is computed from bars with `ts <= as_of`, where `as_of` is the replay
  clock while the replay runs (`final: false`, a "so far" score; the verdict says so) and `ended_at` — the clock
  when it was stopped or finished — afterwards (`final: true`). A replay stopped on 15 Dec with a planned end of
  21 Dec is marked at the 15 Dec close: `window.end` keeps the plan, `window.ended_at` / `window.as_of` the fact,
  `window.bars` counts the bars seen so far and `window.bars_total` the whole window.
- Accounts (finding 3): every fill with this `replay_id` and `ts <= as_of` (cash flow incl. commissions) applied to
  a fresh book opened at `trading.starting_cash` (no carry-over from the practice book or an earlier replay); open
  positions are marked at the last replayed close `<= as_of` of their symbol. `max_drawdown_pct` runs over start,
  this replay's stored equity rows up to `as_of` (`db.equity_between(..., replay_id=<id>)`; snapshots carry the
  replay clock and id) and the end point. `hit_rate` = winning sells / sells against average cost. Accounts beyond
  donald/bot/jeffrey appear when they traded in this replay.
- Benchmark: `starting_cash` into **whole** USO shares at the first replayed USO close, held to the last close
  `<= as_of`; drawdown over those closes.
- The research engine may store the score as a run with scenario `replay` (not wired here).

### Blindness guard

Everything a trader sees during a replay is `read_cap()`-filtered, prices are re-published only as the clock
passes them, and `realnow_capped()` exists for the news reader. What the code cannot enforce: a replay Donald
trades must use dates **after** his model's training cutoff, or the score means little.

## Leak check (docs/REPLAY-PROTOCOL.md, "Before the start", step 3)

> With the clock set to the start, Jeffrey confirms that prices, charts, ships, signals, news, the briefing and
> Findings hold nothing later than the clock. One leak means no session.

`tankerwatch/leakcheck.py` does that confirmation mechanically. `run(db, clock)` probes the database **through the
same code paths the screens use** (never raw SQL alone) and reports every timestamp a read handed back that is later
than the replay clock:

| check | what is read |
|---|---|
| `ships.latest_positions`, `ships.track`, `ships.cargo` | `db.latest_positions`, `db.track` for a few MMSIs (`newest=True`), `db.latest_cargo` |
| `ships.statics` *(info)* | `db.list_vessels`: reference data, deliberately uncapped (see "The read cap"); reported, never a leak |
| `markets.latest_price`, `markets.daily_closes` | `db.latest_price` / `db.daily_closes` for USO, BNO, CL=F, BZ=F |
| `markets.screen.quotes`, `markets.screen.price_range`, `markets.screen.daily_closes` | the Markets screen's own reads in `analytics/markets.py` (watchlist, the 1w and 3m charts incl. signal bands, the sparkline closes) |
| `signals.latest`, `signals.region_stats` | `db.signals`, `db.region_stats` |
| `signals.compare_days` | the Compare screen: `analytics.compare.list_days` plus `load_metrics` over the last 60 days; an hourly bucket that *starts* after the clock is a leak |
| `news.recent` | `ingest.news.recent(db, 48)`; the detail also says when stories from the 48 h *before* the clock are missing |
| `briefing` | `analytics.briefing.build(db, "USO")` and, behind it, every `_Reader` source's own `ts` (`positions`, `cargo`, `regions`, `aircraft`, `weather`, the three prices, `signal`, `eia`, `news` + headlines) |
| `research.summary` *(info)*, `research.runs` | `research.knowledge.summary` / `recent_runs` (the Findings tab). A run's `ts`/`generated_at` is when the engine ran, not market data: informational. A run whose **`window.end` is later than the clock** is a leak (its metrics are a backtest over prices the trader has not seen) |
| `aircraft.latest`, `aircraft.count_history` | `db.list_aircraft`, `db.aircraft_count_history` |
| `http.*` (only with `app_client=`) | `GET /api/signals`, `/api/aircraft`, `/api/news`, `/api/markets/*`, `/api/compare/days`, `/api/briefing`, `/api/research/runs`: every timestamp-shaped value in the JSON |
| `cap.<table>` | raw-SQL cross-check: rows with `ts > clock` in `positions`, `cargo`, `prices`, `signals`, `region_stats`, `news`, `aircraft` that the capped reads hid, reported as `hidden_by_cap` (not a leak; proof the cap is doing work) |
| `clock.in_force` | only when the process clock is **not** within a minute of the requested clock: then every read is capped somewhere else and the report cannot describe the replay, so this counts as a leak |

Report: `{clock, clock_in_force, in_force, ok, leaks, errors, checked_at_real, checks: [{name, kind: read|info|cap,
status: ok|leak|error|info, ok, newest_ts, count_after_clock, detail, after_clock?, hidden_by_cap?}]}`. A check
leaks when any returned row/timestamp is later than the clock (while the clock is in force, later than
`max(clock, read_cap())`, so a free-running replay that moved on during the check is not a false positive). A probe
that raises is an `error` and also makes `ok` false: an unverifiable check is not a pass. `ok` is true only with no
leaks and no errors.

- **API:** `GET /api/sim/replay/{id}/leakcheck` runs the check at the session's clock (`run(db, session.clock,
  symbols=session.symbols)`) and returns the report plus `replay_id` and `replay_status`; 404 with detail
  `"no replay with id <id>"` for an unknown id. Use it on a **running** replay (step mode, while `waiting`): on a
  finished session the process clock is elsewhere and the report says so with `clock.in_force`.
- **CLI:** `python -m tankerwatch.leakcheck --at 2026-11-28` (or `python -m tankerwatch.replay_cli leakcheck --at ...`)
  sets the clock offset to the start of that UTC day (an ISO datetime works too), opens the configured data mode's
  database **read-only** (`ReadOnlyDatabase`: SQLite URI `mode=ro`, no schema script, no migration; `--db PATH`,
  `--mode live`, `--data-dir` to point elsewhere), prints one line per check (`--json` for the whole report), restores
  the clock and exits **1 on leaks or errors**, 0 when clean, 2 on a bad date or a missing file.
- Tests: `tests/test_leakcheck.py` seeds rows before and after a clock in every table, expects every capped read
  clean and `hidden_by_cap > 0` per table, bypasses `Database.latest_price` and expects that one check to leak,
  checks the research `window.end` rule, the clock-not-in-force case, the CLI (exit code, untouched file, restored
  clock) and the route on a running step-mode replay in a `TestClient`.

What the check found on this branch, all fixed in the same change set:

- the Compare screen (`analytics/compare.py`) built its day spans to **midnight after the clock's day** (`_since()` /
  `_only()` with `ts < end`) in raw SQL over `region_stats`, `signals` and the `aircount:` kv rows, so on the clock's
  own day the hourly buckets after the clock were drawn. Every span end is now clamped by `_cap_end()` to one
  microsecond past `read_cap()`, and `markets.latest_signal_name()` carries `ts <= read_cap()`
  (`tests/test_compare.py::test_replay_clock_hides_the_rest_of_the_day`);
- `analytics/markets.py` admitted bars up to `utcnow() + 5 min` (feed slack): `_upto()` is exactly the clock while
  the app clock is behind real time (`tests/test_markets.py::test_replay_clock_has_no_five_minute_grace`). The
  briefing's `FUTURE_SLACK` is removed during a replay by `_Reader.cap`;
- found by curling every screen route during a live step replay: `GET /api/vessels/{mmsi}` read the vessel's newest
  position with raw, uncapped SQL (`position.ts` from the trader's future); `analytics/voyages.py::_rows` (the
  Tracker's legs: `points[].t`, `legs[].departed/arrived`) had no upper bound; the vessel list's `eta`/`destination`
  and `updated_at` were today's; `/api/trading/equity`, `/orders` and `/fills` showed ledger rows after the clock.
  All four are capped now as described under "Deliberately not capped"
  (`tests/test_api.py::test_replay_clock_caps_vessel_detail_legs_and_equity`).

Still visible by design, none of it market data: `real_ts`, `scheduler.started_at` and the connectors'
`last_message_at` in `/api/status` and `/api/connectors` (wall-clock housekeeping), `practice.started_at`, and the
replay's own `end`, `started_real` and `history.latest` in `/api/sim/replay/status` (Jeffrey's chosen window and how
far the stored history goes).

Two checks judge by **value**, not by stamp (Donald's gaps after PR #20): `score.by_value` (the running replay's
`/score`: the benchmark's `last_close` must be the stored close at or before the clock, and nothing in the payload may
be dated later) and `prices.daily_bar_day_over` (a `:1d` bar whose trading day is not over at the clock is a leak,
whatever its stamp).
