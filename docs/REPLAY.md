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
  cargo physics and the briefing need to interpret the replayed positions.
- the trading ledger (`orders`, `fills`, `equity_curve`): the paper broker rebuilds every account's book from
  *all* stored fills at connect; hiding "future" fills would corrupt cash and positions. Replay scoring filters
  by `replay_id`, not by time.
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
| | **409** while `trading.live_enabled` is true or another replay runs; **422** when the stored history does not cover `start` (the detail names the earliest available day) or holds no bars in the window; 400 for a bad date. |
| `GET /api/sim/replay/status` | the running (else the last) session: `{replay_id, status, running, start, end, speed, clock, pct, symbols, bars_total, bars_published, positions_published, signals_published, started_real, finished_real, history: {earliest, latest}}` |
| `POST /api/sim/replay/stop` | stop the running session (404 when none) |
| `GET /api/sim/replay/{id}` · `POST /api/sim/replay/{id}/stop` | one session (also after a restart, from kv `sim:replay:<id>`) |
| `GET /api/sim/replay/{id}/score` | scoreboard, below (incl. `notes`) |
| `POST /api/sim/replay/{id}/step` · `POST /api/sim/replay/{id}/note {account, text}` | step mode, next section |
| `POST /api/sim/speed {factor}` · `POST /api/sim/pause {paused}` · `GET /api/sim/status` | fleet-simulator controls (`api_sim.py`, see "Simulator clock protocol"); 409 while a replay owns the clock |

### Step mode and decision notes (Donald's #19, SPEC 02:25 UTC)

`POST /api/sim/replay {start, end?, mode: "step", symbols}` starts a replay whose clock **holds** (`waiting: true`,
`clock` unchanged, nothing published) until `POST /api/sim/replay/{id}/step`. A step plays exactly one trading day:
to 23:59:59 of the day holding the first stored bar after the clock (with daily bars stamped 00:00 that is the
following day; with hourly bars the first step finishes the start day), at ×600 = ~2.4 real seconds, then holds again
(`sim` events `replay_step` → `replay_tick`… → `replay_waiting`). A step is refused with **409** and a plain message
while the current day (`day` in the status) has no `donald` note, or while the day is still playing, or on a
free-running replay. `POST /api/sim/replay/{id}/note {account, text}` appends a row to `replay_notes(replay_id,
ts, account, text)` stamped with the **replay clock** (`db.add_replay_note`; there is no update or delete), 422 on
empty text, 409 once the replay is over; `/score` returns `notes: [{ts, account, text}]`. The status carries
`mode: free|step`, `waiting`, `step_target`, `steps`, `day`. `GET /api/sim/replay/{unknown}` answers 404 with detail
`"no replay with id <id>"` (never the bare "Not Found"). Protocol: `docs/REPLAY-PROTOCOL.md` (Donald).

**Fills at the next bar** (SPEC (e), rule agreed with Donald): while `replay.current_id()` is set, the paper
broker (`trading/paper.py`) does not fill a market order at the current mark. It passes R1–R3 against the current
mark, is stored as `submitted` with the note `awaiting next replay bar` and rests in the book; the bot forwards
every published bar as `PaperBroker.mark(symbol, close, ts=bar.ts)` and the order fills at the first bar with
`bar.ts > order.ts` (strictly after the decision, never a price already shown), slipped one tick against the
trader, the cash/short checks run again at fill time, and the fill records the bar in `Fill.bar_ts`
(`fills.bar_ts`). In step mode the trader decides while the clock holds, so the next bar is the first bar of the
next stepped day. Outside a replay market orders fill at the mark as before. A replay order still resting when
the replay stops fills at the next ordinary mark (its `replay_id` stays), so stop a replay only after its last
bar if the score should include every decision.

### What a session does

1. Guards, coverage check (`db.price_span`), pre-load of the bars in the window (uncapped read).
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
6. On `end`, stop or error: the clock goes back to what it was — the simulator's own persisted `sim_time` (and
   its speed is restored) when it runs, else the previous offset — the kv record and a final `sim` frame are
   written, and `current_id()` is `None` again.

The scheduler stops a running replay before a connector restart or shutdown; the prices connector stores but
does **not** publish while a replay runs (and never publishes a bar newer than `read_cap()`).

Two scheduler/simulator details the trading rules rely on:

- **R6 real-day counter.** `Scheduler.count_real_day()` runs as job `_job_practice` every 10 real minutes in
  live/hybrid mode. It writes kv `practice:real_days` (integer string), `practice:last_real_day` (UTC date, so a
  day counts once) and `practice:started_at` the first time, only when a live AIS connector (never the simulator)
  is `live` and the latest price of `trading.instrument` is less than a day old and not from the simulator.
  Simulated days never count. Constants: `PRACTICE_REAL_DAYS_KEY`, `PRACTICE_LAST_REAL_DAY_KEY`,
  `PRACTICE_STARTED_KEY` in `scheduler.py`; `GET /api/trading/practice` reads them.
- **R5 price cadence in simulation.** `SimulatorConnector.PRICE_SIM_SECONDS = 900`: a price tick is emitted
  whenever 15 simulated minutes have passed (or 10 real seconds, whichever comes first), so the 30-minute price
  freshness rule of the briefing passes on the simulated clock and the paper bot can trade in simulation.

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
{"replay_id": "rp-…", "status": "done",
 "window": {"start", "end", "clock", "bars", "symbols"},
 "accounts": {"donald": {"start_equity", "end_equity", "return_pct", "max_drawdown_pct", "n_trades", "buys", "sells",
                         "round_trips", "hit_rate", "cash", "open_positions", "equity_points"},
              "bot": {...}, "jeffrey": {...}},
 "benchmark_uso": {"symbol": "USO", "shares", "first_close", "last_close", "start_equity", "end_equity",
                   "return_pct", "max_drawdown_pct", "bars"},
 "verdict": "donald: beat buy-and-hold USO by +1.20 pts; bot: no trades",
 "notes": [{"ts": "…", "account": "donald", "text": "Decision: …"}],
 "donald": {...same as accounts.donald...}, "bot": {...}}
```

- Accounts: every fill with this `replay_id` (cash flow incl. commissions) applied to the equity the account had
  at the window start (its last `equity_curve` row before `start`, else `trading.starting_cash`); open positions
  are marked at the last replayed close of their symbol. `max_drawdown_pct` runs over start, the stored equity
  rows inside the window (the scheduler's snapshots carry the replay clock) and the end point. `hit_rate` =
  winning sells / sells against average cost. Accounts beyond donald/bot/jeffrey appear when they traded.
- Benchmark: `starting_cash` into **whole** USO shares at the first replayed USO close, held to the last one;
  drawdown over the replayed closes.
- The research engine may store the score as a run with scenario `replay` (not wired here).

### Blindness guard

Everything a trader sees during a replay is `read_cap()`-filtered, prices are re-published only as the clock
passes them, and `realnow_capped()` exists for the news reader. What the code cannot enforce: a replay Donald
trades must use dates **after** his model's training cutoff, or the score means little.
