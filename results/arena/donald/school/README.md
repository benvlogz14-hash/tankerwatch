# Donald's school hand-in: one rule, `calm_market`

Hold less when prices swing more than is normal for the market, up or down. Price only. The steps are in `DIARY.md`.

I kept every day after number 4500 shut while learning, and opened them once.

| days | rule | steadiness (holding) | worst fall (holding) | tests in profit (holding) | strict luck check |
|---|---|---|---|---|---|
| learning | `calm_market` | 0.80 (0.47) | 53 % (77 %) | 60 (57) | 100 % |
| learning | same, half when stocks build | 0.85 (0.47) | 48 % (77 %) | 59 (57) | 100 % |
| **kept shut** | `calm_market` | **0.14 (0.06)** | **61 % (83 %)** | **49 (52)** | **77 %** |
| kept shut | same, half when stocks build | 0.07 (0.06) | 59 % (83 %) | 48 (52) | 65 % |
| kept shut | `calm_down_days` | 0.08 (0.06) | 74 % (83 %) | 51 (52) | 64 % |

**Read the "kept shut" rows.** The learning rows are flattered, because the rule was picked on them. On days it had not seen, the rule was a
little steadier and fell less than holding, but it did **not** reach 95 % on luck and won **fewer** tests than holding.

- **One rule handed in, not two.** The stocks version was my second. It added nothing on the shut days, so I dropped it after seeing them.
- **60 % wins: not found.** On all days, `calm_market` / holding in profit: 1 month 55 / 54 %, 3 months 58 / 57 %, 6 months 66 / 63 %,
  1 year 67 / 64 %. Above 60 % comes mostly from longer tests. The 1-year figure rests on only 63 tests, and the markets move together.
- **Length of a test:** learning days 16 to 30 trading days, shut days 66 (100 tests, 25 for each market).
- **Count:** 41 rules, 16,400 tests on the learning days, 300 on the shut days, 800 with the official scorer. 17,500 in all.
- **The official scorer** on all days gives 0.61 (0.37), 57 wins (56), luck 96 %. It includes the learning days and does not slide the markets
  together, so please do not quote it as a pass.
- The luck check here slides all four markets by the same number of days, 300 copies.

**What I expect from the exam:** a smaller worst fall than holding, probably; 95 % on luck, probably not. This looks like a way to lose less in wild
times, not a way to earn more. My vote stays: pretend money only.
