# Trading risk

**Plain warning, up front:** TankerWatch is an experiment in turning public ship-tracking data
into a trading signal. It can and will be wrong. Crude oil futures are leveraged instruments on
which you can lose more than your deposit. Nothing in this repository is investment advice.
Paper trade until the live signal has a real track record you have looked at with your own
eyes, and even then only risk money you can afford to lose entirely.

## Paper by default

- `trading.broker: paper` uses the built-in paper broker: starting cash $100,000, market fills
  at the last mark moved **one tick against you**, commissions $2.50/contract on futures and $0
  on ETFs, equity curve stored in SQLite. It never talks to the internet.
- `trading.broker: alpaca` with `trading.alpaca_paper: true` (default) uses Alpaca's paper
  endpoint. No real money can move.
- `trading.broker: ibkr` connects to TWS/Gateway on port **7497** (IBKR's paper port). Port 7496
  is live.

## Paper accounts (founders' decision 2026-12-28)

- The paper broker keeps **one independent book per named account**, each opened at
  `trading.starting_cash` ($100k): `bot` (the signal bot), `jeffrey` and `donald` (the founders'
  practice desks). Names come from `trading.paper_accounts`; an unknown name is created on first
  use. Marks are shared (one market); cash, positions, fills and the equity curve are not.
- `orders`, `fills` and `equity_curve` carry an `account` column (default `bot`; older databases
  are migrated on start-up and their rows become the bot's). `POST /api/trading/order` and
  `GET /api/trading/{portfolio,orders,fills,equity}` take `account` (body or `?account=`, default
  `bot`); `GET /api/trading/accounts` lists every account with equity, cash, day P&L and open
  position count. The bot itself only ever trades `bot`.
- **Paper-only rule for dashboard orders.** An order with `origin: "dashboard"` (the Paper Desk
  card) or with any `account` other than `bot` is **always** executed on the paper broker, whatever
  `trading.broker` says, and the response carries `broker: "paper"`. A body that names a live
  broker explicitly (`alpaca`, `ibkr`) is refused with 422; the broker is chosen in config, never
  per order. Live brokers ignore `account` (one real account) and are gated as below.
- `trading.autostart_paper: true` starts the paper bot with the app in `data_mode: simulation` so
  paper trades show up on first run. It never starts a live broker.
- **Not built yet:** the 25% live hard cap. Today a real order is blocked by `live_enabled` +
  `live_ack` only (next section); do not read anything else into the paper defaults.

## The live gate

Live orders are refused unless **both** are true in `config.yaml`:

```yaml
trading:
  live_enabled: true
  live_ack: "I UNDERSTAND"      # exact phrase, case-sensitive, no extra words
```

`RiskManager.live_allowed()` checks both on every order. The Trading screen shows a padlock
with the current state; it cannot be unlocked from the UI by accident because the ack phrase is
only read from the config file. Flip them back to `false` / `""` and the next order is paper
again. When you do go live:

1. Start with the ETF proxy (`instrument: USO` on Alpaca), not futures.
2. Set `trading.starting_cash` to the real account size so the percentage limits mean something.
3. Watch the first week daily. The bot halts itself on limits (below) but it will not call you.

## Risk limits (`trading/risk.py`)

| Limit | Default | Config key | What happens |
|---|---|---|---|
| Max notional per instrument | 75% of equity | `trading.max_notional_pct` | Orders that would exceed it are rejected. Reducing orders always pass. |
| Minimum-lot rule (futures) | 1 contract if strength ≥ 0.15 and equity ≥ $7,000 | `trading.min_trade_strength`, `trading.futures_margin_per_contract` | When the scaled size rounds to 0 contracts, trade one whole contract instead of nothing, but only if it fits under the notional cap. |
| Daily loss limit | 2% of start-of-day equity | `trading.daily_loss_limit_pct` | No new risk until the next UTC day; flattening allowed. |
| Max drawdown kill switch | 10% from peak equity | `trading.max_drawdown_pct` | Bot halts, status `error`, `halted: true`. Cleared only by **Clear kill switch** on the Trading screen (`POST /api/trading/bot/unhalt`), which re-arms the risk manager and keeps the account; **Reset paper account** (`POST /api/trading/bot/reset`) wipes the paper book and is refused for a live broker. A broker that cannot be read reports a *stale* portfolio and never trips the switch. |

The bot sizes positions as `strength × max_notional / contract_notional`, rounded down to
whole contracts (or shares). Futures are lumpy: one CL contract at $70 is $70,000 of notional,
so with the original 25% cap a $100k paper account could **never** hold a single contract and
the bot never traded. The defaults were therefore changed (2026-12-28):

- `max_notional_pct: 0.75` — a $100k account may carry exactly one CL/BZ contract (≈70% of
  equity). It still cannot carry two. With $1M of equity the cap is $750k ≈ 10 contracts.
- **Minimum-lot rule** — when `strength × cap / contract_notional` rounds down to 0 but the
  signal strength is at least `min_trade_strength` (0.15), one contract fits under the cap and
  equity is at least `futures_margin_per_contract` ($7,000, a CL initial-margin estimate), the
  bot trades **one** contract. Below 0.15 strength (and for `flat`) it stays out. ETF sizing is
  unchanged: USO/BNO are sized in shares and never hit this rule.

What actually bounds the risk is not the notional cap but the **daily loss limit** (2%) and the
**drawdown kill switch** (10% from peak). One CL contract moves $1,000 per $1 of WTI, so a $10
adverse move on a $100k account (~a very bad week) trips the kill switch and halts the bot.
The risk manager still halts at the drawdown limit regardless of the sizing rule. If you want
the old, stricter behaviour set `max_notional_pct: 0.25` (the bot will then only trade futures
with ≥ $280k of equity) or trade USO/BNO for granular sizing.

## Contract specs

| Instrument | What it is | Size | Tick | Tick value | Approx. notional at $70 |
|---|---|---|---|---|---|
| **CL=F** (NYMEX WTI) | Light sweet crude futures, physically delivered | **1,000 bbl** | $0.01/bbl | **$10** | $70,000 per contract |
| **BZ=F** (ICE Brent) | Brent crude futures, cash settled | 1,000 bbl | $0.01/bbl | $10 | $70,000 |
| **MCL=F** (NYMEX Micro WTI) | One tenth of CL=F, cash settled; the live preset in the founders' risk agreement | **100 bbl** | $0.01/bbl | $1 | $7,000 |
| **USO** | ETF holding front-month WTI futures | 1 share | $0.01 | $0.01 | ≈ $70–80 per share |
| **BNO** | ETF holding Brent futures | 1 share | $0.01 | $0.01 | ≈ $30 per share |

`trading/broker.py`: `CONTRACT_MULTIPLIER = {'CL=F': 1000, 'BZ=F': 1000, 'MCL=F': 100, 'USO': 1, 'BNO': 1}`,
`TICK_SIZE = 0.01` for all five, `COMMISSION_PER_UNIT = 2.50` full-size futures / `0.85` micro / `0.0` ETF.
No feed publishes a separate micro price: `MARK_PROXY = {'MCL=F': 'CL=F'}` makes the paper broker mark
`MCL=F` from every `CL=F` price (and the bot observe `CL=F` when its instrument is `MCL=F`).

A $1 move in WTI is **$1,000 per contract**. A bad day in oil is $3–5. A bad week in 2020 or
2022 was $20+. One contract on a $100k account can lose 20% of it in a week.

## Margin realities (futures)

- Exchange initial margin on CL is typically **$5,000–7,000 per contract** and moves with
  volatility; brokers add their own. Intraday margin can be lower, which is a trap, not a gift.
- Margin is a performance bond, not the maximum loss. Losses beyond margin are debited from
  your account; below maintenance you get liquidated at the worst time.
- Futures expire monthly. The front month stops trading around the 20th; **you must roll** or be
  flat before first notice day or risk physical delivery. The bot does not roll contracts
  automatically; it trades the continuous symbol as a paper proxy. Live futures trading needs
  you to handle the roll, which is another reason to start with USO/BNO.
- April 2020: WTI settled at **−$37.63**. Negative prices are possible. Position limits in this
  app are in notional terms and would not have saved a long.
- ETFs (USO/BNO) are not leveraged and cannot go negative, but they pay roll yield / contango
  drag that makes long-term holding differ from spot.

## Known failure modes of the signal

- **Stale draughts** make loadings appear late; the signal can be bearish after the barrels
  already arrived. See `METHOD.md`.
- **Geopolitics** moves oil far more than week-to-week supply on water. OPEC+ meetings, SPR
  releases, hurricanes, sanctions: none are in the model. The `compare` screen exists so you can
  see how the fleet metrics behaved on those days.
- **Correlation in simulation** is manufactured. Do not read anything into a simulated backtest.
- **Yahoo data gaps** can produce a false momentum term. If the Markets screen shows the last
  price is hours old, stop the bot until the feed recovers.

## Operating checklist

- [ ] `trading.broker: paper`, `live_enabled: false` (default) for at least 60 live-data days.
- [ ] Read the backtest tab weekly; note Sharpe, drawdown, hit rate, trade count.
- [ ] Before any live switch: ETF proxy first, real `starting_cash`, limits reviewed, phone
      alerts for the kill switch (not built in: watch the status bar or `/api/trading/portfolio`).
- [ ] Understand your broker's margin call and liquidation policy before holding a futures
      contract overnight.
- [ ] Keep API keys for live-capable brokers out of git and out of screenshots.

If anything here is unclear, you are not ready to flip `live_enabled`. That is fine; the paper
broker is the product for now.
