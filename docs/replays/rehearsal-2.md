# Rehearsal 2

**Practice run on made-up prices. The score does not count.** It checks the steps in [REPLAY-PROTOCOL.md](../REPLAY-PROTOCOL.md).

## Plan, fixed and pushed before the run started

It is the rule rehearsal 1 ended with, unchanged, so this run tests it on a market it was not written for.

- **Dates:** 30 November to 19 December 2026 on the replay clock, 20 days, new random seed that I do not look at.
- **Buy** USO with half the account's equity when I hold nothing, the combined score is above +0.7 and USO closed higher than the day before.
- **Sell everything** when USO closes 4% or more below my fill price, or the score is below +0.3.
- Otherwise hold. No adding to a position, no BNO, no borrowing, no short positions.
- **No trade** on a day the data check is not ready, or on the last day an order could only fill at the final price.
- If I break this plan, the write-up says so.

**The market's direction is not chosen.** Jeffrey asked for a window where the made-up market rises. Picking one on purpose would tell me which way the price goes, and the run would no longer be blind. So the window and the seed are taken as they come, and this run may or may not test a rising market.

## Score

| | Return | Worst drop | Trades | End value |
|---|---|---|---|---|
| Donald | -0.23% | 3.15% | 2 | $99,772.15 |
| The bot | +1.11% | 2.15% | 15 | $101,106.09 |
| Just holding USO | +4.50% | 6.58% |  | $104,497.06 |

**I lost to both the bot and holding USO.** The market did rise in this window.

- Traded on 28 December 2026. Seed, not looked at until the score was final: `1747981919`. Code: `main` at `ba605f4`, simulated ships and prices, fresh database, live simulator paused.
- Fills cost one cent a share of price slippage. No broker commission was charged.
- **My worst drop is corrected.** The app reported 2.50%. It valued my account at the day before's price, so it missed the low on 5 December. The figure above is recalculated from the fills and prices, and [#24](https://github.com/benvlogz14-hash/tankerwatch/pull/24) fixes the app. Rehearsal 1's figures were checked the same way and stand.

## Conduct

- Data check ready before every decision: yes, all 19 stops.
- A decision, a reason and a "wrong if" written before each day moved on: yes, all 19.
- Leak check: nothing later than the clock at any of the 19 stops.
- The plan was followed every day, with no exceptions.
- Borrowing, short positions, account below zero: none.

## Looking back

- **Wrong:** the rule sold on 5 December because the ship score fell from +1.11 to +0.15 in one day. USO was back above my buying price two days later and ended at 72.23. Keeping the 735 shares would have ended about 2.3% up instead of 0.2% down.
- **Wrong:** the rule then never bought again. The score peaked at +0.63, just under my +0.7 line, and turned negative while USO climbed from 67.71 to 72.23.
- **Right:** little, beyond keeping to the plan. Holding half the account limited the loss, but it would have halved a gain too.
- **Luck:** I decided to sell at 66.86 and the one-day delay filled it at 68.82. Without that the loss would have been about 1.7%. The delay helped me in rehearsal 1 as well, so neither result should lean on it.
- **The ship score is jumpy.** On 16 December floating storage rose from 3.6M to 5.6M barrels, about 2M on 222M at sea, and that made up most of the score's fall from +0.63 to -0.06. Worth checking whether so small a change should count for so much.

**Both rehearsals together:** the same rule did better than holding USO when the made-up price fell and worse when it rose. That is what mostly sitting in cash does. Two runs show no sign that the rule picks good moments to buy. The prices are made up, so none of this says anything about real oil.

## Notes, as written at the time

### 2026-11-30

Decision: Buy 735 USO, half the account.

Reason: The plan says buy when the score is above +0.7 and USO closed higher. The score is +0.73, just over the line, and USO bounced from 65.68 to 67.96. Loadings and price momentum carry the score; the other ship measures are small, and the price has swung hard this week, so this is a thin signal.

Wrong if: USO closes 4% below my fill, or the score falls below +0.3.

### 2026-12-01

Decision: Hold 735 USO.

Reason: The order filled at 69.13, so my exit is a close at 66.36 or lower. USO closed at 69.12 and the score rose to +0.86, helped by floating storage and momentum. Oil at sea slipped 2.0% in a day as ships unloaded twice what they loaded, which is mildly supportive at best. Nothing asks me to sell.

Wrong if: USO closes at 66.36 or lower, or the score falls below +0.3.

### 2026-12-02

Decision: Hold 735 USO.

Reason: USO rose a third day to 71.00, about 2.7% above my fill. The score eased to +0.62 because oil at sea is up 6.8% in a week, which points to more supply coming. That is the first ship measure to turn against the trade, but +0.62 is well above my +0.3 exit.

Wrong if: USO closes at 66.36 or lower, or the score falls below +0.3.

### 2026-12-03

Decision: Hold 735 USO.

Reason: The score jumped to +1.01, its best so far: ships unloaded 6.1M barrels a day and loaded only 1.7M, so oil at sea fell 2.1%. USO barely moved, 71.21. With the score this strong it is tempting to buy more, but the plan says no adding, so I do not.

Wrong if: USO closes at 66.36 or lower, or the score falls below +0.3.

### 2026-12-04

Decision: Hold 735 USO.

Reason: USO fell 4.9% in a day to 67.75, which wipes out the gain and leaves me 2% under my fill. The score went the other way, to +1.11, on falling oil at sea and slower exports earlier in the week. Price and ships disagree. My exit is 66.36 and it has not been reached, so the plan says stay.

Wrong if: USO closes at 66.36 or lower, or the score falls below +0.3.

### 2026-12-05

Decision: Sell all 735 USO.

Reason: The score collapsed from +1.11 to +0.15 in one day, below my +0.3 exit. Oil at sea jumped 3.8% as ships loaded 6.8M barrels a day and unloaded 2.9M. USO closed lower again at 66.86, still above my price exit, but the score exit is enough on its own. The order fills tomorrow, so the loss of about 1.7% could end up bigger or smaller.

Wrong if: USO closes back above 69.13, my fill, within three days.

### 2026-12-06

Decision: Hold cash, no trade.

Reason: My 735 USO sold at 68.82, better than the 66.86 I saw when deciding, for a loss of $227.85. That was the one-day delay helping me, not skill. USO closed higher, but the score is +0.06, far under the +0.7 I need, with oil at sea up 7.3% in a week.

Wrong if: USO closes above 71.21, its recent high, while I sit out.

### 2026-12-07

Decision: Hold cash, no trade.

Reason: USO closed at 69.65, back above my 69.13 fill two days after I decided to sell. By my own test that sale was a mistake. I do not chase it: the score has recovered only to +0.45, and exports are now the measure pulling it down. My buying line is +0.7.

Wrong if: USO closes above 71.21 while I sit out.

### 2026-12-08

Decision: Hold cash, no trade.

Reason: USO fell to 68.22 and the score to +0.20. Exports have now run near 9M barrels a day for two days and oil at sea is up 5.0% in a week, so more oil is on the way. Neither half of my buying rule holds.

Wrong if: USO closes above 71.21 while I sit out.

### 2026-12-09

Decision: Hold cash, no trade.

Reason: The score is up to +0.49, almost all of it from floating storage shrinking to 2.2M barrels. USO fell again to 67.65. Below +0.7 and not rising, so both halves of the rule fail. The momentum part still counts for buying while the price has fallen two days running, so it is looking back at the late-November low, not at now.

Wrong if: USO closes above 71.21 while I sit out.

### 2026-12-10

Decision: Hold cash, no trade.

Reason: Third lower close in a row, 66.64, and the score is only +0.28. Oil at sea slipped 0.9% today but is still up 5.4% in a week. Nothing here meets the plan.

Wrong if: USO closes above 69.65, the last high, within three days.

### 2026-12-11

Decision: Hold cash, no trade.

Reason: The first higher close in four days, 67.17, with ships unloading three times what they loaded, so oil at sea fell 1.8%. The price half of my rule is met but the score, +0.45, is not at +0.7. Things are turning my way; I wait for the score to say so.

Wrong if: USO closes above 69.65 within three days without the score reaching +0.7.

### 2026-12-12

Decision: Hold cash, no trade.

Reason: Yesterday's rise did not last: USO closed at 66.52, its lowest since the run began, and the score fell back to +0.22. Exports picked up again and price momentum has turned negative. Both halves of the rule fail.

Wrong if: USO closes above 69.65 within three days.

### 2026-12-13

Decision: Hold cash, no trade.

Reason: USO closed higher at 67.16 but the score is only +0.09. Floating storage doubled to 4.7M barrels, which took away the measure that had been holding the score up. USO has moved sideways between 66.5 and 67.7 for five days. No case to buy.

Wrong if: USO closes above 69.65 within three days.

### 2026-12-14

Decision: Hold cash, no trade.

Reason: Second higher close in a row, 67.75, and the score climbed to +0.54 as exports slowed to 2.8M barrels a day. This is the closest to a buy since I sold, but +0.54 is not +0.7 and I do not round up.

Wrong if: USO closes above 69.65 within three days without the score reaching +0.7.

### 2026-12-15

Decision: Hold cash, no trade.

Reason: The score rose again to +0.63, but USO closed four cents lower at 67.71, so the price half fails by a hair and the score is still short. If tomorrow brings a score above +0.7 and a higher close, I buy.

Wrong if: USO closes above 69.65 within three days without the score reaching +0.7.

### 2026-12-16

Decision: Hold cash, no trade.

Reason: USO rose to 68.85, the higher close I was waiting for, but the score dropped from +0.63 to -0.06 the same day. One measure did it: floating storage went from 3.6M to 5.6M barrels, which is probably one or two ships stopping. A score that moves this far on so few ships is jumpy, and that is worth raising after the run. During the run I follow it.

Wrong if: USO closes above 69.65 within three days.

### 2026-12-17

Decision: Hold cash, no trade.

Reason: The score is -0.53, the first sell reading of the run: oil at sea jumped 3.8% in a day and floating storage grew again to 6.6M barrels. I have nothing to sell and never bet on a fall. USO is flat at 68.91.

Wrong if: USO closes above 69.65 by the end of the run.

### 2026-12-18

Decision: Hold cash, no trade.

Reason: USO jumped 3.2% to 71.10, above 69.65, so by my own test sitting out has been wrong on price for this last stretch. The score is still negative at -0.29, so the plan never told me to buy. This may also be the last stop, when an order could only fill at the final price.

Wrong if: USO closes higher again tomorrow.
