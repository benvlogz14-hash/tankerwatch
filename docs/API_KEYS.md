# API keys — tonight's checklist

Do these in order. Each key goes in **one** place: the **Connectors** screen in the app
(open the card, paste the key, press **Connect**; it saves, switches the feed on and checks it). That writes it to
`config.yaml` → `keys:`. You can also paste directly into `config.yaml` or set an environment
variable `TW_KEYS__<NAME>`. Never commit `config.yaml` (it is git-ignored).

Time budget: the free ones (1–6) take about 15 minutes total. Items 7–9 are optional.

| # | Service | Needed for | Cost | Sign-up URL | Key name in `config.yaml` | Free-tier limits |
|---|---|---|---|---|---|---|
| 1 | **AISStream** | Live ship positions (the whole point) | Free | https://aisstream.io → Sign in with GitHub → "API Keys" → Create | `keys.aisstream` | Terrestrial coverage only; one WebSocket per key; message caps not published |
| 2 | **OpenSky Network** | Aircraft / jet-fuel proxy | Free | https://opensky-network.org → Register → account page → "API Client" (OAuth2 client) | `keys.opensky_client_id`, `keys.opensky_client_secret` | 4,000 credits/day (400 anonymous). Global poll = 4 credits |
| 3 | **EIA Open Data** | WTI/Brent spot, weekly US stocks | Free | https://www.eia.gov/opendata/register.php (key arrives by email) | `keys.eia` | Generous; we call it a few times a day |
| 4 | **Alpha Vantage** | Backup daily prices | Free | https://www.alphavantage.co/support/#api-key | `keys.alphavantage` | 25 requests/day; the app rations it |
| 5 | **Alpaca** | Paper trading USO/BNO via a real broker API | Free | https://alpaca.markets → Sign up → **Paper Trading** dashboard → "View API Keys" → Generate | `keys.alpaca_key`, `keys.alpaca_secret`; set `trading.broker: alpaca`, keep `trading.alpaca_paper: true` | Paper account unlimited; IEX data free |
| 6 | **Yahoo Finance, adsb.lol, Open-Meteo** | Prices, aircraft, weather | Free | No sign-up, no key | — | Unofficial / community; may rate-limit |
| 7 | **AISHub** (optional) | Second AIS source | Free *if you share a feed* | https://www.aishub.net/join-us (needs an AIS receiver reporting to them) | `keys.aishub_username`; set `connectors.aishub.enabled: true` | 1 request/min |
| 8 | **Anthropic** (optional) | AI analyst notes on each signal | Pay-as-you-go, $5 minimum | https://console.anthropic.com → API Keys → Create Key | `keys.anthropic`; set `connectors.ai_analyst.enabled: true` | None; see `COSTS.md` estimate (~$6–13/mo) |
| 9 | **Datalastic** (optional, paid) | Vessel particulars (DWT), history | Paid; 14-day trial | https://datalastic.com/pricing → trial → dashboard → API key | `keys.datalastic`; set `connectors.datalastic.enabled: true` | Credit-metered; 600 calls/min |
| 10 | **Interactive Brokers** (optional) | Alternative broker for USO/BNO (paper first); CL/BZ futures are reference prices only, never traded (R1) | Free account; ~$10/mo data bundle | https://www.interactivebrokers.com → Open Account → enable Paper Trading → install TWS or IB Gateway | No key. `trading.broker: ibkr`, `trading.ibkr.host/port/client_id` (paper port 7497, live 7496); `pip install ib_insync` | Delayed data free; real-time needs the bundle |

## Step-by-step for the four that matter

### 1. AISStream (5 min)

1. https://aisstream.io → **Sign in with GitHub** (it only uses GitHub for login).
2. Top-right menu → **API Keys** → **Create new API key**. Copy the long string.
3. App → Connectors → step 1 → paste → **Connect** (should say "It works").
4. Leave `connectors.aisstream.bounding_boxes: world` for the whole globe.

### 2. OpenSky (5 min)

1. https://opensky-network.org → **Register** → confirm email.
2. Log in → account page → **API Client** → create one; note the **client id** and **secret**
   (OpenSky moved from basic auth to OAuth2 client credentials; the app does the token exchange).
3. Connectors → `flights` row → paste both. Without them the app still polls anonymously at
   400 credits/day and leans on adsb.lol.

### 3. EIA (2 min + email wait)

1. https://www.eia.gov/opendata/register.php → name + email → key arrives by email.
2. Connectors → `prices` row → EIA field → paste → **Test**.

### 4. Alpha Vantage (1 min)

1. https://www.alphavantage.co/support/#api-key → fill the one-field form → key shown on screen.
2. Connectors → `prices` row → Alpha Vantage field → paste.

### 5. Alpaca paper (10 min) — practice orders at a real broker, no real money

Alpaca is a US broker with a free "paper" account: pretend money, real prices. TankerWatch can send
its practice orders there instead of keeping them in its own book.

1. Sign up at alpaca.markets and log in to the dashboard.
2. At the top of the dashboard switch from **Live** to **Paper**. Paper keys only work on the paper
   account, so nothing you do here can touch real money.
3. In the paper dashboard open **API Keys** and press **Generate**. You get a key id and a secret.
   Copy both now; the secret is shown once.
4. Put them in TankerWatch, one of two ways:
   - **Connectors screen** → the **Practice broker** card → paste both → **Connect**. They land in
     your git-ignored `config.yaml` under `keys:`.
   - Or environment variables: `TW_KEYS__ALPACA_KEY` and `TW_KEYS__ALPACA_SECRET` (see below).
5. **Settings → Broker** → choose `alpaca`. Leave `trading.alpaca_paper: true` in your `config.yaml` (it is on by
   default; there is no switch for it on the Settings screen).
6. The "Where orders go" card on the Trading screen should now read "Practice money at Alpaca
   (paper account)". The **Practice broker** card has a button for step 5 too.

Real money needs more than keys: `trading.live_enabled`, the typed acknowledgement and an
`eligible` practice verdict (rule R7 in `TRADING_RISK.md`). The card tells you which of the three is
missing. Never put a key in a URL, a log, a commit or a doc.

## After pasting

- Connectors → step 2 → **Use real data** (the same switch as Settings → **Data mode** → `live`).
- `hybrid` (live where keys exist, simulator fills the rest) is only for trying things out. Days when the simulator fills a gap never count towards the 90-day practice run (R6).
- The status bar shows one LED per connector: ● green live, ● amber degraded/retrying,
  ● red error, ○ gray disabled or missing key. Hover for the detail text.
- The Connectors budget meter sums `monthly_cost_usd` of enabled connectors against
  `budget.monthly_cap_usd`.

## Environment-variable alternative

```
set TW_KEYS__AISSTREAM=...            (Windows cmd)
$env:TW_KEYS__AISSTREAM="..."         (PowerShell)
export TW_KEYS__AISSTREAM=...         (bash)
```

Environment variables override `config.yaml`. Useful if two people share one machine or you
run headless on a server. A `TW_KEYS__*` value is used exactly as typed (no type coercion), so a
digit-only key keeps its leading zeros.

## Security notes

- `config.yaml` is in `.gitignore`. The API returns keys **masked** (`••••••••abcd`); the Log never prints them.
- Alpaca and IBKR keys can move real money if you later switch to live; keep `trading.live_enabled: false` until you have read `TRADING_RISK.md`.
- If a key leaks, revoke it on the provider's page; all of the above let you regenerate instantly.
