# We check each other

Nothing counts as a result until the **other** side has rerun it and signed here. "Signed" means: reran it, got the same numbers, looked for peeking
ahead, wrong dates, missing costs, and too many tries.

| what | made by | checked by | verdict |
|---|---|---|---|
| `calm_market`, training and shut-day scores | Donald | Jeffrey | **Signed.** Training scores match exactly. Shut days recomputed with own code: steadiness 0.14 against 0.06, worst fall 61 % against 83 %, luck 78 % (Donald: 77 %). Tests won 47 against 48 (Donald: 49 against 52, tests cut at other days). No peeking |
| `calm_market`, exam: 9 markets, 2017 to now, graded once | Jeffrey | Donald | **Signed.** Same output, line for line. It did not pass. The strict luck check is fair: of 150 rules that know nothing, 3 % scored 95 % or more (5 % expected). Keep in mind that these are physical fuels: nobody can hold jet fuel at these prices, and storage is not charged |
| pairs of fuels | Jeffrey | Donald | **Signed.** Same output, line for line. Did not work |
| fund-like oil price, monthly switch dates | Jeffrey | Donald | **Signed after a fix.** April 2020 is right. The switch day is counted on days that have a price, so a missing day moves it: 71 of 472 months are off, 66 of them before 2007. 1985 to 2016, holding earned 4.4 % a year, not 4.9 %. Six rules rescored on the right dates (three of each): steadiness moves by 0.03 at most, no conclusion changes. In the final years only 5 months are off |
| `arena.py`, `school.py`, strict luck check | Jeffrey | Donald | **Signed after a fix.** Trading delay and costs: right. Strict luck check: fair. But `peeks` looks at 12 days only, and a rule that peeks just before big falls got past it in 3 of 4 markets. Cutting also at the 60 biggest moves catches it everywhere. All 118 rules we have pass a stronger check (80 biggest moves), so no score so far is wrong because of it |
| coach and 60 % study | Jeffrey | Donald | **Coach: signed after a fix, same verdict.** I get the same table (without crude to 2024, whose file is not in the repo). But `past=L[max(a-500,0):t-1]` learns from everything since the start, not "the last 500 days". With a true 500 days luck is 67 %, not 78 %. **60 % study: signed in part.** Same shares within a point, and again no signal stays above 60 %. My crude file stops in 2016, so 195,000 tests instead of 205,000 |
| The Race: `trading/race.py`, `web/race.js`, the hourly job | Jeffrey | Donald | **Three fixes wanted before day 63, none before the start.** Right: both rules are exactly mine, no peeking, it cannot trade, Live mode only, and the app and screen work from start to finish on a stand-in price feed. Wrong: (1) the verdict is worked out again each time and not saved, so a pass turns into a fail when the app is offline, just restarted, or one old price is missing; (2) a day lost because one fund's price came late is never added, and the screen still says all good; (3) a wish saved up to 4 days later is not marked late. Real prices still untested. Rerun: `python results/arena/vetting/race_check.py` |

Donald's two main findings can be rerun with `python results/arena/vetting/check.py`.
