# Method

How TankerWatch turns ship positions into a trading signal. Plain English first, formula
second. Every constant below is exposed in `config.yaml` under `cargo:` and `signals:`.

## 1. From draught to cargo

### 1.1 Displacement

A floating ship displaces its own weight in water. For a box-like hull the displaced volume
is length × beam × draught; real hulls are fuller or finer than a box, which the **block
coefficient** Cb captures (1.0 = a box, tankers 0.80–0.86).

```
Δ(T) = Cb · L · B · T · ρ          tonnes
ρ = 1.025 t/m³ (seawater)          config: cargo.seawater_density
```

Class defaults (`ingest/vessel_specs.py`, `CLASS_TABLE`):

| Class | L (m) | B (m) | Design draught (m) | DWT (t) | Cb |
|---|---|---|---|---|---|
| VLCC | 330 | 60 | 22.0 | 300,000 | 0.84 |
| Suezmax | 274 | 48 | 17.0 | 157,000 | 0.83 |
| Aframax / LR2 | 245 | 42 | 14.5 | 110,000 | 0.82 |
| Panamax / LR1 | 228 | 32 | 13.0 | 75,000 | 0.82 |
| MR | 183 | 32 | 12.0 | 50,000 | 0.81 |
| Handy | 150 | 27 | 10.0 | 35,000 | 0.80 |

When AIS gives L and B but no DWT, `infer_class(L, B)` picks the nearest class and `enrich()`
fills the rest. Real L/B from the static message always override the table.

### 1.2 Laden fraction

A tanker in ballast still sits at roughly 42% of its design draught (ballast water keeps the
propeller submerged). Loading from there to the summer load line is the full cargo range:

```
T_ballast        = 0.42 · T_design                      config: cargo.ballast_draught_ratio
laden_fraction   = clamp((T_obs − T_ballast) / (T_design − T_ballast), 0, 1)
```

State thresholds: `laden` ≥ 0.75, `ballast` ≤ 0.35, otherwise `partial`; any estimate with confidence < 0.2 is reported as `unknown`.

### 1.3 Cargo tonnes and barrels

Displacement at design draught minus displacement in ballast is the deadweight actually
available; about 97% of DWT is cargo (the rest is bunkers, fresh water, stores):

```
cargo_tonnes = laden_fraction · 0.97 · DWT               config: cargo.cargo_share_of_dwt
cargo_bbl    = cargo_tonnes · bbl_per_tonne              config: cargo.bbl_per_tonne (7.33)
```

We scale by DWT rather than by raw Δ(T_obs) − Δ(T_ballast) because Δ is sensitive to Cb error
while DWT is a published number; the two agree within a few percent for a well-formed hull.

Barrels per tonne depend on density. API gravity → bbl/t (at 60 °F):

| Grade | API | Density (kg/m³) | bbl/tonne |
|---|---|---|---|
| Heavy (Maya, Western Canadian Select) | 20–22 | 920–930 | 6.8 |
| Medium sour (Arab Medium, Urals) | 28–32 | 865–885 | 7.1–7.3 |
| Light sweet (WTI, Bonny Light) | 35–40 | 825–850 | 7.6–7.8 |
| Condensate | 45–60 | 740–800 | 8.2–8.5 |

```
bbl_per_tonne = 6.2898 / SG,   SG = 141.5 / (API + 131.5)
```

Default 7.33 is the industry round number for a medium crude. The simulator and the fleet
aggregates use it; per-region overrides are a planned refinement (export region → typical
grade).

### 1.4 Speed is not used

Textbooks say a laden crude tanker cruises slower (≈ 11.5–12.5 kn) than the same ship in ballast (≈ 12.5–14 kn), and the
app used that as a weak hint until December 2026. Real tracks do not show it. In US waters in 2022 (NOAA, 807 crossings of
453 tankers whose typed draught really changes):

| | empty | full |
|---|---|---|
| Aframax, sailing away | 12.1 kn | 12.9 kn |
| Suezmax, sailing away | 12.1 kn | 13.3 kn |
| VLCC, sailing away | 11.9 kn (only 4 crossings) | 12.7 kn |
| arriving, all | no usable difference | |

The old hint would have called most full ships that sail away empty. So a tanker without a draught is now `unknown` and
adds no barrels, instead of being guessed full because it is slow. This is one year in US waters; if another sea shows a
steady difference it can come back with numbers from there. How it was measured: `results/ships/donald/speed.py`.

### 1.5 Confidence model

```
confidence = age_factor · dims_quality          (halved if the draught is implausible)

age_factor:   1.0 fresh → 0.6 at stale_draught_hours (72 h, config cargo.stale_draught_hours; code STALE_AGE_FLOOR),
              0.85 when the age is unknown
dims_quality: 1.0 measured L×B×DWT | 0.85 class inferred from L×B | 0.7 class only | 0.5 nothing known
implausible:  draught > 1.15 × design or < 0.25 × design (typo, wrong units, wrong class) ⇒ × 0.5
no draught    ⇒ 0.0, state `unknown` (speed is not a stand-in, see 1.4)
```

Any estimate below 0.2 is reported as `unknown` regardless of its laden fraction. Confidence
weights every fleet aggregate: a vessel at 0.3 contributes 0.3 of its barrels.

## 2. Fleet aggregates (`analytics/fleet.py`)

Computed per region (`analytics/regions.py`: Persian Gulf, Red Sea, US Gulf, North Sea,
West Africa, Med, Singapore, China, ...) and globally, every 6 *simulated* hours in simulation
(6 real seconds at the default ×60 speed) and every 10 min live (`scheduler.py` `SIM_INTERVALS_H` /
`LIVE_INTERVALS`). The signal job runs every simulated day in simulation and hourly live.

| Feature | Definition |
|---|---|
| `laden_tonnes_at_sea` / `laden_bbl` | Σ confidence-weighted cargo of vessels with state `laden` or `partial`, outside port polygons |
| `floating_storage_bbl` | Cargo of **laden** vessels with SOG < 1 kn for ≥ 7 consecutive days, outside any port polygon |
| `loadings_bbl_per_day` | For vessels inside an **export** region: positive draught change over the window × DWT share → barrels, divided by window length |
| `discharges_bbl_per_day` | Same with negative draught change inside an **import** region |
| `avg_laden_speed_kn` | Mean SOG of laden vessels underway (SOG ≥ 3 kn) |
| `tonne_miles` | Σ cargo_tonnes × great-circle distance travelled in the window |
| `jet_fuel_proxy` | Airborne aircraft count (OpenSky + adsb.lol), z-scored vs 30-day history |

Floating storage definition in one sentence: **a full tanker that has not moved for a week
and is not in a port is a floating tank.** Anchorage waiting is the main false positive, which
is why port polygons are coarse and generous (they include the usual anchorages).

Loadings detection in one sentence: **if a ship's reported draught goes up while it sits in
the Persian Gulf, it loaded.** Because draught updates are lumpy, loadings are integrated over
a 24 h window and smoothed with a 3-day mean before use.

## 3. Signal (`analytics/signals.py`)

### 3.1 Z-scores

Each feature is standardized against its own trailing window (default 60 days,
`signals.lookback_days`):

```
z_i = (x_i − mean_60(x)) / std_60(x)      clipped to ±3
```

### 3.2 Blend

```
signal = Σ w_i · z_i          weights in config signals.weights
```

Default weights and the reasoning:

| Component | Weight | Why the sign |
|---|---|---|
| supply_on_water | −0.35 | More laden barrels afloat → more supply arriving → bearish |
| floating_storage | −0.25 | Storage building = nobody wants it now → bearish; drawdown → bullish |
| loadings | −0.20 | Exporters loading hard → bearish a few weeks out |
| discharges | +0.10 | Strong discharges = demand pull → mildly bullish |
| jet_fuel | +0.10 | More flights → more jet demand → bullish |
| momentum | +0.20 | 10-day CL=F return (`signals.MOMENTUM_WINDOW`); trend following, dampens fighting the tape |

Direction: `long` if signal > +0.25, `short` if < −0.25, else `flat`. Strength =
min(|signal| / 2.0, 1). (The bot maps `short` and `flat` to "sell to cash and wait": R2, long-only.) The `explanation` field is generated from the three largest
|w_i · z_i| terms in plain English ("Supply on water is 1.4σ above its 60-day mean, the
largest bearish contributor...").

### 3.3 Backtest protocol

The Signals screen's backtest (`analytics/signals.py::backtest_frame`, `GET /api/signals/backtest`) is a
**research harness for the signal, not a replay of the bot**. Walk-forward, no look-ahead:

1. For each day D in the stored history, compute features using only data with ts < D 00:00 UTC.
2. Standardize with the trailing window ending at D−1.
3. Signal at D becomes the position held through D+1: `clamp(value, −1, 1)` of one fully invested
   unit of the CL=F **reference** price (one-day lag so the fill is realistic). This rule goes
   **short** when the signal is bearish — something the bot is forbidden to do (R1 no futures,
   R2 long-only), so the card says so on screen.
4. P&L = position × next-day return; every unit of turnover costs `COST_PER_TRADE` (0.02 %,
   ≈ one tick of slippage plus a $2.50/contract futures commission).
5. Report: Sharpe (daily returns × √252), max drawdown, hit rate, trade count, and the
   parameters used. With fewer than `MIN_HISTORY_DAYS` (10) days the signal stays flat and the
   report shows Sharpe 0.0 rather than a number.

The bot's own rule — long-only USO/BNO, whole shares, cash account, sell to cash on a bearish or
neutral signal — is what `research/sweeps.py` evaluates (`docs/RESEARCH.md`), and the blind replay
(`docs/REPLAY.md`) runs the real bot on past dates.

In simulation mode the history is synthetic and correlated by construction; a good simulated
Sharpe proves the plumbing, not the edge. Simulated days never count towards the practice
protocol (R6). Run at least 60 live days before believing a number.

## 4. Known weaknesses and how to improve them

| Weakness | Effect | Mitigation now | Better later |
|---|---|---|---|
| **Terrestrial AIS gaps** — free feeds hear ships within ~40–60 nm of a receiver | Mid-ocean laden tonnage is undercounted; "at sea" skews coastal | Dead-reckon from last position at last SOG/COG for up to 48 h; confidence decays | Satellite AIS (Spire/Kpler/VesselFinder) for one or two key lanes |
| **Draught staleness** — manual entry, often unchanged for days | Loadings appear late or lumpy; some laden ships read as ballast | Age-decayed confidence; speed prior; 3-day smoothing | Infer load events from port dwell time + draught jump at departure |
| **Dark fleet / spoofing** — AIS off, wrong MMSI, fake positions (sanctioned trades) | Undercount in Venezuela/Iran/Russia lanes; occasional ships "on land" | Drop positions on land or with implausible speed (> 25 kn or > 500 nm jump); tag gaps > 12 h as `dark` | Cross-check with satellite SAR detections (paid) |
| **Port polygon errors** — coarse boxes | Anchored ships inside a box are not storage; ships just outside count as loading | Generous boxes; floating-storage needs 7 days | Replace boxes with real port and anchorage polygons (e.g. from OSM `seamark:` data) |
| **Class inference** — ~15% of tankers broadcast no dimensions | DWT wrong by a class step (±40%) | Weighted by lower confidence (0.70) | Resolve by IMO via Datalastic/VesselFinder once, cache forever |
| **Grade mixing** — one bbl/t for all cargo | ±5% barrel error by region | Config override | Region → typical API gravity table |
| **Short history** | Z-scores unstable in the first 60 days | Signal stays `flat` with < 10 days (`MIN_HISTORY_DAYS`); the backtest then reports Sharpe 0.0, not a number | Backfill with purchased history |
| **Signal is slow** — supply changes play out over weeks | Daily signal whipsaws on noise | Momentum term; `flat` band ±0.25 | Weekly rebalancing, or require two consecutive days in the same direction |

None of this is unknown to the commercial providers; it is why they cost what they cost. The
value of this app is seeing the same inputs they see, at a price where being wrong is cheap.
