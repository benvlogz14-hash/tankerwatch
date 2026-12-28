# Screens

What each screen shows and which routes it calls. Every route is served by the app on this computer. Open a screen from the toolbar, the tree, the `Alt` shortcut, or by asking Terminal.

| Screen | Shortcut | What it shows | Routes |
|---|---|---|---|
| Dashboard | Alt+D | Oil at sea, floating storage, price, signal and account at a glance; small map; live log | `/api/cargo/summary`, `/api/prices`, `/api/signals`, `/api/trading/portfolio`, `/api/fleet/regions`, `/api/vessels`, `/api/aircraft` |
| Paper Desk (dashboard card) | | Practice trades by hand, one account each. USO and BNO only, never short, never more than the account holds | `/api/trading/accounts`, `portfolio`, `orders`, `fills`, `order`, `bot/*`, `/api/prices` |
| Map | Alt+M | Every ship and aircraft | `/api/vessels`, `/api/aircraft` |
| Fleet | Alt+F | Sortable list of ships | `/api/vessels` |
| Cargo | Alt+C | Cargo estimates and where the oil is | `/api/cargo/summary`, `/api/fleet/regions` |
| Signals | Alt+S | The oil signal, what drives it, and a backtest | `/api/signals`, `/api/signals/backtest`, `/api/signals/compute` |
| Trading | Alt+T | Account, orders and the practice bot. **Where orders go** card: which book takes orders right now (TankerWatch's own practice book, Alpaca paper, Alpaca live or IBKR), the one next step to move up a level, a **My broker app** choice, and why real money is off. Each USO/BNO order row has an **Open in my broker** button | `/api/trading/*`, `/api/trading/route`, `/api/trading/handoff`, `/api/config` |
| Connectors | Alt+N | Data feeds and whether each one is working | `/api/status`, `/api/config`, `/api/connectors/*` |
| Settings | Alt+E | Data mode, keys and options | `/api/config` |
| Markets | Alt+K | Interactive price charts for oil, oil funds and oil companies | `/api/markets/watchlist`, `/api/markets/prices` |
| Compare | Alt+P | Normal, up, down and tagged days laid over each other | `/api/compare`, `/api/compare/days`, `/api/compare/tag` |
| Tracker | Alt+R | Up to six ships: trails, speed, draught, load and voyage legs | `/api/vessels`, `/api/vessels/{mmsi}/track`, `/api/vessels/{mmsi}/legs` |
| News | Alt+W | Oil stories by topic. Live data only; never affects the signal | `/api/news` |
| Simulation | Alt+L | **Live runs:** simulated fleet with a speed slider, and research runs as they finish. **Findings:** what the runs taught us. **Replay:** blind trading of past dates, one day at a time, with the future hidden (`docs/REPLAY-PROTOCOL.md`) | `/api/sim/*`, `/api/briefing`, `/api/research/*`, `/api/vessels/{mmsi}/track` |
| Terminal (corner button) | | Typed or spoken commands. Opens screens and answers questions. Asks before starting or stopping the practice bot and never places trades | Those of the feature asked for, plus `/api/voice*` for speech |

Live updates arrive over the WebSocket at `/ws`.

**Hand-off to your own broker (`web/handoff.js`):** the "Open in my broker" button (Trading orders table, Today's "Last trades" lines) and "Do the same in my broker" (Paper Desk, after a fill) open a small window that says the trade in plain words, has a "Copy the order" button and one button per broker app (your own app first, marked "your app"). Each button only opens that broker's page for USO or BNO in a new tab; you type the amount there and press the broker's own button. TankerWatch sends nothing through these links, never has your broker login, and the Terminal cannot use them. Details and the founders' rules: [TRADING_RISK.md](TRADING_RISK.md).

**No screen of its own:** `/api/briefing?symbol=USO` is the check that all ship and market data is present and fresh. It must be ready before any trade is made or suggested.

**Before switching to live data:** run `livecheck.bat`. Keys go in Settings or `config.yaml`, never in a commit ([API_KEYS.md](API_KEYS.md)).

**Adding a screen:** put it in `web/<name>.js`, call `TW.registerScreen(...)`, add its script tag before `terminal.js` (`handoff.js` sits between `terminal.js` and `today.js`; `today.js` stays last), and add a row here. `tests/test_wiring.py` fails if a script is not loaded or calls a route that does not exist.
