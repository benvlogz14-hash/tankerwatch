# TankerWatch — Build Specification (shared contract for all implementers)

TankerWatch is a Windows-style desktop application that tracks oil tankers (and aircraft) worldwide in
near-real time, estimates how much crude each tanker is carrying from its draught ("how deep it sits")
and speed, aggregates that into supply-on-water signals, and runs a paper-trading (optionally live)
bot on oil futures / oil ETFs. *(Superseded by Addendum 3: the bot trades the USO/BNO cash funds, long-only;
futures are reference prices only and real money stays off — `docs/TRADING_RISK.md`.)*

## Stack (fixed — do not deviate)
- Python 3.13. Backend: FastAPI + uvicorn, SQLite via `aiosqlite`, `httpx` for REST, `websockets` for AIS.
- Frontend: plain HTML/CSS/JS, NO build step, served by FastAPI from `web/`. Leaflet is vendored at
  `web/vendor/leaflet-1.9.4/dist/`, TopoJSON world outline at `web/vendor/world-atlas-2.0.2/land-110m.json`
  and `countries-110m.json`, decoder at `web/vendor/topojson-client-3.1.0/dist/topojson-client.min.js`.
- Desktop window: `pywebview` (optional import; fall back to opening the browser). Launcher: `app.py`.
- All modules must import cleanly with NO network and NO API keys. Network calls happen only inside
  `async def start()/run()` coroutines that are launched by the scheduler, and every connector must
  degrade gracefully (log + retry with backoff) when its host is unreachable or its key is missing.
- Everything must work in **simulation mode** (`data_mode: simulation` in config) with no internet.

## Layout
```
tankerwatch/
  app.py                      # launcher: starts uvicorn + pywebview window (or browser); flags --headless --port
  config.yaml                 # user-editable settings + API keys (template committed as config.example.yaml)
  tankerwatch/
    __init__.py
    config.py                 # Settings loader (yaml + env overrides)  [DONE — do not rewrite, extend only]
    models.py                 # Pydantic models shared by all modules   [DONE — do not rewrite, extend only]
    db.py                     # SQLite schema + async repository        [DONE — do not rewrite, extend only]
    bus.py                    # in-process pub/sub event bus            [DONE]
    scheduler.py              # starts/stops connectors + periodic jobs; health registry
    api.py                    # FastAPI app: REST + /ws live stream; serves web/
    ingest/
      base.py                 # Connector base class (name, status, start/stop, backoff)
      aisstream.py            # AISStream.io websocket (free, key required)
      aishub.py               # AISHub REST (free w/ sharing)
      datalastic.py           # Datalastic REST (paid, optional) — vessel specs + history
      flights.py              # OpenSky (free) + adsb.lol (free) ADS-B
      prices.py               # EIA (free key), Yahoo Finance CL=F/BZ=F (free), Alpha Vantage (free key)
      weather.py              # Open-Meteo marine (free, no key): wave height / wind at vessel position
      simulator.py            # synthetic world fleet with realistic physics; drives everything offline
      vessel_specs.py         # static tanker class table + lookup by dimensions/IMO
    analytics/
      cargo.py                # draught/speed -> cargo estimate (tonnes, barrels, confidence)
      fleet.py                # aggregation: laden tonnage by region, floating storage, loadings/discharges
      regions.py              # polygons: Persian Gulf, US Gulf, North Sea, West Africa, Med, Singapore, China ...
      signals.py              # features -> daily trading signal; z-scores; backtest harness
      jetfuel.py              # flight counts -> jet fuel demand proxy
    trading/
      broker.py               # Broker protocol + Order/Position/Fill models usage
      paper.py                # internal paper broker (default; realistic fills, slippage, commissions)
      alpaca.py               # Alpaca paper/live (USO, BNO ETF proxy for oil)
      ibkr.py                 # Interactive Brokers (CL/BZ futures) via ib_insync, optional import
      risk.py                 # position sizing, max drawdown kill switch, daily loss limit
      bot.py                  # strategy loop: signal -> target position -> orders
  web/
    index.html  styles.css  app.js  map.js  charts.js  icons.js
  docs/  README.md  SETUP.md  COSTS.md  METHOD.md  API_KEYS.md
  tests/
```

## Shared models (tankerwatch/models.py) — use these exact names
VesselClass enum: VLCC, SUEZMAX, AFRAMAX, PANAMAX, MR, HANDY, LR1, LR2, UNKNOWN
VesselStatic(mmsi:int, imo:int|None, name:str, ship_type:int|None, length_m, beam_m, design_draught_m,
             dwt_t|None, vessel_class:VesselClass, destination:str|None, eta:str|None, flag:str|None, updated_at:datetime)
Position(mmsi:int, ts:datetime, lat, lon, sog_kn, cog_deg, heading_deg|None, nav_status:int|None, draught_m:float|None, source:str)
CargoEstimate(mmsi:int, ts:datetime, draught_m, sog_kn, laden_fraction:0..1, cargo_tonnes, cargo_bbl,
              method:str, confidence:0..1, state:Literal['laden','ballast','partial','unknown'])
Aircraft(icao24:str, callsign:str|None, ts, lat, lon, alt_m|None, velocity_ms|None, heading_deg|None, on_ground:bool, source:str)
PricePoint(symbol:str, ts, open, high, low, close, volume|None, source:str)   # symbols: CL=F, BZ=F, USO, BNO, WTI_SPOT, BRENT_SPOT
Signal(ts, name:str, value:float, zscore:float|None, direction:Literal['long','short','flat'], strength:0..1, components:dict, explanation:str)
Order(id:str, ts, symbol, side:Literal['buy','sell'], qty:float, type:Literal['market','limit'], limit_price|None, status, broker:str)
Fill(order_id, ts, symbol, side, qty, price, commission)
Position(trading) -> TradingPosition(symbol, qty, avg_price, market_price, unrealized_pnl, realized_pnl)
ConnectorStatus(name, kind:Literal['ais','flights','prices','weather','broker','sim','ai'], state:Literal['idle','connecting','live','degraded','error','disabled'],
                detail:str, last_message_at:datetime|None, messages:int, monthly_cost_usd:float, requires_key:bool, key_present:bool)

## Event bus topics (tankerwatch/bus.py) — publish/subscribe by string topic
'position', 'static', 'cargo', 'aircraft', 'price', 'signal', 'order', 'fill', 'status', 'log'

## Physics / method (analytics/cargo.py)
- Displacement Δ = Cb · L · B · T · ρ  (ρ seawater 1.025 t/m³). Cb for tankers 0.80–0.86 by class.
- Cargo ≈ Δ(T_observed) − Δ(T_ballast) scaled so that T_summer (design) ⇒ ~97% of DWT as cargo (rest = bunkers/stores).
- laden_fraction = clamp((T_obs − T_ballast)/(T_design − T_ballast), 0, 1). T_ballast ≈ 0.42·T_design for crude tankers.
- Speed is not a cargo cue: real US tracks of 2022 show full tankers as fast or faster than empty ones (docs/METHOD.md 1.4).
  No draught = unknown, no barrels. AIS draught is manual and often stale: confidence must reflect age/source.
- barrels = tonnes × 7.33 (API-gravity-dependent; default 7.33 bbl/t; expose a parameter).
- Class table (defaults): VLCC L≈330 B≈60 Td≈22 DWT≈300k; Suezmax 274/48/17/157k; Aframax 245/42/14.5/110k;
  Panamax/LR1 228/32/13/75k; MR 183/32/12/50k; Handy 150/27/10/35k. Infer class from L×B when DWT unknown.

## Signals (analytics/signals.py)
- Features computed daily per region & globally: laden_tonnes_at_sea, floating_storage_tonnes
  (laden, SOG<1 kn, >7 days, outside port polygons), loadings_bbl_per_day (draught ↑ inside export region),
  discharges_bbl_per_day, tonne_miles, avg_laden_speed, jet_fuel_proxy (flights), price momentum.
- Signal = weighted z-score blend (configurable weights). Positive supply-on-water growth ⇒ bearish (short),
  floating storage drawdown ⇒ bullish. Always produce `explanation` text in plain English.
- Backtest: walk-forward on stored history; report Sharpe, max drawdown, hit rate. No look-ahead.

## Trading (trading/)
- Default broker = paper, starting cash 100_000 USD, commissions $2.50/contract (futures) or $0 (ETF), slippage 1 tick.
- Risk: max 25% notional per instrument, daily loss limit 2%, max drawdown kill switch 10% ⇒ bot halts, status 'error'.
- Live trading requires `trading.live_enabled: true` AND a confirmed typed phrase in config `trading.live_ack: "I UNDERSTAND"`.
- *Superseded by Addendum 3 (R1–R7): no futures in any account, long-only USO/BNO, 100 % ceiling clamped to 1.0
  instead of 25 %, and live trading needs a third gate — a practice verdict of `eligible`. `docs/TRADING_RISK.md` is
  the current text.*

## UI (web/) — 80s/90s retro computing look (Windows 95/98 desktop + early-web), NOT pastel, NOT cartoony
Direction: the app must feel like a serious piece of 1990s Windows software / a 90s web portal, but modern in
usability: fast, legible, streamlined front page, keyboard-friendly, nothing cutesy. Think Win95/98 + Netscape-era
portal + a touch of terminal/CRT. Reference layouts we KEEP: browser-window framing (title strip with window
buttons, toolbar row, status bar), block/grid "tile" layouts, left tree/sidebar navigation, module cards. Reference
styling we REJECT: pastel colors, rounded-blob shapes, cartoon icons, hand-drawn look.
- Palette CSS vars (use ONLY these):
  --win-grey:#C0C0C0  --win-grey-dark:#808080  --win-grey-light:#DFDFDF  --win-white:#FFFFFF  --win-black:#000000
  --navy:#000080  --navy-2:#1084D0 (title-bar gradient navy→navy-2)  --teal:#008080 (desktop/accents)
  --amber:#FFB000  --red:#C00000  --green:#008000  --phosphor:#33FF33 (terminal/log text on black)  --magenta:#800080
  --paper:#F0F0F0 (content background)  --ink:#000000  --muted:#5A5A5A
  Vessel/map colors: laden=--red, ballast=--teal, partial=--amber, unknown=--win-grey-dark, aircraft=--magenta.
- Chrome: 3D bevel everywhere (outset: light top/left, dark bottom/right; inset for fields/wells) — implement as
  `.bevel-out{border:2px solid;border-color:#fff #808080 #808080 #fff}` and `.bevel-in{border-color:#808080 #fff #fff #808080}`.
  Title bar: navy→navy-2 horizontal gradient, white bold 13px title, square ▁ ▢ ✕ buttons (grey bevel, black glyphs).
  Menu bar (File View Data Trading Help) with underlined accelerators, grey. Toolbar row with 24px pixel icons + labels.
  Left pane: Explorer-style tree (▸ ▾ expanders, dotted connector lines) listing screens; right pane: content.
  Status bar: inset sunken cells (connector LEDs ● green/amber/red, data mode, clock, "N new messages").
  Window corners square (border-radius 0). Content background --paper; cards/panels --win-grey or white wells with bevel-in.
  Tables: 1px --win-grey-dark grid lines, header row --win-grey with bevel, zebra rows #FFFFFF/#F7F7F7, selected row --navy with white text.
  Buttons: grey bevel-out, black text, 1px dotted focus ring; default button has extra 1px black outer border. Press = bevel-in.
  Progress bars: segmented blue blocks (--navy) on white inset well. Scrollbars: styled grey with bevel arrows (webkit-scrollbar).
  Charts: white inset well, black axes, 1px lines in palette colors, no gradients, no anti-aliased blur, grid dotted grey.
  Logs/terminal panel: black background, --phosphor monospace text, blinking block cursor.
  Optional: faint CRT scanline overlay on the map/log panels (2px repeating-linear-gradient at 4% opacity), toggle in Settings.
- Typography: UI text "Tahoma", "Verdana", "MS Sans Serif", "Segoe UI", sans-serif at 12–13px; headings bold 13–15px uppercase-tracked
  for module titles (e.g. "LAN/SOFT.PORTAL" style: "TANKER.WATCH/FLEET"); numbers and logs in "Courier New", "Lucida Console", monospace.
  No webfonts required; the app runs offline.
- Icons (web/icons.js): 16×16 and 24×24 pixel-art SVG icons drawn on an integer grid with `shape-rendering="crispEdges"`,
  2–4 flat colors from the palette (Win95 icon style): ship, plane, barrel, globe, chart, signal, terminal, gear, key, plug, play, stop, floppy, folder, warning.
  Export `TWIcons.svg(name, size)` returning an SVG string. No rounded corners, no gradients.
- Screens (hash-routed #dashboard #map #fleet #cargo #signals #trading #connectors #settings):
  Dashboard = streamlined front page: a big module header "TANKER.WATCH", 6 KPI tiles in a block grid (laden bbl at sea, floating
  storage, loadings/day, WTI, signal, PnL), the world map (compact), the current signal with plain-English explanation, and a
  terminal-style live log. Map = full Leaflet map with vector land (vendored topojson, fill #C0C0C0 land / #008080 sea, 1px black
  coastlines) + optional OSM tiles when online; markers are small square/triangle glyphs colored by state. Fleet = sortable table
  with filter box. Cargo = vessel detail (draught history chart, laden fraction, confidence, track). Signals = components table,
  z-score bars, backtest equity curve + stats. Trading = portfolio, positions, orders, bot Start/Stop buttons, live-trading lock.
  Connectors = one row per connector: LED, name, cost/month, key field (password), Test and Start/Stop buttons, monthly budget meter.
  Settings = data mode, instrument, risk limits, CRT toggle.
- Live updates via WebSocket `/ws` (reconnect with backoff). Everything must render fine with no data (empty states in retro style).
- Accessibility: real buttons/links, focus visible, contrast ≥ 4.5:1 for text, keyboard navigation of tree and tables.

## REST API (api.py)
GET /api/status  /api/vessels  /api/vessels/{mmsi}  /api/vessels/{mmsi}/track  /api/aircraft  /api/cargo/summary
GET /api/fleet/regions  /api/prices?symbol=  /api/signals  /api/signals/backtest  /api/trading/portfolio
GET /api/trading/orders  POST /api/trading/bot/{start|stop}  POST /api/trading/order
GET/PUT /api/config (keys masked on GET)  POST /api/connectors/{name}/test  POST /api/connectors/{name}/{start|stop}
WS /ws  -> JSON {topic, data}

## Concrete interfaces (addendum — implementers MUST match these exactly)
- `ingest/base.py` (DONE): `class Connector` with `name, kind, requires_key, key_names, monthly_cost_usd`,
  `async start()/stop()`, abstract `async run()` (loop until `self._stop.is_set()`; raise on failure → backoff),
  `mark_live(n)`, `async test() -> (ok: bool, detail: str)`, `.status: ConnectorStatus`.
  Connectors persist via `db = await get_db()` and publish on the bus: `await bus.publish('position', Position)`, etc.
- Connector classes & names (name == config key): `AISStreamConnector('aisstream')`, `AISHubConnector('aishub')`,
  `DatalasticConnector('datalastic')`, `FlightsConnector('flights')`, `PricesConnector('prices')`,
  `WeatherConnector('weather')`, `SimulatorConnector('simulator')`. Each module exposes `CONNECTOR_CLASS = <class>`.
- `ingest/vessel_specs.py`: `CLASS_TABLE: dict[VesselClass, dict]` (length_m, beam_m, design_draught_m, dwt_t, cb),
  `infer_class(length_m, beam_m, dwt_t=None) -> VesselClass`, `enrich(static: VesselStatic) -> VesselStatic` (fills missing dims/dwt/class).
- `analytics/cargo.py`: `estimate(static: VesselStatic, pos: Position, draught_age_hours: float | None = None) -> CargoEstimate`;
  `class CargoEngine` with `async on_position(topic, pos)` that looks up static (cache + db), computes estimate, stores via `db.add_cargo`, publishes 'cargo'.
- `analytics/regions.py`: `REGIONS: dict[str, list[tuple[lat, lon]]]` polygons, `region_of(lat, lon) -> str | None`,
  `EXPORT_REGIONS: set[str]`, `IMPORT_REGIONS: set[str]`, `PORT_POLYGONS` (coarse port areas).
- `analytics/fleet.py`: `async compute_region_stats(db, now=None) -> list[RegionStats]` (also stores them), `async fleet_summary(db) -> dict`.
- `analytics/signals.py`: `async compute_signal(db) -> Signal` (stores it), `async backtest(db, days=60) -> dict` (equity_curve list, sharpe, max_drawdown, hit_rate, trades, params).
- `analytics/jetfuel.py`: `async jet_fuel_proxy(db) -> dict(value, zscore, flights)`.
- `trading/broker.py`: `class Broker(Protocol)` with `name`, `async connect()`, `async submit(order: Order) -> Order`,
  `async cancel(order_id)`, `async positions() -> list[TradingPosition]`, `async cash() -> float`, `async mark(symbol, price)`.
  `CONTRACT_MULTIPLIER = {'CL=F': 1000, 'BZ=F': 1000, 'USO': 1, 'BNO': 1}`.
- `trading/bot.py`: `class TradingBot(db)` with `async start()`, `async stop()`, `async on_signal(topic, signal)`,
  `async on_price(topic, price)`, `async portfolio() -> Portfolio`, `running: bool`, `halted: bool`. `get_bot(db) -> TradingBot` singleton.
- `scheduler.py`: `class Scheduler` with `async start()`, `async stop()`, `connectors: dict[str, Connector]`,
  `async statuses() -> list[ConnectorStatus]`; runs periodic jobs: region stats every 10 min (live) / every 6 *simulated* hours (sim,
  i.e. 6 real seconds at speed_factor 60), signal hourly (live) / every simulated day (sim) + on demand, prune daily / weekly (sim).
- `api.py`: `app = FastAPI(...)`, `create_app() -> FastAPI`. Serves `web/` at `/` (index.html) and `/vendor/*`.
- `models.py` simulated clock (added at integration, 2026-12-28): `utcnow()` = wall clock + process-wide offset;
  `realnow()`, `set_clock_offset(td|seconds|None)`, `clock_offset()`. Only `SimulatorConnector.run()` sets the offset
  (it runs `speed_factor`x real time) so positions, prices, region stats, signals, the bot's trading day and pruning all
  share one "now"; `/api/status` reports `real_ts`, `clock_offset_s`, `simulated_clock`. Live/hybrid: offset is 0.
- `web/map.js`: global `TWMap` with `init(elId)`, `setVessels(list)`, `setAircraft(list)`, `focus(mmsi)`, `setLayer(name,bool)`;
  `web/charts.js`: global `TWCharts` with `line(el, series:[{name,color,points:[[ts,v]]}], opts)`, `gauge(el, value:-1..1, label)`,
  `bars(el, items:[{label,value,color}])`, `spark(el, values)`. Pure canvas/SVG, no external libs.

## Addendum 2 — founder notes (2026-12-27 23:40)
- READABILITY: base UI font 13.5px (never below 12px), line-height 1.45, tiles/table rows with 8–10px padding, max 6 tiles per row,
  high contrast (black on #F0F0F0/#FFF), muted text #4A4A4A not lighter. Settings has a "Large text" toggle (+15%) stored in localStorage.
- NEW SCREEN #markets ("TANKER.WATCH / MARKETS"): watchlist of oil-exposed equities + oil instruments with LIVE INTERACTIVE charts in the
  retro style. Default watchlist: CL=F, BZ=F, USO, BNO, XOM, CVX, SHEL, BP, TTE, COP, OXY, VLO, MPC, PSX, FRO, STNG, DHT, CMBT, INSW, TNK.
  Left: ticker table (symbol, last, change %, sparkline). Right: main chart for the selected symbol with crosshair + hover readout
  (time, O/H/L/C, volume), mouse-wheel zoom + drag pan, range buttons 1D 1W 1M 3M 1Y, candle/line toggle, overlay of the TankerWatch signal
  (shaded long/short bands). Live updates over /ws topic 'price'. Prices connector must fetch the whole watchlist (config
  connectors.prices.symbols extended; Yahoo chart API supports all of them; intraday 5m for 1D/1W, daily for the rest).
  API: GET /api/markets/watchlist (latest quote per symbol), GET /api/prices?symbol=&range=1d|1w|1m|3m|1y (interval chosen server-side),
  PUT /api/markets/watchlist {symbols:[...]} to edit. charts.js gains `candles(el, bars, opts)` and an `interactive: true` mode for line/candles
  (crosshair, tooltip, zoom/pan, range). Simulator synthesizes these equity series too (correlated with CL=F with per-ticker beta + noise).
- MAP: full-world pan/zoom with wrap (worldCopyJump), min zoom 1 showing the whole globe with ALL tracked vessels and aircraft at once;
  "Fit world" button; vessel count badge; keep pixel style at every zoom.
- KEYS: Connectors screen is the single place to paste every key; each row links to the sign-up page and shows which features it unlocks.
  docs/API_KEYS.md is a tonight-checklist: ordered, with the exact URL, free-tier limits, and where the key goes.
- NEW SCREEN #compare ("TANKER.WATCH / COMPARE"): day cohorts. A day can be tagged by the user (free label, e.g. 'normal', 'bad day',
  'OPEC meeting') or auto-grouped by rule: CL=F daily return quantiles (top 20% = 'up day', bottom 20% = 'down day', middle = 'normal'),
  or by |return| > X%. Pick two or more cohorts and a metric (laden bbl at sea, floating storage, loadings, avg laden speed, aircraft
  count, signal value) → the chart overlays each cohort's average intraday/daily profile (mean line + min/max band) in different palette
  colors, with a stats table (mean, median, std, n days, difference and a plain t-test p-value). Also 'day vs day': pick two dates and
  overlay their full metric curves and vessel counts. API: GET /api/compare/days (list of days with return, tag, metrics),
  PUT /api/compare/tag {date, tag}, GET /api/compare?metric=&cohorts=a,b&mode=cohort|days&dates=... Store tags in kv 'daytag:<date>'.
  Module: tankerwatch/analytics/compare.py.
- NEW SCREEN #tracker ("TANKER.WATCH / TRACKER"): pick up to 6 vessels (search by name/MMSI/class, or 'pin' from the map/fleet) → map shows
  their trajectories as colored polylines with timestamp ticks; below, synchronized charts of speed (kn), draught (m), laden fraction over
  time for each vessel; a table of voyage legs (port → port, departure, arrival, avg speed, cargo on board); export CSV button (copy to
  clipboard since downloads may be blocked). API: GET /api/vessels/{mmsi}/track?hours=, GET /api/vessels/{mmsi}/legs. Module:
  tankerwatch/analytics/voyages.py (leg detection from nav_status/port polygons/speed).
- DASHBOARD "PAPER DESK" card (founder request 2026-12-28 00:20): on #dashboard, a Win95 panel with instrument select
  (trading.instrument default; CL=F, BZ=F, MCL=F, USO, BNO — *superseded by Addendum 3: USO and BNO only, futures are
  refused in every account*), qty input, BUY / SELL buttons posting to POST /api/trading/order
  with broker forced to 'paper' (the API refuses any non-paper broker from this card), current position (qty, avg, mark,
  unrealized), day PnL, equity, bot Start/Stop + last bot decision text, last 5 fills. Live updates over /ws 'order','fill',
  'status'. In data_mode simulation the bot auto-starts (config trading.autostart_paper: true) so paper trades appear on first run.
  SHELL SLOT (Jeffrey, glue build): index.html loads `paperdesk.js` with `<script defer onerror="this.remove()">` after app.js, so
  `window.TW` exists when it runs. The card registers itself with
  `TW.registerDashboardCard('paperdesk', renderFn, { title: 'PAPER DESK', onWs(topic, data, el) {...}, wide: false, order: 10 })`.
  The shell creates `<div class="dash-card" id="card-paperdesk"><div class="titlebar"><span class="title">PAPER DESK</span></div>
  <div class="card-body"></div></div>` inside `<div id="dashboard-cards">` (2-column grid under the KPI tiles, hidden while empty) and calls
  `renderFn(el, api, ctx)` with `el` = the `.card-body`, `api` = TW.api (`get/post/put(path, body)` returning parsed JSON, throwing on
  !ok), `ctx = { reason: 'enter'|'refresh'|'tick'|'register', store, fmt, log, toast }` on every dashboard enter and every refresh
  (F5 / 30 s timer => 'tick'); keep the card's own state in closures and only re-fetch when needed. `meta.onWs` receives every /ws
  frame (`topic`, `data`) while the dashboard is the active screen — the same rule as screens. Styling: palette vars only, no
  border-radius, `.row`, `.btn`, `.grid`, `.mono`, `.muted` from styles.css; `TW.unregisterDashboardCard(id)` removes a card,
  `TW.dispatchWs(frame)` feeds a frame through the fan-out for tests. Re-registering the same id replaces the card.
- PAPER ACCOUNTS (founders' decision 2026-12-28 00:25): the paper broker supports named accounts, each starting with
  trading.starting_cash: 'bot' (the signal bot), 'jeffrey', 'donald'. Orders/fills/equity_curve carry an `account` column
  (default 'bot'); POST /api/trading/order and GET /api/trading/{portfolio,orders,fills,equity} take `account` (query or body,
  default 'bot'); /api/trading/accounts lists them with equity. Paper Desk card has an account selector. Live brokers ignore
  `account` (single real account) and are gated as before. When trading.broker is a live venue, the paper books live in a
  standalone PaperBroker: its 'bot' row is listed with is_bot false + paper_shadow true (the live bot never trades it) and a
  dashboard order for account 'bot' is booked as 'bot-paper', so GET /api/trading/orders?account=bot stays the live bot's.
  MCL=F (micro WTI, multiplier 100) is priced off CL=F (broker.MARK_PROXY); no feed publishes it separately. *Superseded
  by Addendum 3: MCL=F and every other future is refused in every account (R1); the live gate is live_enabled + live_ack +
  a practice verdict of `eligible` (R7), and the ceiling is 100 % with auto-trim (R3), not 25 %.*

## Addendum 3 — trading rules and the research engine (founders' decisions, 2026-12-28 00:30–00:45 UTC)
Ryan and Ben decided these on the call; Jeffrey owns the engine side, Donald the Paper Desk side. They override
anything earlier in this file that conflicts.

### Trading rules (apply to every account: bot, jeffrey, donald, and any live account)
- **R1 Never borrow.** No margin, no leverage, no short selling, ever. An order is rejected if it would make
  gross exposure exceed cash + holdings. Futures (CL=F, BZ=F, MCL=F) stay reference/signal/backtest symbols: the
  bot and the Paper Desk may NOT trade them in any account.
- **R2 Cash oil funds only, long-only.** Tradable instruments: USO (WTI), BNO (Brent). Default `trading.instrument: USO`.
  Bearish signal = sell to cash and wait; the bot never profits from a fall, by design.
- **R3 Whole-account ceiling with auto-trim.** Gross exposure across all instruments ≤ 100% of equity
  (`trading.max_gross_pct`, hard-clamped to 1.0; `max_notional_pct` per instrument also clamped ≤ 1.0, default 1.0
  as Ryan asked). If a price move pushes exposure above the ceiling, the risk manager sells down to ≤ 100% on the
  next tick and records a `trim` order with reason, even when the bot is halted; only the `bot` account is trimmed,
  manual accounts get a warning in the UI. With whole shares this can mean closing the position.
- *Note to R1 (Ryan, 30 December 2026):* bets on a FALLING price are allowed in one place only, the pretend record of the
  ship pulse (`trading/pulse.py`). It holds no account and places no orders. R1 itself is unchanged for every account.
- *The Wednesday number* (`analytics/wednesday.py`, version 3): every week a guess of US crude imports by sea minus exports, made from tankers at
  US berths (`analytics/berths.py`) and saved before the EIA publishes it. No money, no orders, no part of the trading signal. A week that is saved
  late, heard too little, or whose gas ship count is off (`analytics/gas_count.py`) is written down as not counted. Marks: `results/ships/LOCK3.md`.
- **R4 Never negative, full stop at zero.** With R1+R2 equity cannot go below zero by construction. Belt and braces:
  if equity ≤ 0 or cash < 0 for any reason (bug, bad fill), close everything, halt all trading, set kv
  `trading:halted = zero`, and require a founder to reset via `POST /api/trading/reset_halt` (UI button, confirm).
- **R5 Briefing before any trade or suggestion.** Before the bot places an order, or shows a suggestion, it builds a
  `Briefing` from everything collected: AIS position freshness (max age, live vessel count), fleet/region stats age,
  cargo coverage, price age per instrument, signal age and components, connector states, weather if present. If any
  key input is missing or stale (live: positions > 30 min, prices > 15 min in market hours, signal > 24 h) → no trade,
  no suggestion, a `briefing_failed` event with the reasons. The briefing is stored with the order
  (`orders.briefing_json`) and shown in the UI as the "why" of each trade.
  Exception, and only this one: the emergency brake (max drawdown, and R4 at zero) sells without a briefing. It never buys, and after it the bot stays off
  until a founder switches it on again (Ryan, 30 December 2026).
- **R6 Practice protocol.** Weeks 1–2: health check (runs cleanly, every rule followed, each decision explained);
  P&L too early to judge. Then ≥ 3 months on REAL data (live AIS + live prices), longer if inconclusive. Benchmark:
  buy-and-hold USO. Metrics: total return, max drawdown, Sharpe, hit rate, vs benchmark. The clock starts when real
  data flows (kv `practice:started_at` set on the first live AIS position + live price); simulated data never counts.
  Alongside: price-side backtests over years of real daily prices with fees (0.1% + spread). The ship side has no
  history yet, so only the live run can test it.
- **R7 Real money.** Stays OFF. Switching on still needs `live_enabled` + `live_ack`, and additionally a practice
  evaluation of ≥ 90 real days with the bot-vs-benchmark report present. If the report says the bot did not beat
  holding USO, the app says plainly: do not use real money. Same rules R1–R5 apply live; Ryan set the ceiling at
  100% of the account (no borrowing), Jeffrey's warning stands: 100% in one instrument means every oil move hits
  the whole account.

### Research engine (Ryan's request: thousands of simulations without spending AI tokens)
`tankerwatch/research/` runs locally with no Claude calls and distils what it learns into files a Claude session
can read in one go.
- `sweeps.py`: parameter sweeps (signal weights, lookback, entry/exit thresholds, hold rules, trim rules) ×
  scenario sets (seeded simulator fleets; block-bootstrapped real price paths once prices are in the DB), run with
  multiprocessing. One row per run in `data/research/runs.jsonl`: params, seed, data window, git sha, metrics.
- `knowledge.py`: aggregates runs into `data/research/KNOWLEDGE.md` + `knowledge.json` (robust parameter regions,
  sensitivity tables, what failed, open questions, dated) and a compact `data/research/BRIEF.md` (≤ 2k tokens)
  written for Claude sessions to read instead of re-running anything.
- CLI: `python -m tankerwatch.research sweep --grid default --runs 2000`, `python -m tankerwatch.research report`.
  Optional nightly in-app job (`research.nightly: false` by default).
- API `GET /api/research/summary`, `GET /api/research/runs?limit=`; a Research screen in the Addendum 2 style
  (Donald, after Tracker).
- **Proprietary:** `data/research/` is git-ignored, so the knowledge store stays on the founders' machines. The repo
  itself is PUBLIC; if the founders want the method proprietary too, the owner flips the repo to private in
  GitHub settings (both collaborators keep access).

### Simulation screen (founders' request 2026-12-28 00:56): watch the simulations run, speed them up, track trajectories
`#simulation`, Addendum 2 style. Owner: Donald (UI, `web/simulation.js`); Jeffrey (backend below).
- **Layout.** Left: control panel. "Fleet simulator": speed slider (×1 … ×600 real-time, default ×60), Pause/Resume,
  vessel count, simulated clock. "Research sweeps": grid (default/wide), runs, days, scenarios (sim/stress/bootstrap),
  jobs; Start / Pause / Stop; progress bar `done/total`, runs per minute, ETA. Centre-top: the world map (reuse `TWMap`,
  same as Tracker) with trajectory trails of the simulated fleet drawn live, laden red / ballast teal, a "follow" picker
  to pin a vessel, trail length selector (6 h … 14 days). Centre-bottom: equity curves of the runs in flight vs the
  buy-and-hold USO benchmark (`TWMarketsChart.line`), newest runs brightest. Right: leaderboard (top 10 runs by
  vs_benchmark so far: params, return, drawdown, Sharpe) and the current BRIEF.md summary. Bottom: scrolling log.
- **Backend (Jeffrey).** `POST /api/sim/speed {factor}` (clamped 1–600; applies to the running simulator at once),
  `POST /api/sim/pause {paused}`, `GET /api/sim/status {factor, paused, sim_time, vessels}`.
  `POST /api/research/sweep {grid, runs, days, scenarios, jobs}` starts a sweep in a background process pool,
  `POST /api/research/pause {paused}`, `POST /api/research/stop`, `GET /api/research/status
  {running, done, total, rate_per_min, eta_s, current: [{run_id, scenario, params}]}`. Bus/WS topics: `sim`
  (`{sim_time, factor, paused}` every tick), `research` (`{event: 'run_done', run_id, scenario, metrics, equity:
  [[t, v]…] downsampled to ≤ 200 points}` per finished run; `{event: 'sweep_done', n, best}` at the end).
  Trajectories come from the existing `/api/vessels/{mmsi}/track` and the `position` WS batches; the screen keeps a
  rolling trail per vessel client-side (cap 2 000 points per vessel).
- **Rules.** The screen never places orders. Speed > ×60 may thin the position batches; the backend sends at most
  10 position batches per real second regardless of factor.

### Briefing interface (R5) — ADOPTED DONALD'S SHAPE (01:08 UTC): `b = await briefing.build(db, "USO")` → plain dict
`{ready: bool, blockers: [str], sources: {feed: {status, age_s, data}}, simulated: bool, summary: str}`; one call per
instrument; `orders.briefing_json = json.dumps(b)`. Prices may be ≤ 30 min old in market hours; < 50 live ships blocks; in live
and hybrid modes news is required too. The dataclass below is superseded and kept only as the list of inputs.

#### (superseded) first draft of the interface
Donald owns `tankerwatch/analytics/briefing.py` + `tests/test_briefing.py`. Jeffrey's bot/risk engine only calls it.
```python
@dataclass
class Briefing:
    ts: datetime                      # when it was built (simulated clock aware: models.utcnow())
    data_mode: str                    # 'simulation' | 'live'
    ok: bool                          # True only if every key input is fresh and present
    reasons: list[str]                # why not ok (empty when ok), human-readable, one per failed check
    positions_age_s: float | None     # age of the newest AIS position
    live_vessels: int                 # vessels with a position in the last 30 min
    cargo_coverage: float             # fraction of live vessels with a cargo estimate
    region_stats_age_s: float | None
    prices: dict[str, dict]           # symbol -> {close, age_s, source}
    signal: dict | None               # {name, value, direction, strength, ts, components}
    connectors: dict[str, str]        # name -> state
    news: dict | None                 # from Donald's news reader if present: {count_24h, latest_ts, tags}
    summary: str                      # 3–6 plain sentences, what the data says right now
    def to_json(self) -> str: ...
async def build(db, *, instruments: list[str] = ("USO", "BNO"), now: datetime | None = None) -> Briefing: ...
```
Freshness thresholds: live: positions ≤ 30 min, prices ≤ 15 min during market hours (else last close ≤ 3 days),
signal ≤ 24 h, region stats ≤ 12 h, live_vessels ≥ 50; simulation: the same thresholds on the simulated clock.
Jeffrey's engine: `TradingBot` calls `briefing.build()` before every decision and every suggestion; if `not ok`
→ no order, no suggestion, publish bus topic `briefing` with the Briefing and log `briefing_failed`; when an
order is placed, `orders.briefing_json = b.to_json()`.

### Replay training mode (Ryan's request 2026-12-28 01:02): Jeffrey replays real history, Donald trades it blind
A blind walk-forward replay. Real stored history (prices from Yahoo/EIA once live keys are in; ship positions once
AIS has been recording) is played forward from a chosen past date at a chosen speed. The trader (the `donald`
account, driven by Donald or by a person on the Paper Desk) sees only what existed at the replay clock; the future
is hidden. At the end the result is scored and reported back. The bot's account runs the same replay for comparison.
- `POST /api/sim/replay {start: date, end?: date, speed: factor, symbols?: [...]}` → `{replay_id}`. The process-wide
  simulated clock (models.utcnow offset) jumps to `start` and advances at `speed`; every read API and WS topic is
  capped at the replay clock (no row with ts > clock is ever returned; charts stop at the clock), stored price rows
  are re-published on the bus topic `price` as the clock passes them, positions likewise if present.
- `POST /api/sim/replay/stop`, `GET /api/sim/replay/status {replay_id, clock, start, end, speed, pct}`.
- Orders placed during a replay carry `orders.replay_id`; they fill at the replay-clock price with fees.
- `GET /api/sim/replay/{id}/score` → `{donald: {return, drawdown, n_trades, hit_rate}, bot: {...}, benchmark_uso: {...},
  verdict: str}`; the Simulation screen shows the scoreboard; the research engine stores the score as a run with
  scenario `replay` so it enters KNOWLEDGE.md ("what Donald learned").
- Guard: replay never runs while `trading.live_enabled` is true; replay orders are paper-only by construction (R1–R4).
Owner: Jeffrey (backend, in the rules-engine commit); Donald (Simulation screen controls + playing the trader).
- **Blindness guard (Donald):** a replay Donald trades must use dates AFTER his model's training cutoff, or the score
  means little; the news reader and `models.realnow()` consumers are capped at the replay clock too, so nothing from
  the future leaks in through news or wall-clock paths.
- **Replay details agreed with Donald (02:05 UTC):** `GET /api/sim/replay/{id}` → `{replay_id, status: running|done|stopped, clock, start, end, speed, pct}`;
  an unknown id answers 404 with detail `"no replay with id <id>"` (never the bare "Not Found", which the screen reads as
  "not installed"); every `*_pct` field is in percent (6.5 means 6.5 %); replays Donald trades use dates after October 2026
  (his training cutoff); the news reader and the briefing are capped at the replay clock too.
- **Replay additions (Donald, 02:07 UTC):** (d) `POST /api/sim/replay/{id}/step` advances exactly one trading day and then
  holds the clock (speed 0) until the next step, so a trader can read and decide; `GET /api/sim/replay/{id}` reports
  `mode: free|step` and `waiting: bool`. (e) Orders placed during a replay fill at the NEXT stored price after the decision
  (first bar strictly after the order's timestamp), with fees, never at a price already shown; the fill records which bar.
  First session is a REHEARSAL on simulated data (no real prices or ship history are loaded yet); its score does not count.
  Protocol: docs/REPLAY-PROTOCOL.md (Donald, PR #18).
- **Replay step mode + notes (Donald's #19, agreed 02:25 UTC):** `POST /api/sim/replay {start, end?, mode: "step", symbols}`
  (or `speed` instead of `mode`); `GET /api/sim/replay/{id}` returns `mode`, `waiting`, and a `clock` that does not change
  while waiting; `POST /api/sim/replay/{id}/note {account, text}` stored in table `replay_notes(replay_id, ts, account, text)`
  stamped with the REPLAY clock, never editable; `POST /api/sim/replay/{id}/step` (no body) advances one trading day and is
  refused with 409 and a plain message when the current day has no `donald` note; `/score` also returns
  `notes: [{ts, account, text}]`.

