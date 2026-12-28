# Changelog

All notable changes to TankerWatch. Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [SemVer](https://semver.org/). Dates are UTC.

## [Unreleased]

### Founders' rules (SPEC Addendum 3, 2026-12-28) — `docs/TRADING_RISK.md`
- **R1 never borrow / R2 cash oil funds, long-only**: every account trades `USO` or `BNO` only, whole shares, from a
  cash account; futures (`CL=F`, `BZ=F`, `MCL=F`) are reference prices and are refused everywhere
  (`futures are not tradable (R1: never borrow)`); no shorts. A futures `trading.instrument` falls back to USO with a
  warning, and `/api/status` reports the instrument the bot really trades.
- **R3** 100 % whole-account ceiling, hard-clamped to 1.0, with auto-trim; **R4** zero halt (equity ≤ 0 or cash < 0 stops
  every account until `POST /api/trading/reset_halt`); **R5** pre-trade briefing before any order
  (`GET /api/trading/briefing`); **R6** practice protocol (`GET /api/trading/practice`: two-week health check, then
  ≥ 90 real-data days against buy-and-hold USO); **R7** real money stays off — a live order needs `live_enabled`,
  `live_ack: "I UNDERSTAND"` **and** a practice verdict of `eligible`.
- The old futures sizing (`max_notional_pct` 0.75, `min_trade_strength`, `futures_margin_per_contract`) is retired.
- Named paper accounts (`trading.paper_accounts`: `bot`, `jeffrey`, `donald`), each opened at `starting_cash`; the
  Paper Desk card on the dashboard trades them by hand (always paper).

### Screens (`docs/SCREENS.md`)
- Markets (interactive candle/line charts for the 20-ticker watchlist), Compare (day cohorts with overlay charts and
  t-test stats), Tracker (multi-vessel trails, speed/draught/laden charts, voyage legs).
- News (oil stories by topic; live data only; **never touches the signal**).
- Simulation: **Live runs** (speed slider, pause, research runs as they finish), **Findings** (what the research
  engine learned) and **Replay** (blind trading of past dates one day at a time, `docs/REPLAY-PROTOCOL.md`).
- Terminal (corner button) with typed or spoken commands (`sherpa-onnx`, runs on the PC); it opens screens and
  answers questions, asks before starting or stopping the bot and never places or suggests trades.
- Readability pass: every text node ≥ 13.5 px, "Large text" toggle, simulated-results caveats on the dashboard,
  Trading screen and backtest card.

### Engine
- Simulated clock: `models.utcnow()` carries a process-wide offset that `SimulatorConnector.run()` advances at
  `speed_factor`x real time (persisted in kv `sim:clock`), so positions, prices, region statistics, signals and the
  bot's trading day share one "now"; `/api/status` reports `real_ts`, `clock_offset_s`, `simulated_clock`; the status
  bar shows `SIM <date time>` while it is active. Scheduler cadence in simulation mode is expressed in simulated hours
  (region stats 6 h, signal daily) and converted with the speed factor; live cadence is 10 min / hourly.
- Simulator first-start backfill writes cargo estimates and a per-region `RegionStats` snapshot per simulated day, so
  the signal has 60 days of history immediately. Region stats are never stored for an empty fleet.
- One SQLite file per data mode (`data/tankerwatch-<mode>.sqlite`); a legacy `tankerwatch.sqlite` is renamed to the
  simulation file on first start (`docs/REPLAY.md`).
- Replay training mode (`tankerwatch/replay.py`, `api_replay.py`): past dates replayed with the clock capped so
  nothing later than the replay clock is visible (`read_cap()`, `realnow_capped()`), step mode (`POST
  /api/sim/replay/{id}/step`), next-bar fills, one paper book per replay, score vs the bot and buy-and-hold USO.
- Research engine (`tankerwatch/research/`, `docs/RESEARCH.md`): thousands of offline, rule-abiding simulations of
  the long-only USO rule across parameter grids and scenarios, no network and no AI tokens; a controller with
  start/pause/stop from the API and progress on the bus; knowledge files in git-ignored `data/research/`.
- API: `POST /api/signals/compute` alias; the scheduler no longer re-publishes a signal `compute_signal` already
  published. `TW_APP__NO_SCHEDULER` is honoured from the environment directly. `livecheck.bat` checks the live feeds
  before switching data mode.
- `app.py` exposes a small `Api` class to pywebview (`minimize`, `toggle_maximize`, `close`, `version`).
- Build-log screenshots of every screen in `buildlog/shots/` (1280x800 JPEG); `docs/img/dashboard.png` in the README.

### Planned
- Windows packaging test (run.bat, WebView2, PyInstaller) and a live-feed test with real keys.
- A `replay` scenario in the research engine so replay scores are stored automatically.
- A nightly research sweep (no scheduler job yet; sweeps start from the Simulation screen or the CLI).

## [0.1.0] — 2026-12-27

First build, written by a swarm of parallel implementers against `SPEC.md`.

### Added
- **Core contract**: `models.py` (Pydantic models), `config.py` (YAML + `TW_*` env overrides, masked keys),
  `db.py` (SQLite via aiosqlite), `bus.py` (async pub/sub), `ingest/base.py` (Connector with backoff).
- **Connectors**: AISStream (WebSocket), AISHub (REST), Datalastic (particulars + history), flights
  (OpenSky OAuth2 + adsb.lol), prices (Yahoo chart API, EIA, Alpha Vantage), weather (Open-Meteo marine),
  simulator (synthetic fleet, aircraft, correlated prices, offline).
- **Analytics**: cargo physics (displacement, laden fraction, confidence), regions and port polygons,
  fleet aggregates (laden at sea, floating storage, loadings/discharges), signal blend + walk-forward
  backtest, jet-fuel proxy, optional Anthropic AI analyst.
- **Trading**: Broker protocol, paper broker (slippage, commissions), Alpaca and IBKR adapters (optional
  imports), risk manager (25% notional, 2% daily loss, 10% drawdown kill switch, live gate with
  `live_enabled` + `live_ack: "I UNDERSTAND"`), trading bot.
- **App**: scheduler, FastAPI REST + `/ws`, retro Win95-style web UI (dashboard, map, fleet, cargo, signals,
  trading, connectors, settings), pixel-art icon set, `app.py` launcher with pywebview/browser fallback,
  `run.bat` / `run.sh`, PyInstaller spec.
- **Docs**: README, SETUP, COSTS, METHOD, API_KEYS, TRADING_RISK, AGENTS (session coordination).
- **Tests**: pytest suites per module; all run offline.

### Security
- Default data mode is simulation; default broker is paper; live trading double-gated.
- `config.yaml` git-ignored; API masks keys; logs never print them.
