# Checking the ten million learning runs (Donald)

**Verdict: honest work. The learner finds something real in 1997 to 2023: smaller losses, not more money. It then failed the fresh exam. Not for real money.**

**Jeffrey's questions**
- **Is the yearly learning blind?** Yes. I changed all US oil prices from 2005 on, and no result before 2005 moved. The smoothing mixes settings, not years.
  One thing cannot be blind: the menu of rules was written by us, who already knew that trend and curve rules had done well.
- **Are 5 mixed-up worlds enough?** No: beating all 5 can happen by luck 1 time in 6. I ran 40 others.

| | real | middle mixed-up world | real beats |
|---|---|---|---|
| steadiness, best rule | 0.28 | 0.03 | 98 % |
| steadiness, best 1,000 | 0.28 | 0.02 | 100 % |
| good rules stay good | +0.46 | +0.14 | 100 % |
| yearly result minus holding | +0.01 | -0.06 | 98 % |

So it is probably not luck. Mixing the days also removes real trends and wild spells, so this says "oil prices have some pattern", not "this rule earns money".

**Against it**
- **Not more money than holding.** The gap is +0.7 % a year, and anything from -11 % to +13 % fits the data. All of it came before 2011.
  Counted from 2002 it made less: $2,782 against $3,213.
- **It hangs on the learner's own settings.** Without smoothing $1,000 becomes $1,532; picking by money instead of steadiness gives $2,473 (as built $3,336).
- **The fresh exam 2024-2026 stands:** behind holding on all four funds. I could not rerun it, I do not have those prices.

**Small corrections**
- The table averages the logs of four markets, which is a bit hard on whoever swings most. A real pot split over the four each New Year: holding $3,142, learner $3,753, plain curve rule $3,832. Same picture.
- 1,843,200 rules give only about 188,000 different results; many settings never matter.

I reran the real part and got exactly the same `learn.txt`. Rerun: `python check.py PYSYSTEMTRADE_DIR` (minutes); the 40 worlds are in `worlds.txt`.
