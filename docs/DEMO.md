# TankerWatch — the ten-minute demo

Read this aloud while you click. Every button name and number below was checked in the app as it runs today (simulation mode, version 0.1.0). Numbers that move with the clock are marked "today's example"; say what is on your screen.

## 0. What it is, honestly

TankerWatch watches the world's oil tankers, guesses how much crude is on the water from each ship's draught and speed, turns that into a daily oil signal, and lets a bot and three people trade that signal with practice money. Today every ship, price and trade is **simulated**: the app makes up 420 tankers and 300 aircraft so it works with no internet and no keys. The money is practice money, $100,000 per account. Real money is off by rule, and stays off until the bot has beaten "just holding the oil fund" for three months on real data. Even then the plan is 100% in one oil fund: every oil move hits the whole account. Nothing here is a profit promise; a good simulated result only proves the plumbing works.

## 1. Boot

Windows: double-click **`run.bat`**. Mac/Linux: `./run.sh`. The first run takes a few minutes (it makes `.venv`, installs `requirements.txt`, copies `config.example.yaml` to `config.yaml`); later runs take seconds.

What they should see: a console line `TankerWatch simulation mode at http://127.0.0.1:8765/`, then a grey Windows-95-style window titled **TankerWatch** (or that address in your browser). The six top tiles show dashes for about 15 seconds, then fill. The status bar reads **MODE: SIMULATION** and **WS live**.

## 2. Click path

Use the toolbar, the left tree, or `Alt+letter`.

1. **Dashboard** (already open). Say: "Six numbers, one map, one signal, one practice desk. Everything else is a drill-down." Point at **LADEN BBL AT SEA** (today's example 209M barrels, 236 laden of 420 tracked), the yellow **Simulated results** bar under the tiles, and **PNL**: "practice money, and it says so."

2. **Map** (`Alt+M`). Say: "Every ship is a glyph: red loaded, teal empty, amber part-loaded, grey unknown; triangles are aircraft. Grey land and teal sea is the offline map, no internet needed." Point at **420 vessels · 300 aircraft** and the lanes from the Gulf to China. Type `BRITISH MOON` in **Find MMSI / name**, press **Focus**: the map jumps to the ship and opens its card.

3. **Fleet** (`Alt+F`). Say: "The same 420 ships as a table, sorted by cargo." Point at **Cargo bbl**: the top row is a VLCC carrying about 2.1 million barrels. Pick **VLCC** in the **Class** dropdown.

4. **Cargo**: click the top row of the Fleet table. Say: "One ship. We read its draught off AIS, compare it with the design draught, and the difference is the cargo. The crew types the draught in by hand, so there is a confidence score." Point at **Cargo estimate**: State LADEN, **Draught (AIS)** against **Design draught**, **Barrels**, the **conf.** bar. Scroll to **Draught history** and the track map.

5. **Signals** (`Alt+S`). Say: "The fleet totals become six numbers, each weighted. Supply on the water counts against oil, momentum for it." Point at the big **LONG / FLAT / SHORT** word, the **strength** bar and the plain sentence under it. Point at the **Components** table: six rows, Weight column −0.35, −0.25, −0.20, +0.10, +0.10, +0.20. Click **Run backtest** (60 days). Say: "Walk-forward, no peeking, and the yellow box says what it is: a research harness on simulated history, not the bot." Point at **SHARPE** and **RETURN**, then at the caveat.

6. **Markets** (`Alt+K`). Say: "Price charts for oil, the two oil funds, oil majors and tanker companies. Twenty tickers, labelled SIMULATED PRICES today." Click **USO** in the list; the title becomes **USO – United States Oil Fund**. Click **1Y**. Point at the bars along the top and bottom of the chart: "where the signal was short or long at the time."

7. **Compare** (`Alt+P`). Say: "Did the ship numbers look different on days oil went up versus down? This splits the last 60 days into up, normal and down days." Point at the **Group / Days / Mean** table and the p-value sentence, then read the grey line after it aloud: it says nothing about which came first, the fleet change or the oil move.
8. **Tracker** (`Alt+R`). Type `BRITISH MOON` in **Pin a vessel**, press Enter. Say: "Up to six ships side by side: track on the map, speed, draught and laden fraction over time, and the voyage legs." Point at the **Voyage legs** row: From, To, **Distance (nm)**, **Avg speed**, **Cargo**.

9. **Trading** (`Alt+T`) and the **Paper Desk**. Say: "The bot's account. Paper broker, $100,000 start." Point at **DAILY PNL** (limit 2.0%), **DRAWDOWN** (kill at 10%), **BROKER PAPER** and the **LIVE TRADING LOCKED** box. Click **Unlock…**, show the dialog asking you to type `I UNDERSTAND`, click **Cancel**. Say: "Even that phrase is not enough: the config file and a 90-day practice verdict are also needed." In **Manual order**, CL=F and BZ=F are greyed out, "futures, never tradable (R1)". Click any row in **Orders**: the **Why this trade** dialog shows the data check behind it (11 sources, prices, score, barrels at sea). Back on **Dashboard**, click **Donald** on the Paper Desk, set Quantity to 10, press **BUY**. Say: "Practice trades by hand. Sell is off while you own nothing: that would be borrowing shares." Point at **PRACTICE MONEY** and "Buy 10 USO for Donald: filled."

10. **Simulation** (toolbar), **Live runs** tab. Say: "The made-up fleet runs at one hour per second; the slider changes it." Point at **Vessels 420** and **Clock**. Say: "Research sweeps run thousands of rule-abiding simulations on this computer and place no trades." Do not start one yet.

11. **Replay** tab, with Donald. Say: "This is how we train. The app plays a past stretch forward one day at a time with the future hidden. Donald decides each day blind, the bot runs alongside, both are scored against just holding USO." Leave **Pace** on **One day at a time**, click **Start replay**. Point at the **Replay clock** ("End of …") and the line "Nothing after this moment is shown anywhere in the app." Under **Today's decision** point at **Data check: ready** and the briefing line. Choose **Hold, no trade** under **Decision**, type a sentence in **Reason** and one in **What would prove it wrong**, click **Save note**. Say: "Written down before the clock moves; that is the rule." **Next day** lights up; click it. Click **Leak check**: "nothing later than the clock." Click **Stop**: **Score of the last replay** lists Donald (blind), The bot, Jeffrey and Just holding USO with Return, Worst drop and Trades; your note sits under **Decisions, as written at the time**. Say: "One replay says little. A good score can be luck; we judge many replays from many dates."

12. **Findings** tab (research). Say: "Where the sweeps write what they learned, in plain words." Before any sweep it reads "No simulations have been run yet." To show it live: on **Live runs** set **Runs** 6, **Days** 30, untick Stress and Reshuffled, click **Start** (about 10 seconds), then return: **In short**, **What failed**, **Open questions**. Read one open question aloud. Known today: a sweep can trip the bot's kill switch; afterwards open Trading and click **Clear kill switch**.

13. **Connectors** (`Alt+N`). Say: "Nine feeds. Today only the simulator and the bot are live, 2 of 9, and the budget reads $0 of $150 a month." Point at the aisstream (ships), flights (aircraft) and prices rows, then at a row's password box: "A key goes here, into `config.yaml` on this machine, never shown back, never in git."

14. **Settings** (`Alt+E`). Point at **Data mode** (simulation / hybrid / live): "the switch to real data once keys are in." Point at **Instrument** (USO or BNO, futures greyed), **Daily loss limit**, **Max drawdown kill switch**. Save nothing.

15. **Terminal** (green **>_** button, bottom right). Type `help`, then `what is the signal`, then `buy 10 USO`. Say: "It opens pages and answers questions. It never places or suggests trades, and says when its data is made up."

## 3. The rules card

- **R1 Never borrow.** No margin, no leverage, no futures. A buy can never cost more than the cash in the account.
- **R2 Oil funds only, long only.** USO or BNO. A bearish signal means sell to cash and wait, never short.
- **R3 100% ceiling.** Never more than the whole account in oil; if prices push the bot over, it trims back.
- **R4 Never negative.** With R1 and R2 the account cannot go below zero; if it ever did, everything halts until a founder resets it.
- **R5 Read everything first.** No trade, by bot or person, without a fresh data check of ships, prices and signal.
- **R6 Practice protocol.** Two weeks of health check, then at least 90 days on real data against just holding USO.
- **R7 Real money stays off.** Needs the config switch, the typed phrase and a practice verdict of "eligible". If the bot did not beat holding USO, the app says: do not use real money.

## 4. What we do next

1. Put the free keys in (AISStream, OpenSky, EIA; about 15 minutes, `docs/API_KEYS.md`) and switch Data mode to hybrid.
2. Two-week health check on real feeds: every rule followed, every decision explained, P&L not judged.
3. Three months of practice on real data, bot and Donald, scored against holding USO.
4. Then Ryan and Ben decide. The app will say "do not use real money" if the numbers say so.

## 5. If something goes wrong

| Symptom | Fix |
|---|---|
| Console says `server did not start on 127.0.0.1:8765 (port in use?)` | Another copy is running. Close it, or `run.bat --port 8766` and open http://127.0.0.1:8766/. |
| No prices, or the log says `price for USO is N min old ... not trading on it (R5)` | In simulation this clears after the 15-second backfill. On live data a rate limit or blocked host shows as a red or amber LED on Connectors; the bot refusing a stale price is the rule working. |
| Map is blank | "MAP MODULE LOADING…" for a few seconds is normal; press F5. Grey land and teal sea with no street tiles is the offline map, also normal. A fully white window needs WebView2, or `run.bat --no-window` to use your browser. |
| `python` opens the Microsoft Store | Settings → Apps → Advanced app settings → App execution aliases: turn off both "python" aliases, reinstall Python 3.13 with "Add to PATH" ticked, open a new terminal. |
| Trading tile says **BOT HALTED** | Trading → **Clear kill switch**, confirm the dialog. |
| Replay says "already running; stop it first" | Open the Replay tab in the browser you started it from and click **Stop**. |
