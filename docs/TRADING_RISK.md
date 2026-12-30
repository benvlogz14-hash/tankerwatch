# Trading risk

**Plain warning, up front:** TankerWatch is an experiment in turning public ship-tracking data
into a trading signal. It can and will be wrong. Nothing in this repository is investment advice.
Paper trade until the live signal has a real track record you have looked at with your own
eyes, and even then only risk money you can afford to lose entirely. Real money is **OFF** (R7).

## The founders' rules (SPEC Addendum 3, 2026-12-28) — binding for every account

Ryan and Ben decided these on the call. They bind the signal bot (`bot`), the founders' practice
desks (`jeffrey`, `donald`) and any live account alike. The server enforces them in three places
that share one rule function (`trading/risk.py::check_rules`): the paper broker (every paper
book), the bot's `RiskManager` (the bot's own orders) and the manual-order route in `api.py`.

| Rule | What it means | Where it bites |
|---|---|---|
| **R1 Never borrow** | No margin, no leverage. A buy may never cost more than the cash in the account; a fill that would make cash negative is refused (and re-checked at fill time for resting limits). Futures — `CL=F`, `BZ=F`, `MCL=F`, anything `=F` — are signal/reference symbols only: **not tradable by the bot or by any account**. | `OrderRejected` / HTTP 422 `futures are not tradable (R1: never borrow)`; `... (R1: never borrow)` for a cash shortfall. `trading.tradable` cannot add a future, nor a leveraged / inverse fund (UCO, SCO): `normalise_tradable()` clamps it to `USO`/`BNO` and `PUT /api/config` / `Settings.save` refuse anything else (422). |
| **R2 Cash oil funds, long-only** | Tradable instruments: `USO` (WTI), `BNO` (Brent) — the only values `trading.tradable` may hold (it can narrow the pair, never widen it); `trading.instrument` defaults to `USO`. A sell may never exceed the quantity held (no shorts). Bearish or neutral signal ⇒ the bot **sells to cash and waits**; bullish ⇒ buys up to the ceiling. The bot never profits from a fall, by design. | 422 `... (R2: long only, no short selling)`; `... (R2: cash oil funds only: USO, BNO)`. |
| **R3 100 % ceiling with auto-trim** | Gross exposure (shares × mark) ≤ `trading.max_gross_pct` × equity after every fill, default 1.0 and **hard-clamped to 1.0** wherever it is read (a config value of 1.5 behaves as 1.0 and logs a warning). `trading.max_notional_pct` is the same ceiling per instrument (default 1.0, clamped). When marks push the **bot's** book above the ceiling the bot places a `trim` sell back under it on the next price tick (also while the drawdown kill switch is on). Manual desks are never trimmed; `GET /api/trading/accounts` flags them with `over_cap: true`. | 422 `... (R3: whole-account ceiling)`; orders with `kind: "trim"` in `GET /api/trading/orders`. |
| **R4 Never negative, full stop at zero** | With R1+R2 equity cannot go below zero by construction. Belt and braces: if any paper account's equity ≤ 0 or cash < 0 (bug, bad fill, legacy short row) the paper broker sets kv `trading:halted = zero`, cancels every resting order, **closes every long position of every practice account** (a market sell at the current mark, recorded as a filled `halt-…` order with note `zero halt (R4): flatten, position closed`; a legacy short cannot be bought back under R1/R2 and a symbol without a mark is left open and logged), publishes bus topic `halt` (with the `closed` list), the bot stops itself and **every** new order in every account is refused (422) until a founder calls `POST /api/trading/reset_halt` with body `{"confirm": "RESET", "note": "…"}` (the Paper Desk's *Reset zero halt* button does this after a confirm dialog; an empty body or any other value is 422 and the halt stays; paper only: 422 while `live_enabled`). The bot stays stopped after the reset until started again. The same condition in a **replay book** halts the **replay** instead (its resting orders are cancelled, `halt` carries the `replay_id` and `scope: "replay"`, the session is stopped with reason `zero`); the practice accounts and the kv flag are left alone. | `Portfolio.zero_halted`, `/api/trading/accounts[].zero_halted`. |
| **R5 Briefing before any trade** | **Binds every account** (Donald's finding 5: the founders' rule is "read all the data before any trade"). Before the bot submits **any** order — signal, trim, flatten, manual order on its own book — it builds the pre-trade briefing, and `POST /api/trading/order` builds the same briefing for every other book (`jeffrey`, `donald`, the dashboard, any name): not ready ⇒ **422** with `detail` = `briefing not ready (R5): <blockers joined by "; ">` as plain text, no order stored; ready ⇒ the briefing is stored in `orders.briefing_json` of the desk order too. The briefing itself (`tankerwatch.analytics.briefing.build(db, symbol)` when Donald's module is installed, else `tankerwatch.analytics.briefing_fallback`): AIS positions ≤ 30 min old and ≥ 50 live vessels in the last hour, the instrument's price ≤ 30 min old in market hours (≤ 1 day otherwise), signal ≤ 24 h, region stats ≤ 12 h — all measured on the simulated clock in simulation. Not ready ⇒ **no order**, blockers logged as `briefing_failed`, bus topic `briefing` `{ready: false, blockers, symbol}`. The briefing is stored with the order (`orders.briefing_json`) as the "why". The bot also refuses to trade on a cached price older than the same threshold. | `GET /api/trading/briefing?symbol=USO` → the briefing plus `implementation: donald | fallback`. |
| **R6 Practice protocol** | kv `practice:started_at` is set **only** by the scheduler's gated real-day counter, on the first day with a live AIS position **and** a live, non-simulated price — never by a paper trade, never in simulation, never while a replay runs or the process clock is offset. Weeks 1–2 are a health check (every rule followed, every decision explained; P&L too early to judge). Then ≥ 90 days on **real** data (kv `practice:real_days`; simulated and replayed days never count) against buy-and-hold USO. `days_elapsed` is measured on the wall clock and the benchmark uses non-simulated USO prices only. A paper reset (`POST /api/trading/bot/reset`) restarts the **whole** protocol: clock, real-day counter and last counted day are cleared together and the reset is recorded in kv `practice:resets`. While a blind replay runs (or `practice:started_at` lies after the read cap) the report answers `verdict: unavailable` with `started_at`, the returns and the benchmark `null`: the practice start is the present and the benchmark's first bar would be a price from after the replay clock (docs/REPLAY.md, BR-3). | `GET /api/trading/practice` → `{started_at, days_elapsed, real_days, bot_return_pct, buy_and_hold_uso_return_pct, verdict: health-check | running | eligible, message, resets, last_reset_at}`. |
| **R7 Real money stays OFF** | A non-paper order needs `trading.live_enabled: true` **and** `trading.live_ack: "I UNDERSTAND"` **and** a practice verdict of `eligible` (≥ 90 real days and bot ≥ benchmark). The refusal names the exact missing condition. If the practice report says the bot did not beat holding USO, the app says plainly: *do not use real money*. R1–R5 apply live too. Ryan set the ceiling at 100 % of the account; Jeffrey's warning stands: 100 % in one instrument means every oil move hits the whole account. | 422 `live-trading lock (R7): trading.live_enabled is false` / `... trading.live_ack is not 'I UNDERSTAND'` / `... practice verdict is 'running', 'eligible' required ...`. |

## Paper by default

- `trading.broker: paper` uses the built-in paper broker: starting cash $100,000 per account, a
  **cash account** (a buy spends `shares × price`, a sell returns it; `equity = cash + market value`),
  market fills at the last mark moved **one tick against you**, $0 commission on the cash oil funds,
  equity curve stored in SQLite. It never talks to the internet. A market order for a symbol with no
  mark yet is refused (the cash rule cannot be checked without a price). A quantity or limit price that is
  not a positive finite number (NaN, Infinity, 0, negative) is refused at the API (422) and by the broker;
  a resting limit row whose price is NULL/NaN is cancelled at startup (`cancelled: limit_price is not a positive
  finite number`) and a bad order found in a book is cancelled by the next mark instead of stalling the mark
  loop that runs the R3 trim, the R4 zero-halt and the equity snapshots.
- `trading.broker: alpaca` with `trading.alpaca_paper: true` (default) uses Alpaca's paper
  endpoint. No real money can move.
- `trading.broker: ibkr` connects to TWS/Gateway on port **7497** (IBKR's paper port). Port 7496
  is live. Futures via IBKR are reference-only now (R1): the bot will not place them.

## Paper accounts (founders' decision 2026-12-28)

- The paper broker keeps **one independent book per named account**, each opened at
  `trading.starting_cash` ($100k; `trading.paper_start_cash` overrides it when set): `bot` (the signal bot),
  `jeffrey` and `donald` (the founders' practice desks). Names come from `trading.paper_accounts`; an unknown
  name is created on first use. Marks are shared (one market); cash, positions, fills and the equity curve are
  not. **The founders' rules R1–R4 bind every book**: the desks cannot borrow, short or touch futures either.
- **Books are partitioned by replay** (Donald's finding 3). A book is keyed by `(account, replay_id)` with
  `replay_id = replay.current_id()` at submit / mark time (`NULL` outside a replay). While a replay runs **every**
  account trades a fresh book with $100,000 cash and no positions; the practice books (`replay_id NULL`) are not
  touched by replay trades, are not marked with replayed prices (marks are partitioned too) and come back
  untouched when the replay ends. A new replay id always means a fresh book, so nothing carries over from one
  replay to the next. `orders`, `fills` and `equity_curve` carry `replay_id`; `GET /api/trading/{portfolio,orders,
  fills,equity,accounts}` show the **active** book (the running replay's while one runs, the practice book
  otherwise) and carry a `replay_id` field (`null` = practice). `PaperBroker.portfolio_for(account, replay_id)`
  and `trading.paper.portfolio_for(db, account, replay_id)` address a book explicitly (replay scoring); the db
  reads take `replay_id` (`"active"` default, `None` = practice, `"any"` = every partition, admin only).
  Because everything keys on `replay.current_id()`, a session registers itself as the active replay the moment it
  takes the clock, **before** its first publish (the start-hold signal makes the bot trade): registering it
  afterwards let the bot sell the practice book at the replay's price on a headless boot (verifier, finding 3).
  A replay fill and its equity snapshot are stamped with the bar they were taken at (never a few ms past a hold).
- **Replay fills (finding 10, broker side).** The broker fills a resting order only while its `replay_id` equals
  the running replay's (`None` outside a replay): a practice limit order waits out a replay, and an order left
  over from a replay that has ended is cancelled (`status cancelled`, note `replay ended`) instead of filling at a
  practice price. `PaperBroker.cancel_replay_orders(replay_id)` / `trading.paper.on_replay_end(db, replay_id)`
  do that eagerly when the replay stops or finishes (registered through `replay.register_end_hook`).
- `orders`, `fills` and `equity_curve` carry an `account` column (default `bot`). `POST /api/trading/order`
  and `GET /api/trading/{portfolio,orders,fills,equity}` take `account` (body or `?account=`, default
  `bot`); `GET /api/trading/accounts` lists every account with equity, cash, day P&L, open position
  count, `gross_exposure`, `gross_pct` and the R3 warning `over_cap`. The bot itself only ever trades `bot`.
- **Paper-only rule for dashboard orders.** An order with `origin: "dashboard"` (the Paper Desk
  card) or with any `account` other than `bot` is **always** executed on the paper broker, whatever
  `trading.broker` says, and the response carries `broker: "paper"`. A body that names a live
  broker explicitly (`alpaca`, `ibkr`) is refused with 422; the broker is chosen in config, never
  per order. Live brokers ignore `account` (one real account) and are gated as below.
- `trading.autostart_paper: true` starts the paper bot with the app in `data_mode: simulation` so
  paper trades show up on first run — once the briefing is ready (R5). It never starts a live broker.

## The live gate (R7)

Live orders are refused unless **all three** hold:

```yaml
trading:
  live_enabled: true
  live_ack: "I UNDERSTAND"      # exact phrase, case-sensitive, no extra words
```

plus `GET /api/trading/practice` reporting `verdict: eligible`. `RiskManager.live_gate()` checks
them on every non-paper order and names the first missing one. The Trading screen shows a padlock
with the current state; it cannot be unlocked from the UI by accident because the ack phrase is
only read from the config file. Flip them back to `false` / `""` and the next order is paper
again. When you do go live:

1. Stay on the cash oil funds (`instrument: USO` or `BNO`). Futures are not tradable (R1).
2. Set `trading.starting_cash` to the real account size so the percentages mean something.
3. Watch the first week daily. The bot halts itself on limits (below) but it will not call you.

## Handing a trade to your own broker

**What it is.** On the Trading screen, on Today's bot panel and on the Paper Desk there is a button
"Open in my broker". It shows one trade in plain words (for example `BUY 10 USO at market, about
$800 at the last price`), a "Copy the order" button, and one button per well-known broker app
(Alpaca, Robinhood, Webull, Schwab, Fidelity, E*TRADE, Interactive Brokers). Your own app, chosen in
the "My broker app" box on the Trading screen, comes first. Each button opens that broker's web page
for the fund in a new tab. **You** type the amount there and press the broker's own button.

**What it is not.** TankerWatch sends nothing through these buttons. It does not log in to your
broker, does not hold your broker password, and cannot place, change or cancel anything in your
account. No broker lets a web link fill in the quantity reliably, so the link only opens the page
for the symbol; if the page does not open on the symbol, search for it there. The URL shapes were
written from public knowledge and may change when a broker redesigns its site.

**When there are no buttons.** The window says why, and offers no link and no copy button, for a trade
made on made-up data (simulation or hybrid mode), a trade from a replay, an order that was never
filled, and any buy while the data check (briefing) is not ready right now. A real trade always
carries two reminders: buy with your own cash and never on margin, and (until the verdict is
`eligible`) that the practice run is not finished.

**The rules do not change.** Only USO and BNO can be handed over, and only `buy` or `sell` (never a
short sale): anything else is refused with a 422 (R1/R2). A hand-off built from a bot order says
whether a briefing sat behind it (R5); a hand-off you typed in yourself carries the warning
"This is your own idea, not the bot's: no briefing sits behind it." The live gate (R7) is untouched:
TankerWatch's own money still moves only through the double lock above. What you do in your own
broker account is your decision and your money.

API: `GET /api/trading/handoff?order_id=<id>` or `?symbol=USO&side=buy&qty=10`, and
`GET /api/trading/route` (where TankerWatch's own orders go right now, and the one next step to
move up a level). Config: `trading.my_broker_app` = `none` or one of the seven app ids.

## Risk limits (`trading/risk.py`)

| Limit | Default | Config key | What happens |
|---|---|---|---|
| Whole-account ceiling (R3) | 100 % of equity, clamped ≤ 1.0 | `trading.max_gross_pct` | Buys that would push gross exposure over it are rejected; the bot trims back under it when marks move. |
| Per-instrument ceiling (R3) | 100 % of equity, clamped ≤ 1.0 | `trading.max_notional_pct` | Same, per symbol. Ryan: 100 % of the account may sit in one fund. |
| Cash rule (R1) | always on | — | A buy may never cost more than cash; checked before acceptance and again at fill time. |
| No shorts (R2) | always on | — | Sells are capped at the quantity held, in every account. |
| Daily loss limit | 2 % of start-of-day equity | `trading.daily_loss_limit_pct` | No new risk until the next UTC day; selling to cash is always allowed. Bot only. |
| Max drawdown kill switch | 10 % from peak equity | `trading.max_drawdown_pct` | The bot sells all its oil at the next price, cancels its resting buy orders and halts (no briefing needed: R5 is about entering a trade). While halted it may only sell. Status `error`, `halted: true`. Cleared only by **Clear kill switch** on the Trading screen (`POST /api/trading/bot/unhalt`), which re-arms the risk manager and keeps the account; **Reset paper account** (`POST /api/trading/bot/reset`) wipes the paper book and is refused for a live broker. A broker that cannot be read reports a *stale* portfolio and never trips the switch. Bot only. `tools/fire_drill.py` plays 2008, 2014, 2020 and a fall to zero through it. |
| Zero halt (R4) | equity ≤ 0 or cash < 0 in any account | kv `trading:halted` | Every long position is sold, every resting order cancelled, everything stops; `POST /api/trading/reset_halt` with `{"confirm": "RESET"}` (paper only; Paper Desk button + confirm) clears it. |

The bot sizes positions in **whole shares**: `strength × min(max_notional_pct, max_gross_pct) ×
equity / (price + tick)`, never more than cash buys at the slipped price. A $100k account at USO 75
targets 1,333 shares at full strength (≈ $99,988), 666 at half strength. The old futures sizing
(minimum-lot rule, `futures_margin_per_contract`, `min_trade_strength`) is retired: there is nothing
lumpy about a share.

What bounds the risk is the **100 % cash ceiling** (you can lose what you put in, never more), the
**daily loss limit** (2 %) and the **drawdown kill switch** (10 % from peak). USO moves roughly with
WTI: a $3–5 day in oil is a 4–7 % day for a fully invested account; a 2020-style month can halve it.

## Contract specs (reference)

| Instrument | What it is | Size | Tick | Tradable? |
|---|---|---|---|---|
| **USO** | ETF holding front-month WTI futures (≈ 1.1 × WTI since the 2020 reverse split) | 1 share | $0.01 | **yes** (default) |
| **BNO** | ETF holding Brent futures (≈ 0.42 × Brent) | 1 share | $0.01 | **yes** |
| CL=F (NYMEX WTI) | Light sweet crude futures, 1,000 bbl, $10/tick | contract | $0.01 | **no** — signal / backtest symbol (R1) |
| BZ=F (ICE Brent) | Brent crude futures, 1,000 bbl | contract | $0.01 | **no** |
| MCL=F (Micro WTI) | One tenth of CL=F, priced off `CL=F` (`MARK_PROXY`) | contract | $0.01 | **no** |

`trading/broker.py`: `TRADABLE_DEFAULT = ('USO', 'BNO')` (= `config.TRADABLE_ALLOWED`), `is_future()` (any `=F` symbol),
`is_tradable()`, `normalise_tradable()` (clamps `trading.tradable` to that pair), `FUTURES_REJECT_MSG`. The multiplier / commission tables for the futures are kept
only so legacy rows in an old database are still valued correctly.

## Why no futures, in one paragraph

Exchange initial margin on CL is $5,000–7,000 per contract and a $1 move is $1,000 per contract; a
bad week in 2020 or 2022 was $20+. Margin is a performance bond, not the maximum loss: losses beyond
it are debited from the account and below maintenance you get liquidated at the worst time. April
2020: WTI settled at **−$37.63**. Contracts also expire monthly and must be rolled. None of that can
happen to a cash position in USO/BNO: the most it can lose is what you paid (they do carry roll
yield / contango drag, which is why long-term holding differs from spot — and why the practice
protocol benchmarks against *holding USO*, not against spot oil).

## Integration surface (what the server exposes for the UI and the other modules)

- **Bus / WebSocket topics.** Besides the SPEC topics, `/ws` forwards `briefing`
  (`{ready: false, blockers: [str], symbol, implementation, ts, summary}` whenever R5 blocks an order),
  `halt` (`{reason: 'zero', detail, ts, accounts, closed: [{account, symbol, qty, price}]}` when R4 trips), `sim` and `research`.
- **Briefing contract (R5).** `await tankerwatch.analytics.briefing.build(db, "USO")` → plain dict
  `{ready, blockers, sources, simulated, summary}` (SPEC shape). `bot.build_briefing()` imports Donald's module
  first and falls back to `tankerwatch.analytics.briefing_fallback` on `ImportError`; any other exception from
  `build()` is treated as *not ready* with the error as blocker (no trade). A `Briefing` dataclass with
  `ok`/`reasons` is also accepted (`ok` → `ready`, `reasons` → `blockers`). The fallback reads are capped at
  the simulated/replay clock like every `db.py` read.
- **Order fields.** `Order.briefing_json` (the "why"), `Order.kind` (`signal | trim | manual | flatten`),
  `Order.replay_id` and `Fill.replay_id` / `Fill.bar_ts` (replay training mode, see `docs/REPLAY.md`). The bot
  stamps them with `set_if_field()` so it also runs against an older model; `db.upsert_order` keeps stored
  values on status updates and stamps the active replay id itself.
- **Replay hiding (findings 7 and 8).** While the read cap is earlier than the real clock (a replay, or the
  simulated clock offset back) `GET /api/vessels` rows and `GET /api/vessels/{mmsi}` carry
  `hidden_during_replay: true` and `destination` / `eta` (today's values on the statics row) are `null`; the
  detail's position is the newest one at or before the clock. `GET /api/trading/equity` is capped at the clock
  and partitioned by `replay_id` (`db.equity_curve`, `equity_between`, `equity_before`).
- **Routes.** `GET /api/trading/briefing?symbol=USO` → the briefing plus `implementation: donald | fallback`;
  `GET /api/trading/practice` → `{started_at, days_elapsed, real_days, bot_return_pct,
  buy_and_hold_uso_return_pct, beats_benchmark, verdict, message}`; `POST /api/trading/reset_halt` body `{confirm: "RESET", note?}` →
  `{ok, halted, running, status}` (422 without the acknowledgement or while `live_enabled`); `GET /api/trading/portfolio` adds `zero_halted`;
  `GET /api/trading/accounts` rows add `gross_exposure`, `gross_pct`, `over_cap`, `zero_halted`;
  `GET /api/trading/orders` rows add `kind`, `trim`, `flatten`, `has_briefing`.
- **R6 bookkeeping.** kv `practice:real_days` / `practice:last_real_day` / `practice:started_at` are written by
  the scheduler's `_job_practice` only (live/hybrid only, a wall-clock UTC day counts once, only with a live AIS
  connector and a non-simulated price within a day of the wall clock; the job stands down while a replay runs
  and `count_real_day()` refuses whenever the process clock is offset). The bot never writes them.
  `TradingBot.reset_paper()` deletes all three and appends `{ts, started_at, real_days}` to kv `practice:resets`.
  `GET /api/trading/practice` uses `0` real days when missing and reports `resets` / `last_reset_at`.
- **Paper Desk (Donald).** The instrument list is `USO`/`BNO` only; the server answers 422 for any `=F` symbol
  (`futures are not tradable (R1: never borrow)`), for a sell above the holding (`R2`), for a buy above cash
  (`R1`) and, before any of the book checks, for a briefing that is not ready (`briefing not ready (R5): ...`,
  finding 5) — for every account, dashboard included. During a replay the accounts list shows the replay books
  (`replay_id` set, $100k fresh) and the practice books return when it ends. In simulation the simulator emits a price tick at least every
  15 simulated minutes so the R5 price-freshness rule can pass.

## Known failure modes of the signal

- **Stale draughts** make loadings appear late; the signal can be bearish after the barrels
  already arrived. See `METHOD.md`.
- **Geopolitics** moves oil far more than week-to-week supply on water. OPEC+ meetings, SPR
  releases, hurricanes, sanctions: none are in the model. The `compare` screen exists so you can
  see how the fleet metrics behaved on those days.
- **Correlation in simulation** is manufactured. Do not read anything into a simulated backtest;
  simulated days never count towards the practice protocol (R6).
- **Yahoo data gaps** can produce a false momentum term. The briefing (R5) refuses to trade on a
  price older than 30 minutes in market hours; if the Markets screen shows the last price is hours
  old, the bot is already standing aside.

## Operating checklist

- [ ] `trading.broker: paper`, `live_enabled: false` (default) for the whole practice protocol:
      two weeks of health check, then ≥ 90 **real-data** days (`GET /api/trading/practice`).
- [ ] Read the backtest tab weekly; note Sharpe, drawdown, hit rate, trade count, bot vs buy-and-hold USO.
- [ ] Read the "why" of each trade (`orders.briefing_json`); a trade without a briefing is a bug.
- [ ] Before any live switch: verdict `eligible`, real `starting_cash`, limits reviewed, phone
      alerts for the kill switch (not built in: watch the status bar or `/api/trading/portfolio`).
- [ ] Keep API keys for live-capable brokers out of git and out of screenshots.

If anything here is unclear, you are not ready to flip `live_enabled`. That is fine; the paper
broker is the product for now.
