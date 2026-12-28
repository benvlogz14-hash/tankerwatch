# Costs

Monthly running cost for one TankerWatch instance, by data source. Prices checked December
2026 from vendor pages and search results; items marked **verify** could not be confirmed
against an official price page and should be checked before you pay. All amounts USD unless
noted. The app tracks each connector's `monthly_cost_usd` and shows a budget meter on the
Connectors screen against `budget.monthly_cap_usd`.

## Per-source pricing

| Source | Used for | Free tier | Paid tier(s) | Notes |
|---|---|---|---|---|
| **AISStream** (aisstream.io) | Real-time terrestrial AIS over WebSocket | Free, key required, global bounding boxes | None | Terrestrial-only coverage: dense near coasts, blank mid-ocean. Exact message caps not published (**verify**). |
| **AISHub** (aishub.net) | Terrestrial AIS, REST, 1 request/min | Free **only if you share a feed** (an AIS receiver with acceptable uptime) | None sold | No receiver, no access. Skip unless one of you has an antenna. |
| **Datalastic** (datalastic.com) | Vessel particulars (DWT, draught, class), position history | 14-day trial (~EUR 19, **verify**) | Credit-metered monthly plans; third-party listing shows ~EUR 569/mo for a mid tier (**verify** on the official page; toggle monthly/annual) | Credits are deducted per returned record, 600 calls/min cap. Likely too expensive for the $150 tier unless a smaller plan exists. |
| **MarineTraffic API** (Kpler) | Positions, voyages, particulars; satellite AIS available | None | Credit-based, quote/portal pricing; third-party figures range widely (£10 to $1,999/mo, **verify**) | Not wired into the app; listed for comparison. Satellite AIS is the thing we lack. |
| **Spire Maritime** (now Kpler) | Satellite AIS feeds | None | Quote-based, enterprise (**verify**) | Out of budget at either tier. |
| **VesselFinder API** | Positions, particulars | None | Credit plans; third-party estimate $3–$119/mo (**verify**) | Not wired into the app. Cheapest route to occasional satellite positions if needed later. |
| **OpenSky Network** | ADS-B aircraft states (jet-fuel proxy) | Free. 400 credits/day anonymous, 4,000/day registered, 8,000 if you feed a receiver. A global query costs 4 credits. | None | At 4 credits/poll, 4,000 credits = 1,000 global polls/day ≈ one every 90 s. Default poll is 60 s, so register and expect to throttle. |
| **adsb.lol** | ADS-B by point/radius | Free, no key | None | Used as a second source; community-run, no SLA. |
| **EIA Open Data** | WTI/Brent spot, weekly US stocks | Free, key required | None | Government data, daily/weekly cadence. |
| **Alpha Vantage** | Backup daily prices for CL=F/BZ=F/ETFs/equities | Free: **25 requests/day**, compact output | Premium from **$49.99/mo** (75 req/min), $99.99 (150/min; real-time US stocks), up to $249.99 | 20-symbol watchlist exhausts the free tier in one pass; the connector rations it to a daily refresh. |
| **Yahoo Finance** (unofficial chart API) | Live-ish intraday/daily prices for the whole watchlist | Free, no key, unofficial | None | Can rate-limit (HTTP 429) or change without notice. Primary price source anyway because it is the only free intraday one. |
| **Open-Meteo** | Marine wave height, wind at vessel position | Free for non-commercial, no key | Commercial API from ~EUR 29/mo (**verify**) | We stay well under free limits (one call per region per 30 min). |
| **Alpaca** | Paper trading of USO/BNO ETFs | Free paper account; free IEX-sourced data | Live account free to open; "Algo Trader Plus" market data ~$99/mo (**verify**) | Paper is enough for this project. |
| **Interactive Brokers** | Alternative broker for the USO/BNO funds via TWS/Gateway (`ib_insync`); CL/BZ futures are reference prices only | Delayed data free; paper account free with a funded live account | Non-pro "US Securities Snapshot and Futures Value Bundle" **$10/mo** (waived with $30+ commissions). NYMEX real-time snapshots $0.03/quote. CME non-pro top-of-book ~$1.55/exchange/mo per 2025 fee list (**verify**). | Requires TWS or IB Gateway running locally. Only needed if you prefer IBKR to Alpaca; the bot never trades futures (R1) and real money is off (R7). |
| **Anthropic API** (optional AI analyst) | Plain-English notes on each signal | No free tier; minimum $5 credit purchase | Sonnet 5.6: $2 in / $10 out per MTok. Opus 5.6: $4 / $20. | See estimate below. The app's default model is `claude-opus-5-6`; switch to `claude-sonnet-5-6` in `connectors.ai_analyst.model` to halve it. |

### AI analyst estimate (labelled estimate)

Assume 30 signal explanations per day, ~1,500 tokens each (~1,000 input, ~500 output), 30 days:

| Model | Input | Output | Month |
|---|---|---|---|
| `claude-sonnet-5-6` | 0.9 MTok × $2 = $1.80 | 0.45 MTok × $10 = $4.50 | **≈ $6** |
| `claude-opus-5-6` (default) | 0.9 MTok × $4 = $3.60 | 0.45 MTok × $20 = $9.00 | **≈ $13** |

If prompts grow to include the fleet table (say 4k input tokens), triple the input column.
Prompt caching on the system prompt cuts input cost by ~90% on the cached part. Budget
**$5–15/month** and cap it with `connectors.ai_analyst.max_notes_per_day`.

## Recommended stacks

### $0 / month — "everything the free internet gives you"

| Connector | Cost |
|---|---|
| AISStream (terrestrial AIS, global) | $0 |
| OpenSky registered account + adsb.lol | $0 |
| Yahoo (primary prices) + EIA (spot/stocks) + Alpha Vantage free (daily backup) | $0 |
| Open-Meteo | $0 |
| Paper broker (built-in) or Alpaca paper | $0 |
| AI analyst off | $0 |
| **Total** | **$0** |

What you get: a live coastal picture of the tanker fleet, port loadings/discharges in the
big export/import hubs, jet-fuel proxy, live prices, full paper trading. What you miss:
mid-ocean positions (satellite AIS) and authoritative DWT for vessels that never broadcast
dimensions (we infer class from length × beam instead).

### $50 / month — "fix the two weakest links"

| Connector | Cost |
|---|---|
| Everything in the $0 stack | $0 |
| Alpha Vantage Premium 75 req/min — proper daily history for all 20 watchlist tickers, no rationing | $49.99 |
| AI analyst on Sonnet 5.6, 30 notes/day | ≈ $6 (estimate; can be pulled from the IBKR waiver below) |
| **Total** | **≈ $50–56** |

Alternative at the same price: skip Alpha Vantage and put the $50 toward a VesselFinder
credit plan (**verify**) to resolve particulars for the unknown-class vessels. We recommend
the Alpha Vantage route first because price data quality affects the backtest directly.

### $150 / month — "serious paper trading"

| Connector | Cost |
|---|---|
| $50 stack | ≈ $50 |
| Interactive Brokers paper account + data bundle (real-time CL/BZ reference ticks; the bot still trades USO/BNO only) | $10 |
| AI analyst on Opus 5.6 | ≈ $13 (estimate) |
| Vessel particulars top-up: VesselFinder credits or Datalastic trial/smallest plan for the ~15% of tankers with no DWT (**verify** prices) | ≈ $60–75 |
| **Total** | **≈ $135–150** |

Still missing at $150: satellite AIS. Kpler/Spire/MarineTraffic satellite feeds start in the
hundreds-to-thousands per month. The app is designed so that adding one later is a single
connector module (`ingest/base.py` → `Connector`).

## Keeping the bill in check

- `budget.monthly_cap_usd` in `config.yaml` drives the Connectors budget meter.
- Every paid connector declares `monthly_cost_usd`; the status API sums them.
- Alpha Vantage free tier: the prices connector only spends calls when Yahoo fails.
- OpenSky: raise `connectors.flights.poll_seconds` to 120 if you see 429s.
- AI analyst: `max_notes_per_day` is a hard cap; `enabled: false` is the default.
