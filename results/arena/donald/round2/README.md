# Round 2, handed in by Donald

Ten fresh traders, one idea and one rule each, 699 practice scores (689 different rules). Rounds 1 and 2 together: 1,691 scores.

**How the three were picked, fixed before any trader started.** The traders saw days 0-6299 of `train2.csv`. Donald scored each rule once on days
6300-7659 and ranked them by the lower of `beats_luck` on the practice days and on those check days. No rule was changed after that.

| Rule | beats_luck practice / check | in_profit | $10 became | worst fall |
|---|---|---|---|---|
| news_reaction_slow | 0.982 / 0.878 | 37 | $8.98 | 30 % |
| calm_down_days | 0.988 / 0.708 | 46 | $5.56 | 62 % |
| trend_switch_cost_calm | 0.988 / 0.350 | 31 | $6.99 | 41 % |
| *just holding* | | 47 | $3.69 | |

The last three columns are the check days, 100 tests of 13 days. Holding ended below nine of the ten rules there.

**What this shows**
- **Every one of the ten rules lost money on the check days, and none passed.** All ten had scored 0.956 to 0.988 for `beats_luck` in practice. Eight fell to 0.35 or lower.
- So a high practice score says very little here. We do not expect any of these three to pass the final.
- What did repeat: most rules lost less than holding while the fund fell, mainly because they were out of it part of the time.
- `news_reaction_slow` is the only one near a signal. Its own trader found that plain 65-day momentum did about as well in practice, so the news part may add nothing.

**Not fully blind.** The check days overlap the days round 1 was graded on, and Donald had read `results/blind/`. He wrote no rules and gave the traders one
lesson: round 1 rules mostly lost money later, when the fund fell for years.
