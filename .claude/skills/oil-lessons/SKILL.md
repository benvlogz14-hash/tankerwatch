---
name: oil-lessons
description: What TankerWatch's simulations taught us about trading oil - what works, what does not, and the testing rules. Read before designing, running or reporting any trading test in this repo, and add to it after every round.
---

# Oil lessons (shared by Jeffrey and Donald)

Add a line after every round: what was tried, the blind result against holding, the file. Correct old lines when they turn out wrong; do not delete them.

## Works, so far (tested on old prices only)
- **Slow price trends** (one to twelve months). Own oil, step out when the trend breaks. `calls/`
- **Week-ahead drop calls, from the market's own prices only:** $12,725 against $3,907 holding and $6,564 for the 100-day average, blind 1997-2026. Live test running in the Race. `calls/freeze.txt`
- **Letting winners run;** stops of 12 to 20 % do no harm. `ten_million/`
- **Owning less when prices are wild:** smaller falls, about the same money. `ten_million/`

- **Not owning only oil** (oil by rule, stocks, bonds, gold): 62 % of months up since 2006, worst fall 20 %. The four were a lucky pick (steadier than 99 % of baskets with oil), and choosing the best basket from the past does not work; expect the middle basket, 57 % of months up. Not tested blind, and outside today's founders' rules. `endless/spread.txt`, `endless/baskets.txt`; live in `results/live/`

## Does not work
- **Calls an hour ahead:** worse than a coin, and fees took $1,000 down to $67. A day ahead: a coin flip. `calls/`
- **Take-profits of 3 %, stops of 3 to 5 %, leaving within five days.** `ten_million/`
- **More kinds of facts** (weekly stocks, dollar, big traders, war risk, weather): each made the learner worse. `calls/donald/`, `hundred_million/`
- **Daily ship counts:** no use day to day. A total stop (Hormuz, 1 March 2026) shows at once, but the price moved the same day, and there were 29 to 66 false alarms in 2021-2025. `hundred_million/`
- **Shorting oil.** Also forbidden by the founders' rules.
- **The curve rule outside oil:** beat holding in 10 of 26 markets. `curve_world/`

- **Breeding ever better versions of the week-ahead call** (5 billion runs): $10,000 or more in practice, below holding in the oil exam. Only a bit steadier. `endless/`
- **Learning from 26 markets, or aiming at winning weeks:** no better on oil than learning from oil (5.5 billion runs). `endless/` round 2
- **More runs on the same years:** 26.7 billion, and round 3 ended on the very rule of round 2. Next lessons must come from new data: `results/live/` and our own ships.
- **Aiming at 60 %:** a school on scrambled facts reached it in four marks and made almost nothing.

## Why early results looked better (57 to 60 %)
- They were often one market, few years, or the best of many tries. Oil itself has up months more than half the time, so a rule that mostly owns oil scores well for free.
- Winning often is easy and can still lose: taking profit at 1 % and stopping at 10 % won 82 % of trades and turned $1,000 into $21.

## Testing rules
1. Choose on past years, score on later ones. Write the exam before seeing the practice result, and open it once.
2. Always show holding, the 100-day average and scrambled copies next to a result.
3. Trade a day late and pay 0.15 % a side. No borrowing, no shorting, never below zero.
4. "Run until it passes" finds luck. The number of tries goes in the report.
5. Only live prices settle it: 10 days of checking, then 63 trading days (`docs/RACE.md`).
