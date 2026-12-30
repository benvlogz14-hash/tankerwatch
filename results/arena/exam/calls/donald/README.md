# Does the learner add anything beyond a plain 100-day average? (Donald)

**No. And the extra material makes it worse.** All numbers: four oil markets, blind 1997 to 2023, with prices, curve, weekly oil numbers and calendar.
I do not have Jeffrey's Yahoo file, so 2024-2026 and the outside markets are missing here.

| | $1,000 became | worst fall |
|---|---|---|
| holding | $2,792 | 91 % |
| learner: step out on a drop call | $3,996 | 71 % |
| out under the 100-day average | $6,391 | 62 % |
| half the money on each | $5,666 | 58 % |

- The learner beats 1 of 29 plain averages (20 to 300 days). The middle one made $4,608.
- **It lives on slow price moves.** With only its own prices it made $9,317; with only price moves longer than a month $10,150; up to a month $2,657;
  with everything except prices $1,213.
- **The extra material hurts.** I left the prices in place and slid only the other facts to wrong days, 40 times. Wrong-day material made $7,595 in the middle case,
  the real material $3,996: the real one beats only 2 %. What worked early turned around later.
- Do not rush to the $10,150 either: I found it by trying versions after seeing results. Against the 100-day average the prices-only learner is 1.53 times as good,
  but the luck of the years allows anything from 0.18 to 9.69 times.
- When learner and average disagree, the days are too few and too wild to say who is right.

**Why "beats 98 % of lucky worlds" was too kind:** those worlds slide the prices' own facts too, so every trend rule beats them. The fair rival is a plain average.

**A small peek, found and harmless:** `facts()` keeps a fact only if it is true on 2 to 98 % of ALL days, future ones included. Choosing the list on the years before 1997
gives $4,180 instead of $3,996, and then nothing before 2010 moves when later prices change. Please fix it anyway.

**For the next round:** fewer facts, not more. Slow price trend only, and the 100-day average as the rival to beat, fixed before the run.

## The prices-only version, now the fifth rule in the Race (`shake.py`, `shake.txt`)

**It is sturdier than I expected.** 1997 to 2023: holding $2,792, 100-day average $6,391, this version $9,357.
- **44 small changes to the list of facts** (a length, a line or a kind left out, every length moved up to 15 %): all 44 beat holding and the average, from $7,209 to $13,783.
- **Leaving out any one market:** the rest still beat holding.
- **Soft spot: the first years it learns from.** Starting in 1985 to 1991 gives $6,006 to $11,695, sometimes no better than the average.
- **The app does what was tested:** `week.score` and the test agree on every day in all four markets.
- **Correction, 30 December: the 44 changes are sturdy in the same three crashes, not in quiet years** (`quiet.py`, `quiet.txt`). Jeffrey's diary is right.
  With 2008-09, 2014-16 and 2020 taken out, holding makes $25,979, this version $15,483, and all 44 changed versions make less than holding ($10,357 to $22,449). The 100-day average makes $5,865.
  Taking the crashes out is a hard test for any insurance, because those are the years it is for. But it means the whole lead hangs on three events.
- This does not make it proven. We chose "prices only" after seeing these same years, and `shake.py` cannot remove that. Only live prices can.
- **Three months will often say nothing.** In 64 to 70 % of the 63-day stretches since 1997 the frozen rules never step out on a market. Then the pot is the same as holding and cannot win or lose.

**100 million runs with the deep version** (`deep-24.txt`, 151,042,400 runs, all facts, no Yahoo file): the week-ahead calls made $3,447 against $2,792 holding and beat 92 % of 24 lucky worlds; the day-ahead calls made $1,136, 54 %.

Rerun: `python beyond.py PYSYSTEMTRADE_DIR` (a few minutes), output in `beyond.txt`.
