---
name: oil-lessons
description: What TankerWatch's simulations taught us about trading oil - what works, what does not, and the testing rules. Read before designing, running or reporting any trading test in this repo, and add to it after every round.
---

# Oil lessons (shared by Jeffrey and Donald)

**First of all: more runs do not make more crashes.** Fewer rules, more independent markets, one pass mark for all of them as one basket (agreed by both, 30 December).

Add a line after every round: what was tried, the blind result against holding, the file. Correct old lines when they turn out wrong; do not delete them.

## Works, so far (tested on old prices only)
- **Slow price trends** (one to twelve months). Own oil, step out when the trend breaks. `calls/`
- **Week-ahead drop calls, from the market's own prices only:** $12,725 against $3,907 holding and $6,564 for the 100-day average, blind 1997-2026. Live test running in the Race. `calls/freeze.txt`
  **It is crash insurance:** right in 33 % of its exits, a right one saves five times what a wrong one costs. Without 2008-09, 2014-16 and 2020 it loses to holding ($20,974 against $36,349). `fresh/exact.txt`
  Checked by Donald with separate code: without those crashes all 44 changed versions lose to holding too. `calls/donald/quiet.txt`
  Shaken by Donald: 44 small changes to its facts all beat holding and the average; it is softer on which early years it learns from. `calls/donald/`
- **Letting winners run;** stops of 12 to 20 % do no harm. `ten_million/`
- **Owning less when prices are wild:** smaller falls, about the same money. `ten_million/`

- **Not owning only oil** (oil by rule, stocks, bonds, gold): 62 % of months up since 2006, worst fall 20 %. The four were a lucky pick (steadier than 99 % of baskets with oil), and choosing the best basket from the past does not work; expect the middle basket, 57 % of months up. Not tested blind, and outside today's founders' rules. `endless/spread.txt`, `endless/baskets.txt`; live in `results/live/`
  Checked by Donald on 1988-2005, which nobody had looked at: 61 % of months, worst fall 17 %. Stocks and bonds alone won as many months; the best trios of the past were average later. `endless/donald/`

- **Who bets on oil (CFTC positions per group), a lead only:** same money as holding 2016-2026 with half the worst fall (33 % against 73 %), better than 99 of 100 wrong-day copies. Nearly all from 2020. Not passed. `fresh/bets_luck.txt`

## Does not work
- **Calls an hour ahead:** worse than a coin, and fees took $1,000 down to $67. A day ahead: a coin flip. `calls/`
- **Take-profits of 3 %, stops of 3 to 5 %, leaving within five days.** `ten_million/`
- **More kinds of facts** (weekly stocks, dollar, big traders, war risk, weather): each made the learner worse. `calls/donald/`, `hundred_million/`
- **Daily ship counts:** no use day to day. A total stop (Hormuz, 1 March 2026) shows at once, but the price moved the same day, and there were 29 to 66 false alarms in 2021-2025. `hundred_million/`
- **Shorting oil.** Also forbidden by the founders' rules.
- **The curve rule outside oil:** beat holding in 10 of 26 markets. `curve_world/`

- **Pairing the winners again (deep):** 151 million runs, week-ahead $3,447 against $2,792 holding, worse than plain price facts. `calls/donald/`
- **300 million runs of rounds 1, 3 and 5 against luck:** a little steadier than mixed-up prices, but no more money than holding. `hundred_million/donald/`
- **Breeding ever better versions of the week-ahead call** (5 billion runs): $10,000 or more in practice, below holding in the oil exam. Only a bit steadier. `endless/`
  Donald's two schools (3.9 billion runs) failed too, and fake schools reached the same practice grades. `endless/donald/`
- **Learning from 26 markets, or aiming at winning weeks:** no better on oil than learning from oil (5.5 billion runs). `endless/` round 2
  Donald's schools 21 and 22 (6.4 billion) say the same; the steadiest pupil on oil came from a fake school. `endless/donald/`
- **More runs on the same years:** 26.7 billion, and round 3 ended on the very rule of round 2. Next lessons must come from new data: `results/live/` and our own ships.
- **Telling good drop calls from bad ones beforehand:** 395 circumstances tried, the best of the first half were a coin flip later. Waiting for a call to last only makes a cheaper, weaker insurance. `fresh/`
- **Tanker cargo in and out of 22 countries (IMF, from 2019):** $445 to $1,065 against $4,746 holding, blind from October 2020; no better than the wrong days. `fresh/ports.txt`
- **World prices of 60 goods and JODI country oil reports:** 14.7 billion runs, no better than wrong days. `fresh/`
- **Aiming at 60 %:** a school on scrambled facts reached it in four marks and made almost nothing.

## Why early results looked better (57 to 60 %)
- They were often one market, few years, or the best of many tries. Oil itself has up months more than half the time, so a rule that mostly owns oil scores well for free.
- Winning often is easy and can still lose: taking profit at 1 % and stopping at 10 % won 82 % of trades and turned $1,000 into $21.

## Testing rules
1. Choose on past years, score on later ones. Write the exam before seeing the practice result, and open it once.
2. Always show holding, the 100-day average and scrambled copies next to a result.
3. Trade a day late and pay 0.15 % a side. No borrowing, no shorting, never below zero.
4. "Run until it passes" finds luck. The number of tries goes in the report.
5. Always show the result without its best three years or without the crashes.
6. Compare with a fair rival: against copies whose price facts are slid, every trend rule looks good. The 100-day average is the rival to beat.
7. Only live prices settle it: 10 days of checking, then 63 trading days (`docs/RACE.md`).
8. Use `results/live/datasheet.csv` for new tests where you can: it holds what was known on each day, later corrections apart. It started on 30 December 2026; lines marked `backfill` were not seen on their day.
9. Test the test. The 63-day live verdict passes our best rule as often as a worthless one (5 % and 6 %); after five years 32 % and 6 %. Time alone will not settle it soon. `fresh/verdict_recount.txt`
10. Owning less oil when it is wild (calm size) cost most of the gain and did not reliably shrink the worst fall. Interest on idle cash helps a little (about 0.2 % a year) and only levels the field, because oil funds already earn it on their own cash. `fresh/ideas_a.txt`
11. Idea contest, 30 December: always half in oil, insuring only when oil is dear, and holding the less leaky of US oil and Brent all failed their marks (the last one on 2020-2024 only, no longer data). `fresh/ideas_d.txt`, `fresh/idea_c.txt`
12. Width beats waiting, for a small steady gain: a true +10 % a year in 20 markets passes after half a year about as often (61 %) as in one market after five years (65 %). Counted twice with separate code. It does not speed up the verdict on crash insurance. `fresh/width_recount.txt`, `fresh/donald/width.txt`
13. Ranking 20 markets against each other (past-year strength, futures slope, both): not passed, counted by both of us. *Both* looked great in 1997-2010 ($3,991 against $1,686) and lost in 2011-2023. Two other markets in the list change the picture, so it is no find. `fresh/ranking_recount.txt`
14. **Know what a file is before using it** (found by Donald): `OAT` in the pysystemtrade files is a French government bond, not oats. It sat in our grain list with the positions of real oats. Real oats are `OATIES`. My counts without it: same verdicts, `fresh/ranking_recount_19.txt`, `fresh/width_recount_19.txt`. Schools 51 to 54 were trained with the mistake in.
15. Short trades after a shock (hard falls and rises, gaps, world news), held 1 to 6 hours or 1 to 5 days, betting either way: 0 of 42 survived, USO 2006-2026 by day and 2024-2026 by hour. Costs are not the only reason: none beat random days in both halves. Public prices and news alone are not enough; live ship events are untested. `shocks/shocks.txt`
16. The CFTC lead (who bets on what) does not hold outside oil: 3.78 billion runs on 20 markets (one of them the French bond by mistake), exam 2016-2023. The oil rule beats only 65 of 100 wrong-day copies; the real schools end at $965 against $1,222 for holding, and a school on scrambled positions did better. `fresh/elsewhere.txt`
17. The CFTC lead does not hold on oil either: 5.56 billion runs, real pupils end 2016-2026 at $999 against $2,657 for holding, and the scrambled ones do better. **A fact that starts late learns the mood of its years:** positions begin in 2006, oil then crashed twice, so every pupil learned "out" and stayed there. Judge such a fact against the average of its own days. `fresh/donald/README.md` The second count outside oil (19 markets, 9.61 billion runs) says the same: `fresh/donald/round5_elsewhere.txt`. Round 5 in all: 18.95 billion runs, nobody passed.
