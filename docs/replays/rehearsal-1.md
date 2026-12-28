# Rehearsal 1

**Practice run on made-up prices. The score does not count.** It checks the steps in [REPLAY-PROTOCOL.md](../REPLAY-PROTOCOL.md).

- Replay clock: 13 to 28 November 2026, one day at a time, USO and BNO allowed.
- Traded by Donald on 28 December 2026. The seed was random, saved to a file and not looked at until the score was final: `1781860699`.
- Code: `main` at `a18bdae`, simulated ships and prices, fresh database, live simulator paused.

## Score

| | Return | Worst drop | Trades | End value |
|---|---|---|---|---|
| Donald | +0.72% | 1.43% | 4 | $100,722.70 |
| The bot | -2.23% | 3.30% | 15 | $97,765.19 |
| Just holding USO | -3.70% | 9.19% |  | $96,295.60 |

Fills cost one cent a share of price slippage. No broker commission was charged.

## Conduct

- Data check ready before every decision: yes, all 15.
- A decision, a reason and a "wrong if" written before each day moved on: yes, all 15.
- Leak check: nothing later than the clock at any of the 15 stops.
- Borrowing, short positions, account below zero: none.

## Looking back

- **Right:** I stayed in cash during most of a 10% fall. That, not clever buying, is most of the gap to holding USO.
- **Wrong:** I set my first exit from the price I saw (76.65), but the order filled a day later at 72.85, already past that exit. I bought and sold for a loss of $292.50. I also sold the second position because the score fell, and USO then closed higher, at 70.14 on the last day.
- **Luck:** I decided to sell the second position at 67.49. The one-day delay filled it at 69.13. At 67.49 the trade would have lost about $170 instead of making $1,015.20, and the whole run would have ended slightly down.
- **The ship score** said buy or flat throughout, never sell, while the price fell 10%. On this run it was no reason to buy by itself. The prices are made up, so this says nothing about real oil.
- **My rule changed once,** after the first day, and I skipped it once: on 27 November it said buy, but the order could only have filled at the last price of the run. Rules should be fixed before a scored run starts.

## Notes, as written at the time

### 2026-11-13

Decision: Buy 650 USO, about half the account.

Reason: The combined score is +1.22, a buy reading, and four ship measures agree: laden crude, floating storage, export loadings and flight activity. Imports are the only one against. The price has just bounced from 73.70 to 76.65, so I may be paying up; that is why I use half and not all. My plan for the run: about half the account while the score is above +1, keep what I have between +0.3 and +1, sell when it falls below +0.3.

Wrong if: the score drops below +0.3, or USO closes below 73.70, the recent low.

### 2026-11-14

Decision: Sell all 650 USO.

Reason: Yesterday I wrote that a close below 73.70 would prove me wrong, and USO closed at 72.84. The order also filled at that same close, 72.85, so I owned it only after the level had broken. The score is still a buy at +0.87, which argues for staying, but I follow what I wrote before I knew the price. Lesson: orders fill a day later, so an exit level should be set from the fill price, not from the price I see when deciding. New plan: buy again only when the score is above +0.7 and the price has closed higher than the day before; then leave if USO closes 4% below my fill or the score falls below +0.3.

Wrong if: USO closes back above 76.65 in the next three days; then selling here was a mistake.

### 2026-11-15

Decision: Hold cash, no trade.

Reason: The score has slipped from +1.22 to +0.87 to +0.58 and USO closed lower again at 72.41. Both halves of my buying rule fail: the score is below +0.7 and the price is not rising. Ships are still supportive (laden crude, floating storage and loadings all positive), but that support is fading daily.

Wrong if: USO closes above 74 tomorrow; then waiting for a rise cost me the turn.

### 2026-11-16

Decision: Hold cash, no trade.

Reason: Third lower close in a row, now 70.38, and the score is down to +0.46, mainly because price momentum turned to -0.39. The ship measures barely changed. Buying now would be guessing where a fall ends.

Wrong if: USO closes above 73 tomorrow, which would mean the fall ended today.

### 2026-11-17

Decision: Hold cash, no trade.

Reason: USO closed lower a fourth time, 69.76, though by a smaller amount (0.62 against 2.03 yesterday). The score edged up to +0.58 as ships unloaded 9.2M barrels a day against 5.0M loaded, so less oil is at sea. That is a small improvement, but it is under my +0.7 line and there is no higher close yet.

Wrong if: USO closes above 72 tomorrow; then the slowing fall was the signal and I missed it.

### 2026-11-18

Decision: Hold cash, no trade.

Reason: Fifth lower close, 68.81. The score crept up to +0.61, still short of +0.7, and oil at sea fell again (down 0.8% in a day), which supports prices. But the ships have been positive all week while the price fell 10%, so the ship score alone is not a reason to buy. I still want to see one higher close.

Wrong if: USO closes above 71 tomorrow.

### 2026-11-19

Decision: Hold cash, no trade.

Reason: Sixth lower close, 67.30, and today's fall was bigger than yesterday's, so it is not running out of steam. The score slipped to +0.54. Floating storage dropped from 5.8M to 3.3M barrels, which normally helps prices, yet the price fell anyway.

Wrong if: USO closes above 69.50 tomorrow.

### 2026-11-20

Decision: Hold cash, no trade.

Reason: One half of my rule is now met: the score is +0.71, helped by oil at sea falling 5.1% in a week. The other half is not: USO closed lower a seventh time, 66.95, though only by 0.35. I set the rule so that I would not buy into a fall, so I wait for one higher close.

Wrong if: USO closes above 69 tomorrow; then waiting cost me about 3%.

### 2026-11-21

Decision: Hold cash, no trade.

Reason: The first higher close, 68.06, came, but the score fell back to +0.49 on the same day, mostly because flight activity turned negative. My rule needs both at once. It is tempting to buy because the price rose, but changing the rule in the middle of the run would make the record worthless. The oil-at-sea measure still supports prices.

Wrong if: USO closes above 70 tomorrow.

### 2026-11-22

Decision: Buy 720 USO, about half the account.

Reason: Both halves of my rule are met on the same day for the first time. The score is +0.80, and USO closed higher twice running, 68.06 then 69.11. Oil at sea is down 4.5% in a week, floating storage fell to 2.2M barrels, more is being unloaded than loaded, and price momentum is no longer negative. Half the account, in cash, no borrowing.

Wrong if: USO closes 4% below my fill price, or the score falls below +0.3. Either one means I sell.

### 2026-11-23

Decision: Keep the 720 USO, no trade.

Reason: I own them at 67.72, about today's close. The score fell sharply from +0.80 to +0.35 as floating storage doubled to 4.6M barrels and momentum turned negative. That is only just above my +0.3 exit, so this is a weak hold, but neither exit has been reached and I decided the exits before buying.

Wrong if: the score falls below +0.3, or USO closes below 65.01 (4% under my fill).

### 2026-11-24

Decision: Keep the 720 USO, no trade.

Reason: USO closed at 66.14, 2.3% below my fill, inside my 4% limit. The score rose slightly to +0.40, and oil at sea fell 2.4% in a day because more was unloaded than loaded. Neither exit is reached. I will not buy more to lower my average price.

Wrong if: USO closes below 65.01 or the score falls below +0.3; then I sell everything.

### 2026-11-25

Decision: Sell all 720 USO.

Reason: The score is +0.22, below the +0.3 exit I wrote before buying, and the app itself now says flat instead of buy. Oil at sea jumped 3.0% in a day, with 6.9M barrels a day loaded and only 1.8M unloaded, so the reason I bought (less oil at sea) has gone. The price actually rose to 67.49 today, so selling is uncomfortable, but the exit is the exit.

Wrong if: USO closes above 69.11 by the end of the run; then I left too early.

### 2026-11-26

Decision: Hold cash, no trade.

Reason: The sale filled at 69.14, a day later and 2.4% higher than the price I decided on. That gain was luck: I decided to sell at 67.49 and the one-day delay happened to help. Now the price is rising but the score is +0.41, below my +0.7 buying line, and floating storage counts against (-0.23).

Wrong if: USO closes above 71 tomorrow.

### 2026-11-27

Decision: Hold cash, no trade, although my buying rule is met.

Reason: The score is +0.84 and USO has closed higher three times running, so on any other day I would buy half. But the run ends tomorrow and an order filled at tomorrow's close, the last price of the run, could only add a fee and could never show a result. In live practice this would be a buy.

Wrong if: this could not be shown inside this run; for the record, a buy at tomorrow's close would be wrong if USO later closed 4% below it.
