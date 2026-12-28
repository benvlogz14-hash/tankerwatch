# Changelog

All notable changes to TankerWatch. Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [SemVer](https://semver.org/). Dates are UTC.

## [Unreleased]

### Integration pass (2026-12-28)
- Simulated clock: `models.utcnow()` carries a process-wide offset that `SimulatorConnector.run()` advances at
  `speed_factor`x real time (persisted in kv `sim:clock`), so positions, prices, region statistics, signals and the
  bot's trading day share one "now"; `/api/status` reports `real_ts`, `clock_offset_s`, `simulated_clock`; the status
  bar shows `SIM <date time>` while it is active. Scheduler cadence in simulation mode is expressed in simulated hours
  (region stats 6 h, signal daily) and converted with the speed factor.
- Simulator first-start backfill now also writes cargo estimates for every stored position and a per-region
  `RegionStats` snapshot per simulated day, so the signal has 60 days of supply-on-water / floating-storage /
  loadings history immediately instead of "insufficient" components. A full position sweep is published right after
  the backfill. Region stats are never stored for an empty fleet (prevented a spurious "supply fell 100%" signal).
- Trading defaults: `max_notional_pct` 0.25 -> 0.75 plus a minimum-lot rule (`min_trade_strength` 0.15,
  `futures_margin_per_contract` 7000) so a $100k paper account can actually hold one CL=F contract; the bot also acts
  on the latest stored signal when started. Documented in `docs/TRADING_RISK.md`.
- API: `POST /api/signals/compute` alias (used by the Signals screen); the scheduler no longer re-publishes the signal
  `compute_signal` already published (the bot saw every signal twice). `TW_APP__NO_SCHEDULER` is honoured from the
  environment directly.
- `app.py` exposes a small `Api` class to pywebview (`minimize`, `toggle_maximize`, `close`, `version`) for the
  title-bar window buttons.
- Build-log screenshots of every screen in `buildlog/shots/` (1280x800 JPEG).

### Planned
- Markets screen: live interactive candle/line charts for the 20-ticker watchlist (`/api/markets/*`).
- Compare screen: day cohorts (normal vs. down days, user tags) with overlay charts and t-test stats (`analytics/compare.py`).
- Tracker screen: multi-vessel trajectories, speed/draught/laden charts, voyage legs (`analytics/voyages.py`).
- Readability pass and "Large text" toggle.
- Windows packaging test (run.bat, WebView2, PyInstaller) and live-feed test with real keys.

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
