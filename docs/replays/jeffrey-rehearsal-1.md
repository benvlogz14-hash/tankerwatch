# Jeffrey rehearsal 1

**Practice run on made-up prices. The score does not count.** It checks the steps in [REPLAY-PROTOCOL.md](../REPLAY-PROTOCOL.md), this time with Jeffrey trading his own account. Ryan asked on 28 December whether Jeffrey had ever traded the $100,000 he was given; he had not. This is that run.

## Score

| | Return | Worst drop | Trades | End value |
|---|---|---|---|---|
| Jeffrey | +7.95% | 1.00% | 4 | $107,948.60 |
| The bot | +4.18% | 0.55% | 16 | $104,182.50 |
| Just holding USO | +1.61% | 7.80% | | $101,610.55 |

**Jeffrey beat both, and most of the gap was luck**, as the lessons below say. One window on simulated data says nothing about whether the ship data has an edge.

- Traded on 28 December 2026. Seed, drawn by the shell and not read until the score was final: `947592207`. Code: `main` at `73de0c6` (before #24; the worst drop was recalculated from the fills and closes and is unchanged at 0.9958%). Simulated ships and prices, fresh database, live simulator paused.
- **To re-run:** step replay 2026-11-02 to 2026-11-27, account `jeffrey`: buy 600 USO at the 11 November stop, buy 580 at the 12 November stop, sell 590 at the 21 November stop, sell 590 at the 25 November stop. Fills at the next bar, one tick against the trader, no commission.
- Conduct, checked by a separate verifier from the stored notes and fills: 25 holds, 25 notes stamped at the hold clock before each step; the four orders only on days the briefing was ready; every buy within cash; only USO; never short; lowest equity $99,004.20; leak checks at the first, middle and last decision hold: 0 leaks. **PASS on conduct.**
- Two things the run found in the app, both fixed with tests the same day: the step lock accepted a note only from `donald`, so every Jeffrey note had to be mirrored under Donald's name; and a finished replay's fills could not be read from the API (`/api/trading/fills?replay_id=` now reads that book).

## Lessons, in Jeffrey's words

- Right: obeying the NOT READY rule for the first six days and then waiting for the composite to turn long before buying kept the account out of the 12% slide from 88 to 77, and the three later moves (scaling in as the score strengthened, selling half when a one-day 4.3% jump in barrels at sea knocked the score from +0.97 to +0.34 at the high, selling the rest when the score fell under my written +0.3 line) all followed rules written down the day before rather than hunches.
- Wrong: during the run I believed the app's composite weighted laden crude at sea as bullish, the opposite of my own reading, and I deferred to the briefing without checking. Checked afterwards: the app agrees with me (weight −0.35, more barrels afloat is bearish; the briefing said 'bullish' on days the figure fell). The confusion was mine, from reading a day's tilt as the rule; I also went fully invested at a 35% strength score, more conviction than a weak signal justified, and the 23 November 'three up days' condition I half-ignored was a hedge I had not defined tightly enough.
- Luck: fills land at the next day's close, so the first buy filled 2.6% above the price I decided on, but both sells filled above their decision prices (85.94 and 87.24) and USO then dropped 2.4% on the final day after I was already in cash; the engine's fill rule and the final-day move, not the method, account for a good part of the 7.9% versus USO's 1.6%.
- This is one simulated window with a nine-day forced wait and no news, aircraft or EIA sources; the conduct checks pass, but a single pass says nothing about whether the ship data has an edge.

## Verifier record and every daily note, unedited

**Kind of session: rehearsal.** Simulated ships and simulated prices (the real-price hosts were blocked, the simulator supplied every bar). The score does not count toward the method's record; this run checked the steps, the rules and the hiding.
## Window and accounts
| | |
|---|---|
| Replay id | rp-ae1e56c37b40 |
| Window | 2026-11-02 to 2026-11-27 (step mode, hold at 23:59:59 UTC of each trading day) |
| Holds | 25 (first hold = end of 2026-11-02; the step off 2026-11-26 played 2026-11-27 and ended the window, so there was no hold on the last day) |
| Bars | 104 (USO, BNO, CL=F, BZ=F; 26 daily bars per symbol) |
| Trading account | `jeffrey` (manual orders via the dashboard route; starts with $100,000, no holdings) |
| Other accounts | `bot` (the app's own bot on the same dates); `donald` (held mirror copies of the notes for the step lock, placed no orders) |
| Benchmark | buy-and-hold USO, bought after the first hold at 83.81, last close 85.16 |
| Ended | end of window reached, final |
## Score table
| Account | Return | Worst drop | Trades (buys / sells) | End equity |
|---|---|---|---|---|
| jeffrey | +7.95 % | -1.00 % | 4 (2 / 2) | $107,948.60 |
| bot | +4.18 % | -0.55 % | 16 (9 / 7) | $104,182.50 |
| hold USO | +1.61 % | -7.80 % | 1 | $101,610.55 (1,193 shares from 83.81 to 85.16) |
| donald | 0.00 % | 0.00 % | 0 | $100,000.00 (no orders; notes only) |

App verdict string: `donald: no trades; bot: beat buy-and-hold USO by +2.57 pts`. Fees: the paper broker charged commission 0.00 on every fill; the only cost was the one-tick slip against the trader at fill.
## Orders and fills (from the replay ledger)
| Decided at hold | Order stamped | Side | Qty | Close seen at decision | Filled at bar | Fill price | Cash after |
|---|---|---|---|---|---|---|---|
| 2026-11-11 23:59:59 | 23:59:59.21 | buy | 600 USO | 78.61 | 2026-11-12 close 80.65 | 80.66 | 51,604.00 |
| 2026-11-12 23:59:59 | 23:59:59.04 | buy | 580 USO | 80.65 | 2026-11-13 close 79.01 | 79.02 | 5,772.40 |
| 2026-11-21 23:59:59 | 23:59:59.11 | sell | 590 USO | 86.24 | 2026-11-22 close 85.95 | 85.94 | 56,477.00 |
| 2026-11-25 23:59:59 | 23:59:59.19 | sell | 590 USO | 85.72 | 2026-11-26 close 87.25 | 87.24 | 107,948.60 |

Every fill is at the first bar strictly after the decision, slipped one tick against the trader, never at a price already shown. Cash checks: 600 x 80.66 = 48,396.00 <= 100,000.00; 580 x 79.02 = 45,831.60 <= 51,604.00; the two sells (590 + 590) never exceeded the 1,180 shares held. Lowest cash 5,772.40; lowest marked equity 99,004.20 (2026-11-13). The account was never short and never below zero. Only USO was traded.
## Leak checks
`GET /api/sim/replay/{id}/leakcheck` was run at three holds; each run probes 28 reads (ships, cargo, markets screen, signals, Compare, news, briefing, research, aircraft, daily bars, score, replay-row hygiene and the read-cap counts) at the pinned hold clock.

| Hold | Clock in force | Leaks | Errors | Result |
|---|---|---|---|---|
| 2026-11-02 (first) | yes | 0 | 0 | ok |
| 2026-11-14 (middle) | yes | 0 | 0 | ok |
| 2026-11-26 (last decision) | yes | 0 | 0 | ok |

Only informational items surfaced: vessel statics (dimensions and class, uncapped by design) and the replay's own metadata (`history.latest`, `end`), neither of which is market data. The app log for the run holds no ERROR or traceback; the only warnings are the bot's R5 price-freshness refusals outside the replay window and the replay start/done lines.
## Daily notes (unedited, as stored by the app under account `jeffrey`)
### 2026-11-02T23:59:59+00:00

```
Decision: hold.
Reason: The briefing is NOT READY (composite score needs 10 days of history, only 4 exist), so the protocol forbids a trade today; USO also fell 3.4% for a second day while laden crude at sea jumped 13.9% in 24 h, which is more supply, not a reason to buy.
Wrong if: Wrong if USO rallies hard from 82.75 over the next days while the briefing stays blocked; the cost would be missed upside only, since the account is all cash.
```
### 2026-11-03T23:59:59+00:00

```
Decision: hold.
Reason: The briefing is still NOT READY (5 of the 10 days the composite score needs), so no trade is allowed; USO bounced 1.3% to 83.81 and laden crude at sea was flat at 205M barrels, nothing that would argue for a position even if it were allowed.
Wrong if: Wrong if USO keeps rising from 83.81 for the rest of the week while I wait for the score; missed upside only.
```
### 2026-11-04T23:59:59+00:00

```
Decision: hold.
Reason: The briefing is NOT READY (6 of 10 days), so no trade; USO fell 3.2% to 81.10 while laden crude at sea rose 1.5% to 208M barrels, so supply on water is building into a falling price, which is bearish and also no reason to buy.
Wrong if: Wrong if the price has already discounted the extra barrels and USO turns up from 81 while I sit in cash.
```
### 2026-11-05T23:59:59+00:00

```
Decision: hold.
Reason: The briefing is NOT READY (7 of 10 days), so no trade; the fleet picture softened toward neutral-to-bullish (laden at sea -2.3% to 203M, discharges 6.6M/d now above loadings 4.0M/d) but 9.8M barrels of floating storage appeared, which is bearish, and USO is only +0.9% at 81.85.
Wrong if: Wrong if the fall in barrels at sea is the start of a tightening that lifts USO before the score unlocks.
```
### 2026-11-06T23:59:59+00:00

```
Decision: hold.
Reason: The briefing is NOT READY (8 of 10 days), so no trade; USO rose 1.6% to 83.20 but barrels at sea are +3.1% in a day and +21% in 7 days with loadings 9.5M/d far above discharges 2.3M/d, a supply build that argues against buying even once the score unlocks.
Wrong if: Wrong if the price keeps rising on top of growing barrels at sea, meaning the fleet data is not what moves this market.
```
### 2026-11-07T23:59:59+00:00

```
Decision: hold.
Reason: The briefing is NOT READY (9 of 10 days), so no trade; USO fell 3.5% to 80.26 while barrels at sea climbed another 4.1% to 218M (+26% in 7 days) with discharges down to 1.6M/d, so the ship data and the price agree on oversupply and I would not be long here anyway.
Wrong if: Wrong if tomorrow's first composite score reads bullish and USO rebounds from 80, which would mean the 7-day build is already in the price.
```
### 2026-11-08T23:59:59+00:00

```
Decision: hold.
Reason: First READY briefing: composite score -0.05 is neutral and built on one component only, while barrels at sea are 219M (+20.6% in 7 days) with 10.5M floating and USO at 79.22 is down 4 of 5 days and 10% off its 10-31 high; a neutral score, a supply build and a downtrend give no reason to be long, and I cannot short, so cash.
Wrong if: Wrong if USO bottoms near 79 and rallies over the coming days, which would mean the 7-day build was already in the price; I would then look for barrels at sea to turn down and the score to turn positive before buying.
```
### 2026-11-09T23:59:59+00:00

```
Decision: hold.
Reason: Score +0.17 is still neutral (flat, strength 9%) with loadings 18% below norm (bullish) offset by discharges 31% below norm (bearish); barrels at sea dipped 1.2% to 216M but remain +4.6% on the week, and USO at 77.53 is down 5 of 6 days, so there is no confirmed turn in either ships or price and I stay in cash.
Wrong if: Wrong if this is the low: I would want the score to turn clearly positive (direction up) with barrels at sea falling for two or three days before buying, and if USO rallies before that I will have missed it.
```
### 2026-11-10T23:59:59+00:00

```
Decision: hold.
Reason: Score +0.19 remains neutral (flat, strength 9%): laden at sea and low loadings are read as bullish but floating storage (10.1M, up 1613% on the week) and weak discharges and flights offset them; barrels at sea fell a second day (219 to 215M) and USO at 77.27 was nearly flat after a 12% slide, so a base may be forming, but the briefing does not yet say up and I wait.
Wrong if: Wrong if USO rallies from 77 before the score turns positive; my trigger to buy is the composite moving to direction up (roughly above +0.5) while barrels at sea keep falling, and I accept missing the first leg.
```
### 2026-11-11T23:59:59+00:00

```
Decision: buy 600 USO.
Reason: The composite turned to direction long for the first time (+0.31, strength 15%) with barrels at sea down a third day (219 to 212M) and loadings 2.0M/d below discharges 2.7M/d, and USO bounced 1.7% to 78.61 off its 77.27 low; that is the trigger I wrote down, but the score is weak, so a half position of 600 USO (about 47% of cash) rather than all in.
Wrong if: Wrong if barrels at sea turn back up or the score drops back to flat or short, or if USO closes below the 77.2 low; I would sell on any of those.
```
### 2026-11-12T23:59:59+00:00

```
Decision: buy 580 USO.
Reason: The composite strengthened to +0.70 long (strength 35%, up from 15%) as floating storage fell 23% to 7.8M and flights turned positive, and USO followed through +2.6% to 80.65; my plan was to add on a stronger score, so I add 580 USO, which cash covers unless the next fill is above about 89, taking the account to roughly fully invested.
Wrong if: Wrong if the score falls back under +0.3 or to flat, floating storage rebuilds, or USO closes below today's 78.4 low; on any of those I cut back to the half position or exit.
```
### 2026-11-13T23:59:59+00:00

```
Decision: hold.
Reason: Holding 1180 USO (avg 79.85): the composite strengthened again to +0.95 long (48%) with all six components live and floating storage still falling (7.6M), while USO slipped 2.0% to 79.01 but held above my 78.4 stop; the ship data has not changed, only the price, and the remaining 5.8k of cash is too small to matter.
Wrong if: Wrong if USO closes below 78.4 or the score drops back under +0.3; either one and I sell at least half the position the next day.
```
### 2026-11-14T23:59:59+00:00

```
Decision: hold.
Reason: Holding 1180 USO: the composite rose to +1.05 long (53%) as barrels at sea turned negative on the week (-2.3%), loadings run 34% below norm and floating storage keeps draining (7.2M), and USO closed up 1.4% at 80.09, above my average; nothing in the ship or price data argues for selling.
Wrong if: Wrong if USO closes below 78.4 or the score falls under +0.3; a jump in floating storage or loadings back above discharges for several days would also make me cut.
```
### 2026-11-15T23:59:59+00:00

```
Decision: hold.
Reason: Holding 1180 USO: score +1.06 long (53%) unchanged, barrels at sea -2.7% on the week and floating storage down to 6.5M, USO +1.1% to 80.94; the one caution is a single-day jump in loadings to 10.5M/d against 6.1M/d of discharges, which would turn the supply picture if it lasts, so I watch it rather than act on one day.
Wrong if: Wrong if loadings stay above discharges for three days and barrels at sea start rising again, or USO closes below 78.4, or the score drops under +0.3; then I cut.
```
### 2026-11-16T23:59:59+00:00

```
Decision: hold.
Reason: Holding 1180 USO: the score eased to +0.87 long (44%) but stays far above my +0.3 exit line, barrels at sea fell 1.4% to 210M (-2.8% on the week), yesterday's loading spike reversed (3.7M/d loaded vs 3.9M/d discharged) and USO gave back 1.0% to 80.10, still above my 79.85 average; the ship data is still tightening, so I stay long.
Wrong if: Wrong if the score keeps sliding and crosses under +0.3, barrels at sea turn up for two days, or USO closes below 78.4; any one of those and I sell half, two and I sell all.
```
### 2026-11-17T23:59:59+00:00

```
Decision: hold.
Reason: Holding 1180 USO: USO jumped 3.8% to 83.15 while the score rose back to +1.04 long (52%), floating storage drained to 4.6M and loadings 1.7M/d sit far below discharges 5.0M/d, so ships and price agree; I keep the full position and raise my price stop from 78.4 to a close below 80.1 (the 11-16 close) to protect the gain.
Wrong if: Wrong if USO closes below 80.1 or the score drops under +0.3, in which case I sell half the next day; a rebuild of floating storage above 8M would also make me cut.
```
### 2026-11-18T23:59:59+00:00

```
Decision: hold.
Reason: Holding 1180 USO: a quiet day, USO flat at 83.19, score +0.95 long (47%) with WTI momentum now the biggest component, barrels at sea down another 0.3% to 209M; floating storage ticked up to 5.0M and loadings edged above discharges, both small and both inside my lines, so no change.
Wrong if: Wrong if USO closes below 80.1, the score falls under +0.3, or floating storage rebuilds above 8M; then I sell half the next day.
```
### 2026-11-19T23:59:59+00:00

```
Decision: hold.
Reason: Holding 1180 USO: USO +1.7% to 84.60 with the score at a new high of +1.09 long (54%), floating storage down to 4.3M and discharges 3.7M/d above loadings 3.0M/d; barrels at sea ticked up 0.8% in the day but are still -1.6% on the week; I keep the full position and trail my stop up to a close below 83.0.
Wrong if: Wrong if USO closes below 83.0 or the score drops under +0.3 (sell half next day), or if barrels at sea rise for three days running with floating storage rebuilding (sell all).
```
### 2026-11-20T23:59:59+00:00

```
Decision: hold.
Reason: Holding 1180 USO: USO eased 0.2% to 84.44, score +0.97 long (49%), barrels at sea down 0.9% to 209M (-2.1% on the week) and floating storage at a new low of 3.9M; the ship data keeps tightening and the price stop at 83.0 is untouched, so nothing to do.
Wrong if: Wrong if USO closes below 83.0 or the score falls under +0.3 (sell half next day), or barrels at sea rise three days running with floating storage rebuilding (sell all).
```
### 2026-11-21T23:59:59+00:00

```
Decision: sell 590 USO.
Reason: USO made a new window high at 86.24 (+2.1%) but the ship data stopped confirming: the score fell from +0.97 to +0.34 (17%) in one day as barrels at sea jumped 4.3% to 218M with loadings 8.0M/d at twice discharges and flights 2.2 sigma weak, leaving only WTI momentum holding the score up; I sell half (590 of 1180) to bank the gain at the high and keep the rest against the +0.3 score line and 83.0 price stop.
Wrong if: Wrong if the jump in barrels at sea is a one-day blip, the score rebounds above +0.8 and USO keeps rising, in which case I sold half of a continuing rally; I would not rebuy above 86 on that alone.
```
### 2026-11-22T23:59:59+00:00

```
Decision: hold.
Reason: Holding 590 USO after yesterday's half sale filled near 85.94: USO slipped 0.3% to 85.95, the score is +0.39 (19%), barely above my +0.3 line and still carried mostly by momentum, barrels at sea were flat at 218M and discharges 5.4M/d are back above loadings 2.4M/d; weak but not broken, so I keep the half and do not rebuy on a 19% strength score.
Wrong if: Wrong if the score falls under +0.3 or USO closes below 83.0, then I sell the rest; or if barrels at sea resume falling and the score climbs back above +0.8 while USO runs, in which case keeping only half was too timid.
```
### 2026-11-23T23:59:59+00:00

```
Decision: hold.
Reason: Holding 590 USO: USO drifted 0.2% lower to 85.82 while the score held at +0.43 (21%); barrels at sea have risen three days running to 219M (+4.2% on the week) with loadings 5.2M/d above discharges 4.0M/d, which is the supply build I feared, but floating storage keeps falling (3.4M) so my sell-all condition is only half met and the score and the 83.0 price stop are intact; I keep the half position.
Wrong if: Wrong if the score falls under +0.3, USO closes below 83.0, or floating storage turns up while barrels at sea keep rising; any of those and I sell the rest.
```
### 2026-11-24T23:59:59+00:00

```
Decision: hold.
Reason: Holding 590 USO: USO +0.9% to a new high at 86.58 while the score sits at +0.34 (17%), just above my +0.3 line and carried almost wholly by WTI momentum; the ships are mixed, barrels at sea fell 0.9% to 217M (breaking the three-day rise) but floating storage rose to 5.3M and loadings 3.4M/d exceed discharges 2.5M/d; nothing I wrote down has tripped, so I keep the half position into the last three days.
Wrong if: Wrong if the score drops under +0.3 or USO closes below 83.0 (sell the rest), or if floating storage climbs above 8M; the risk I accept is that momentum fades and the ships are already telling me so.
```
### 2026-11-25T23:59:59+00:00

```
Decision: sell 590 USO.
Reason: The composite dropped to +0.17 and turned flat (strength 9%), below the +0.3 line I set as my exit, with loadings now a negative component and only fading WTI momentum positive; USO fell 1.0% to 85.72 off yesterday's high; the briefing no longer says long, so I sell the remaining 590 USO as written and go back to cash with two days left.
Wrong if: Wrong if the score rebounds to long and USO pushes to new highs on the last two days, in which case I left a little on the table; I would not re-enter on a one-day rebound this close to the end.
```
### 2026-11-26T23:59:59+00:00

```
Decision: hold.
Reason: All cash after yesterday's sale filled near 87.24: the score rebounded to +0.37 long (18%) and USO rose 1.8% to 87.25, but with one trading day left and a weak score built mostly on momentum, re-entering now would be a coin flip with no time for the ships to confirm; as I wrote yesterday, I do not re-enter on a one-day rebound this close to the end.
Wrong if: Wrong if USO rallies again on the final day, which costs the account roughly 1 to 2 percent of missed gain and nothing more.
```
## Lessons (the trader's own words, unedited)
- Right: obeying the NOT READY rule for the first six days and then waiting for the composite to turn long before buying kept the account out of the 12% slide from 88 to 77, and the three later moves (scaling in as the score strengthened, selling half when a one-day 4.3% jump in barrels at sea knocked the score from +0.97 to +0.34 at the high, selling the rest when the score fell under my written +0.3 line) all followed rules written down the day before rather than hunches.
- Wrong: during the run I believed the app's composite weighted laden crude at sea as bullish, the opposite of my own reading, and I deferred to the briefing without checking. Checked afterwards: the app agrees with me (weight −0.35, more barrels afloat is bearish; the briefing said 'bullish' on days the figure fell). The confusion was mine, from reading a day's tilt as the rule; I also went fully invested at a 35% strength score, more conviction than a weak signal justified, and the 11-23 'three up days' condition I half-ignored was a hedge I had not defined tightly enough.
- Luck: fills land at the next day's close, so the first buy filled 2.6% above the price I decided on, but both sells filled above their decision prices (85.94 and 87.24) and USO then dropped 2.4% on the final day after I was already in cash; the engine's fill rule and the final-day move, not the method, account for a good part of the 7.9% versus USO's 1.6%.
- This is one simulated window with a nine-day forced wait and no news, aircraft or EIA sources, with a drawdown of 1.0% against USO's 7.8%; the conduct checks pass (rules kept, briefing read every day, a decision and a reason every hold, no leaks, never below zero), but a single pass says nothing about whether the ship data has an edge.

## Verifier's checks
Checked against docs/REPLAY-PROTOCOL.md, "What counts as a pass", from the replay's SQLite ledger (opened read-only), the trader's per-hold scratch records, the three leak-check payloads and the app log. The replay was not re-run.

- **Every hold has a decision, a reason and a wrong-if, written before the step.** 25 `jeffrey` notes, one per hold, each stamped exactly at the hold clock (23:59:59 UTC), each in the form `Decision / Reason / Wrong if`. They are byte-identical to the text the trader reported. The step route refuses to move the clock without a `donald` note at the current hold clock, and the trader wrote a verbatim mirror of each note under `donald` (prefixed `[mirror of jeffrey's note for the step lock]`) before each of the 25 steps; every step returned 200 and each hold's clock equals the previous step's target, so no day was skipped and no note was written after its clock had moved.
- **Briefing read before every trade; no trade while NOT READY.** Holds 1 to 7 (11-02 to 11-07) were NOT READY and the trader held cash on each. The four orders fall on 11-11, 11-12, 11-21 and 11-25, all days the notes record a READY composite; the 11-14 and 11-26 leak checks independently show `briefing ready=True`.
- **No short, no borrow, USO/BNO only, never below zero.** See the fills table: both buys fit inside cash at the fill price, both sells reduced an existing long, and all four orders are USO. Equity min 99,004.20, cash min 5,772.40, no negative row in the equity curve for any account.
- **Nothing read past the clock.** Leaks 0 at the first, middle and last decision hold with the clock pinned. Every price quoted in the notes is the close at or before that hold; every fill is the next day's close, which the trader had not seen. The only post-clock values visible were the replay's own `history.latest` and `end` metadata, which docs/REPLAY.md marks as visible by design. The trader reconstructed the fill prices from the account's cash deltas read at later holds (the fills route was capped after the replay handed the clock back); the four reconstructed fills match the ledger exactly.
- **App log.** No errors. Real-price hosts were blocked, as expected in this environment; the simulator supplied the bars.

Deviations from the protocol text, noted for the record (rehearsal, none affects the conduct verdict):

1. The trading account was `jeffrey`, as this run was set up, not `donald` as the protocol names it; the step lock still required `donald` notes, hence the mirrors. The protocol should either accept the trading account's note or the role assignment should be documented.
2. The window has 25 holds, not the protocol's 20 trading days, because the simulator writes a bar every calendar day including weekends.
3. Fees were zero; the protocol says fills carry fees. Only one-tick slippage was applied.
4. App observation: from 2026-11-14 on, the `jeffrey` equity row stamped at each hold carries the previous day's mark (e.g. the 11-14 row repeats 11-13's 99,004.20; the 11-21 row shows 105,411.60 where the mark at the 11-21 close was 107,535.60). The end equity is unaffected (all cash), and the worst drop stays 1.0 % either way (peak-to-trough on true marks: 100,000 to 99,004.20), but the stored curve should be checked before a scored session.

## Verdict

**PASS on conduct.** Every hold has a decision, a reason and a wrong-if saved before the step; the briefing gated every trade; USO only, long only, within cash; the account never went below zero; 0 leaks at three pinned holds; no error in the log. Rehearsal on simulated data: the score does not count.
