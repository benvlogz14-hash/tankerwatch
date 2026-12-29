# TankerWatch

**Track the world's oil tankers, estimate how much crude is on the water, turn it into a daily
trading signal, and paper-trade it — from a retro Win95-style desktop app that runs offline.**

TankerWatch ingests live AIS ship positions (and ADS-B aircraft positions), estimates each
tanker's cargo from its reported draught and speed, aggregates that into supply-on-water
features by region, blends them with price momentum into a signal, and runs a **long-only
paper-trading bot on the USO/BNO oil funds** (R1/R2: never borrow, no shorts, no futures — `CL=F`
and `BZ=F` are reference prices only). Everything also works in a fully synthetic
**simulation mode** with no internet and no API keys.

> Repo: https://github.com/benvlogz14-hash/tankerwatch — see `AGENTS.md` for how the two
> founders' Claude sessions coordinate on this codebase.

## Honest framing (read this first)

Tanker tracking as an oil-supply signal is an **established commercial practice**. Kpler,
Vortexa, Windward, and others sell exactly this to hedge funds and trading houses, with
satellite AIS, proprietary port databases, and analyst teams. Our edge is not secrecy; it is
**cost and speed**: a $0–150/month stack you control, that updates in minutes, and that you can
inspect line by line.

Three facts shape everything in this app:

1. **AIS draught is self-reported and often stale.** The crew types it in by hand, sometimes
   days after loading. Our cargo estimates carry a confidence score that decays with draught
   age, and we fall back to speed as a weaker cue. Treat per-vessel numbers as estimates and
   fleet aggregates as the real product.
2. **No trading strategy is guaranteed.** The backtest is walk-forward with no look-ahead, but
   it is still a backtest on a short history. Expect the live signal to be noisier than the
   equity curve suggests. **Simulated results prove nothing:** correlation in simulation mode is
   manufactured, so a simulated P&L, backtest or equity curve shows that the plumbing works, not
   that there is an edge. Simulated days never count towards the practice protocol (R6).
3. **Real money is OFF (R7).** Everything you see is paper trading by default. A live order
   needs three gates at once: `trading.live_enabled: true`, `trading.live_ack: "I UNDERSTAND"`
   **and** a practice verdict of `eligible` from `GET /api/trading/practice` (at least 90 days on
   real data, beating buy-and-hold USO). The ceiling is 100 % of the account in one fund, so
   every oil move hits the whole account. See `docs/TRADING_RISK.md` before you flip anything.

## Screens

![TankerWatch dashboard in simulation mode](docs/img/dashboard.png)

The dashboard in simulation mode: fleet KPI tiles, the world map with laden/ballast tankers and
aircraft, the current signal gauge, and the Paper Desk (practice money only).

Screens (hash-routed): `#dashboard` `#map` `#fleet` `#cargo` `#markets` `#compare` `#tracker`
`#signals` `#trading` `#news` `#simulation` `#connectors` `#settings`, plus the Terminal button in
the corner. One line per screen in `docs/SCREENS.md`; a JPEG of each in `buildlog/shots/`.

## Install on Windows (easiest)

1. Get **TankerWatch-Setup.zip** from Ryan or Ben (there is no public download yet) and unzip it.
2. Double-click **TankerWatch Setup.exe** and follow the ship. Nothing else to install.
3. Open TankerWatch from the ship on your desktop.

**On hold:** Windows Defender blocked this installer as a trojan on 2026-12-28. Every bundled file was compared with its official original, but until Microsoft
has looked at it, do not run it or allow it past Defender. Use the source code steps below instead.
Your keys and data live in `%LOCALAPPDATA%\TankerWatch`; reinstalling or removing the app keeps them.
Remove it under Settings > Apps. Build it yourself with `packaging/windows/build.sh`.

## Quick start from the source code (Windows)

1. Install Python 3.13 from https://www.python.org/downloads/ and tick **Add to PATH**.
2. Download or `git clone` this repo.
3. Double-click **`run.bat`**. It creates `.venv`, installs `requirements.txt`, copies
   `config.example.yaml` to `config.yaml`, and opens the app window (or your browser at
   http://127.0.0.1:8765/).
4. You are in **simulation mode**: a synthetic fleet of ~420 tankers and ~300 aircraft with
   realistic physics. Click around.
5. To go live, paste keys on the **Connectors** screen (or in `config.yaml`) and set
   `data_mode: live`. (`hybrid` is for a look around: days when the simulator fills a gap never
   count towards the 90-day practice run.) See `docs/API_KEYS.md` — the free tier gets you AIS,
   flights, prices, and weather for $0.

macOS/Linux: `./run.sh`. Headless server only: `python app.py --headless --port 8765`.
Full install notes and troubleshooting: `docs/SETUP.md`.

## Architecture

```
                 ┌────────────────────────────── ingest/ ───────────────────────────────┐
  AISStream ws ─►│ aisstream.py │ AISHub REST ─► aishub.py │ Datalastic ─► datalastic.py │
  OpenSky/adsb ─►│ flights.py   │ Yahoo/EIA/AV ─► prices.py │ Open-Meteo ─► weather.py   │
  (offline)    ─►│ simulator.py │ vessel_specs.py (class table, enrich)                  │
                 └──────┬───────────────────────────────────────────────────────────────┘
                        │ bus topics: position static cargo aircraft price signal order fill status log
                        ▼
                 ┌─ bus.py (async pub/sub) ─┐        ┌─ db.py (SQLite, aiosqlite) ─┐
                 └──────────┬───────────────┘        └──────────────▲──────────────┘
                            ▼                                       │
   ┌──────────────── analytics/ ─────────────────┐                  │
   │ cargo.py    draught+speed -> tonnes/bbl/conf │                  │
   │ regions.py  polygons, export/import regions  │                  │
   │ fleet.py    laden at sea, floating storage,  │──── stores ──────┘
   │             loadings/discharges per region   │
   │ jetfuel.py  flight counts -> demand proxy    │
   │ signals.py  z-score blend -> Signal + backtest│
   │ compare.py / voyages.py / ai_analyst.py      │
   └───────────────────┬──────────────────────────┘
                       ▼ 'signal'
   ┌──────────────── trading/ ───────────────────┐
   │ bot.py  signal -> target position -> orders │
   │ risk.py notional cap, daily loss, kill switch│
   │ paper.py | alpaca.py | ibkr.py  (Broker)     │
   └───────────────────┬──────────────────────────┘
                       ▼
   scheduler.py  starts connectors + periodic jobs + health registry
   api.py        FastAPI REST + /ws  ──► web/ (plain HTML/CSS/JS, Leaflet vendored)
   app.py        launcher: uvicorn thread + pywebview window (or browser)
```

## Module map

| Path | What it does |
|---|---|
| `app.py` | Launcher. `--headless`, `--port`, `--mode simulation\|hybrid\|live`, `--open`, `--no-window`. |
| `tankerwatch/config.py` | `config.yaml` + `TW_SECTION__KEY` env overrides. Keys never logged. |
| `tankerwatch/models.py` | Pydantic models shared by every module (`VesselStatic`, `Position`, `CargoEstimate`, `Signal`, `Order`, ...). |
| `tankerwatch/db.py` | SQLite schema and async repository. |
| `tankerwatch/bus.py` | In-process pub/sub; the WebSocket fans out from it. |
| `tankerwatch/scheduler.py` | Starts/stops connectors, runs region stats, signal, prune jobs. |
| `tankerwatch/api.py` | REST + `/ws`; serves `web/`. |
| `tankerwatch/ingest/` | One connector per data source + the simulator. |
| `tankerwatch/analytics/` | Cargo physics, regions, fleet stats, signals/backtest, jet-fuel proxy, compare, voyages, optional AI analyst. |
| `tankerwatch/trading/` | Broker protocol, paper/Alpaca/IBKR brokers, risk manager, bot. |
| `web/` | Retro UI: `index.html`, `styles.css`, `app.js` (shell + core screens), `map.js`, `charts.js`, `charts-interactive.js`, `icons.js`; one file per plug-in screen: `markets.js`, `compare.js`, `tracker.js`, `news.js`, `simulation.js`, `replay.js`, `research.js`, `paperdesk.js`, `terminal.js`, `voice-input.js`. |
| `docs/` | `SETUP`, `COSTS`, `METHOD`, `API_KEYS`, `TRADING_RISK`, `SCREENS`, `SIMULATION`, `REPLAY`, `REPLAY-PROTOCOL`, `RESEARCH`. |
| `tests/` | pytest; `python -m pytest -q`. |

## Data modes

| `data_mode` | What runs | Internet | Keys |
|---|---|---|---|
| `simulation` (default) | Synthetic fleet, aircraft, prices, weather. Deterministic seed. | No | None |
| `hybrid` | Live connectors wherever a key exists; simulator fills the gaps. For trying things out: days with a filled gap never count towards the 90-day practice run. | Yes | Any subset |
| `live` | Only real feeds. Connectors without keys show `disabled`. | Yes | See `docs/API_KEYS.md` |

Set it in `config.yaml`, on the Settings screen, or with `python app.py --mode live`.

## Where to read next

- `docs/SETUP.md` — install, config, WebView2, troubleshooting
- `docs/API_KEYS.md` — tonight's checklist: every key, where to get it, where to paste it
- `docs/COSTS.md` — $0 / $50 / $150 monthly stacks
- `docs/METHOD.md` — the physics and statistics, with formulas and known weaknesses
- `docs/TRADING_RISK.md` — the founders' rules R1–R7, risk limits, paper-vs-live gating, the warning
- `docs/SCREENS.md` — one line per screen and the routes it reads
- `docs/SIMULATION.md`, `docs/REPLAY.md`, `docs/REPLAY-PROTOCOL.md` — simulator controls, blind replay
- `docs/RESEARCH.md` — the offline research engine (thousands of rule-abiding simulations)
- `SPEC.md` — the build contract every module follows (Addendum 3 overrides the earlier trading text)
- `CHANGELOG.md`

## License

MIT — see `LICENSE`.
