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
