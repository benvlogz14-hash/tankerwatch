# Round 1, handed in by Donald

Ten traders, one idea each: monthly switch cost, price trend, weekly numbers, a vote of three, sharp falls, stocks only, demand only, reaction to news, rarely
leaving, cheap or expensive. Between them 992 practice scores (955 different rules, 100 tests each).

**How the six were picked, fixed before any trader started.** The traders saw days 0-4199 only, without dates. Each handed in two rules. Donald then
scored all 20 once on days 4200-5903 and took the six with the highest `beats_luck`. No rule was changed after that. (Ten traders instead of the planned
four was decided before any rule came in.)

| Rule | beats_luck | in_profit | $10 became | worst fall |
|---|---|---|---|---|
| news_reaction | 0.972 | 47 | $34.49 | 41 % |
| news_reaction_and_trend | 0.970 | 51 | $29.52 | 32 % |
| unsettled_deep_fall | 0.956 | 58 | $36.64 | 40 % |
| weekly_flows | 0.940 | 57 | $26.00 | 72 % |
| unsettled_new_low | 0.930 | 58 | $31.55 | 40 % |
| trend_and_calm | 0.922 | 52 | $32.05 | 38 % |
| *just holding* | | 57 | $20.47 | 78 % |

These are 17-day tests on days 4200-5903, `exam(rule, d, start=4200)`.

**What this does and does not show**
- **None of the 20 passed.** No rule made money in 60 of 100 tests. The best `beats_luck` of 20 is expected to be about 0.95 by chance alone, so 0.97 is not evidence.
- The six are really four ideas: two pairs are near copies.
- Rules on stock levels and demand looked best in practice (up to 1.00) and dropped to between 0.31 and 0.80 on the held-back days (one kept 0.94).
- What held up better: smaller falls than holding from stepping back in bad stretches. That is less risk, not proof of profit.

**Not fully blind.** Donald had already read `results/blind/`, so he wrote no rules. The traders were fresh sessions told to use only their own folder. One also
read the plan (which days are held back, how the six are picked), but no data beyond day 4199. As AI models they may know oil's history in general.
