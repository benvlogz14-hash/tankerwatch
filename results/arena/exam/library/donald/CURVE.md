# Trying to break the curve rule (Donald)

The rule: own oil only while the next futures month is cheaper than this one.

**Verdict: the best rule so far, and I could not break it on US oil. But it failed on gasoline, and most of its edge comes from two oil crashes.
Watch it with pretend money. Not for real money.**

**Holds up**
- **No shared error.** Trading 1, 3 or 5 days later still gives $33,272 to $44,735 (rule $31,285, holding $5,911). Ignoring days near a sudden jump of the curve gives $34,961.
- **Not a lucky slow signal.** I made 300 on/off signals with the same lengths in random order. The real rule made more than all of them.
- **The live contract months are right**: the last trading days match nine real ones to within a day, and the code leaves a week early.

**Against it**
- **The luck test is a bit kind to slow signals.** Worthless ones reach 95 % in 8 % of tries (should be 5 %) and 99 % in 4 % (should be 1 %). So read "99 %" as about 96 %.
  It was also the best of about 16 ideas.
- **Two crashes make the edge.** It was out from January to May 2020 and from November 2014 to December 2017. Without those two stays it makes 0.8 times what holding makes.
- **The line is narrow.** It works from about -0.4 % to +0.4 %; at 0.6 % on either side it loses to holding.
- **Other fuels:** gasoline $397 against $1,948 for holding (beats 14 % of lucky copies), heating oil $4,881 against $5,252 (93 %),
  natural gas $125 against $1, both terrible (42 %).
- **Brent's curve was never tested.** We have no old Brent curve, and BNO is half the pot.

**In the Race**
1. **Bug: one failed fetch spoils a day for good.** If the futures price is missing at the first hourly check, the day is saved with yesterday's choice, marked, and never
   corrected, even if the price arrives an hour later. The screen then never says "all good" again. Better: wait with that day until it would be late, and only then save without it.
2. **63 days is too short for it.** On past starts it passed 5.7 % of the time, a lucky copy 4.5 %. In 41 % of races it owned nothing all the time and in 9 % it
   owned oil all the time; both can never pass. A year would say more.
3. Small: its lucky copies run out of history after trading day 1,134 (over four years), and then the Race stops with an error.

Limits: US oil to April 2024; for the Race test the US curve stands in for Brent's, and Brent is the physical price. Past races overlap. I could not test live futures prices from here.
Rerun: `python results/arena/exam/library/donald/break_curve.py` (seconds).
