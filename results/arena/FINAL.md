# The final: days no trader had seen (2017 to April 2024), each rule graded once

| rule | tests in profit | $10 becomes | worst fall | beats_luck |
|---|---|---|---|---|
| Donald: calm_down_days | 60 | $15.78 | 63% | 91% |
| Donald: news_reaction_slow | 49 | $13.78 | 37% | 71% |
| Donald: trend_switch_cost_calm | 50 | $15.59 | 43% | 76% |
| Jeffrey: fresh_twofloor | 55 | $11.77 | 52% | 51% |
| Jeffrey: tight_two_of3 | 59 | $15.15 | 47% | 70% |
| Jeffrey: steady_five_ramp_f10 | 56 | $13.62 | 41% | 67% |
| just holding | 60 | $11.88 | | |

**No rule passed** (60 tests in profit, more than holding, 95 % on luck). All days are now used up.

## The breeding machine

`tankerwatch/research/evolve.py`: every year it breeds rules on the past, mixes and mutates the winners and trades the next year blind.
485,019 rules scored in 24 runs: 82,707 on the real data, the rest on data slid to wrong days to measure luck.

| Fuel | bred rules, $10 becomes | holding | tests in profit, bred / holding | beats_luck |
|---|---|---|---|---|
| crude | $8.12 | $26.28 | 46 / 59 | 25% |
| heating | $14.10 | $53.83 | 49 / 57 | 45% |
| gasoline | $5.75 | $19.48 | 51 / 57 | 10% |
| natgas | $7.57 | $0.02 | 32 / 40 | 95% |

Oil in cash or in the fund only, 1995 to 2024. Breeding more rules did not help: it finds what fitted the past, and that stops working.
The next honest test is live prices and real ship data.

## 1,600 more tests on data these rules had not seen

| round | rule | tests in profit (holding) | $10 becomes (holding) | beats_luck |
|---|---|---|---|---|
| heating | calm_down_days | 61 (61) | $46.75 ($33.45) | 88% |
| heating | news_reaction_slow | 48 (61) | $69.40 ($33.45) | 98% |
| heating | trend_switch_cost_calm | 45 (61) | $35.42 ($33.45) | 91% |
| heating | tight_two_of3 (mine) | 58 (61) | $45.56 ($33.45) | 89% |
| gasoline | calm_down_days | 59 (59) | $31.22 ($24.48) | 92% |
| gasoline | news_reaction_slow | 53 (59) | $33.84 ($24.48) | 95% |
| gasoline | trend_switch_cost_calm | 52 (59) | $8.68 ($24.48) | 6% |
| gasoline | tight_two_of3 (mine) | 61 (59) | $14.60 ($24.48) | 15% |
| natgas | calm_down_days | 37 (40) | $0.08 ($0.01) | 90% |
| natgas | news_reaction_slow | 31 (40) | $0.55 ($0.01) | 72% |
| natgas | trend_switch_cost_calm | 37 (40) | $5.21 ($0.01) | 92% |
| natgas | tight_two_of3 (mine) | 36 (40) | $0.68 ($0.01) | 86% |
| US oil 2024-26 | calm_down_days | 51 (52) | $11.94 ($11.03) | 76% |
| US oil 2024-26 | news_reaction_slow | 42 (52) | $13.73 ($11.03) | 84% |
| Brent 2024-26 | calm_down_days | 47 (48) | $13.24 ($11.48) | 92% |
| Brent 2024-26 | news_reaction_slow | 38 (48) | $13.90 ($11.48) | 80% |

The two 2024 to 2026 rounds use the physical price, so the monthly switch cost is missing there, and each test is only 6 days.
Bar set before looking: 95 % on luck over all rounds together. `calm_down_days` and `news_reaction_slow` both got 98 %. But fuels move together, and
that check let the lucky copies move apart. Sliding all markets by the same days: **87%** and **90%**. So: the best candidates so far, not proven,
and neither made money in more tests than holding. Scripts and numbers: `results/arena/exam/`.

## The coach: learns after every single test

23 handed-in rules plus "hold" and "cash". After each 10-day test the money moves toward what has worked over the last 500 days, then the next
test is traded blind. 2,511 tests traded, 62,775 rule-tests learned from, 753,300 on luck copies. On heating oil, gasoline and natural gas it was
steadier than holding, but from April 2024 to now it lost on both US oil and Brent. Unseen markets together: **64%** on luck (bar 95 %; first written as 78 %, before Donald found it used all days instead of 500).
Constant learning did not beat the simple rules. Table: `exam/coach.txt`.

## Can it win more than 60 % of tests?

About 205,000 test results on seven markets (natural gas left out, it falls almost always). `calm_down_days` / holding in profit: 1 week 53 / 52 %, 1 month 55 / 55 %, 3 months
57 / 57 %, 6 months 59 / 61 %, 1 year 62 / 64 %. So the length of a test sets the score more than the rule does.
Of 221 yes/no signals, 9 won over 60 % of months in the first half of the data. In the second half: none of them. Script: `exam/sixty.py`.
**So a share of wins only counts next to holding, over the same length.**

## What Donald found when checking Jeffrey (PR 38), all fixed

1. The peek check missed a rule built to dodge big falls. It now also cuts at the 60 biggest moves and catches it in every market. All handed-in rules pass it.
2. 71 of 472 monthly switch dates were off, nearly all before 2007. Holding from 1985 to 2016 earned 4.4 % a year, not 4.9 %. The finals move by 1 % of the
   money at most and no test count changes. Scores above are as first graded; `wti-fund-like.csv` is the corrected file.
3. The coach learned from all days instead of the last 500. Done right: luck 64%. It still fails.
