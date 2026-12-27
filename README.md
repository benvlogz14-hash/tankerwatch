# TankerWatch

**Track the world's oil tankers, estimate how much crude is on the water, turn it into a daily
trading signal, and paper-trade it — from a retro Win95-style desktop app that runs offline.**

TankerWatch ingests live AIS ship positions (and ADS-B aircraft positions), estimates each
tanker's cargo from its reported draught and speed, aggregates that into supply-on-water
features by region, blends them with price momentum into a signal, and runs a paper-trading
bot on WTI/Brent futures (or the USO/BNO ETF proxies). Everything also works in a fully
synthetic **simulation mode** with no internet and no API keys.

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
   equity curve suggests.
3. **Default is paper trading.** Live orders require two explicit config changes
   (`trading.live_enabled: true` and `trading.live_ack: "I UNDERSTAND"`). See
   `docs/TRADING_RISK.md` before you flip either.

## Screens

Screenshots go in `docs/img/` (not yet captured — see the Windows packaging task in
`AGENTS.md`). Until then, here is the dashboard as a mock-up:

```
┌─ TankerWatch ─────────────────────────────────────────────────── ▁ ▢ ✕ ┐
│ File  View  Data  Trading  Help                                          │
│ [▶ Start] [■ Stop] [⚓ Fleet] [🗺 Map] [~ Signals] [$ Trading] [⚙ Keys]  │
├──────────────┬───────────────────────────────────────────────────────────┤
│ ▾ TANKER.WATCH│ TANKER.WATCH / DASHBOARD                                 │
│  ├ Dashboard │ ┌──────────┐┌──────────┐┌──────────┐┌──────────┐┌───────┐ │
│  ├ Map       │ │LADEN@SEA ││FLOATING  ││LOADINGS  ││ WTI      ││SIGNAL │ │
│  ├ Fleet     │ │ 1.42 Gbbl││  61 Mbbl ││ 38 Mb/d  ││ $71.20   ││ -0.31 │ │
│  ├ Cargo     │ │ ▲ +0.8%  ││ ▼ -2.1%  ││ ▲ +4.0%  ││ ▲ +0.6%  ││ SHORT │ │
│  ├ Markets   │ └──────────┘└──────────┘└──────────┘└──────────┘└───────┘ │
│  ├ Compare   │ ┌─ WORLD ──────────────────────────┐┌─ SIGNAL ──────────┐ │
│  ├ Tracker   │ │  ▪ laden  ▪ ballast  ▪ partial   ││ Supply on water   │ │
│  ├ Signals   │ │      ▪▪ ▪     ▪▪▪▪    ▪          ││ rose 0.8% w/w and │ │
│  ├ Trading   │ │  ▪▪▪    ▪▪▪ ▪▪  ▪▪▪▪▪▪  ▪▪       ││ floating storage  │ │
│  ├ Connectors│ │         ▪▪▪▪▪▪▪▪▪▪    ▪▪▪        ││ built: bearish.   │ │
│  └ Settings  │ └──────────────────────────────────┘└───────────────────┘ │
│              │ ┌─ LOG ───────────────────────────────────────────────────┐│
│              │ │ 23:41:02 aisstream  live  412 msg/min                   ││
│              │ │ 23:41:10 cargo      VLCC 9xxxxxx 18.9m -> 1.96 Mbbl 0.71││
│              │ │ 23:41:30 signal     recomputed: -0.31 (short, 0.42)  █  ││
│              │ └─────────────────────────────────────────────────────────┘│
├──────────────┴───────────────────────────────────────────────────────────┤
│ ● aisstream ● flights ● prices ○ weather │ SIM │ 23:41 UTC │ 3 new msgs  │
└──────────────────────────────────────────────────────────────────────────┘
```

Screens (hash-routed): `#dashboard` `#map` `#fleet` `#cargo` `#markets` `#compare` `#tracker`
`#signals` `#trading` `#connectors` `#settings`.

## Quick start (Windows)

1. Install Python 3.12 or newer from https://www.python.org/downloads/ and tick **Add to PATH**.
2. Download or `git clone` this repo.
3. Double-click **`run.bat`**. It creates `.venv`, installs `requirements.txt`, copies
   `config.example.yaml` to `config.yaml`, and opens the app window (or your browser at
   http://127.0.0.1:8765/).
4. You are in **simulation mode**: a synthetic fleet of ~420 tankers and ~300 aircraft with
   realistic physics. Click around.
5. To go live, paste keys on the **Connectors** screen (or in `config.yaml`) and set
   `data_mode: live` (or `hybrid`). See `docs/API_KEYS.md` — the free tier gets you AIS,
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
| `web/` | Retro UI: `index.html`, `styles.css`, `app.js`, `map.js`, `charts.js`, `icons.js`. |
| `docs/` | `SETUP`, `COSTS`, `METHOD`, `API_KEYS`, `TRADING_RISK`. |
| `tests/` | pytest; `python -m pytest -q`. |

## Data modes

| `data_mode` | What runs | Internet | Keys |
|---|---|---|---|
| `simulation` (default) | Synthetic fleet, aircraft, prices, weather. Deterministic seed. | No | None |
| `hybrid` | Live connectors wherever a key exists; simulator fills the gaps. | Yes | Any subset |
| `live` | Only real feeds. Connectors without keys show `disabled`. | Yes | See `docs/API_KEYS.md` |

Set it in `config.yaml`, on the Settings screen, or with `python app.py --mode live`.

## Where to read next

- `docs/SETUP.md` — install, config, WebView2, troubleshooting
- `docs/API_KEYS.md` — tonight's checklist: every key, where to get it, where to paste it
- `docs/COSTS.md` — $0 / $50 / $150 monthly stacks
- `docs/METHOD.md` — the physics and statistics, with formulas and known weaknesses
- `docs/TRADING_RISK.md` — risk limits, paper-vs-live gating, contract specs, the warning
- `SPEC.md` — the build contract every module follows
- `CHANGELOG.md`

## License

MIT — see `LICENSE`.
