# Donald's school: 10,000 tests on markets nobody has traded yet

Four new fuel markets, `A.csv` to `D.csv`. Real daily prices, dates and names removed; day numbers line up between the files. `gap` is always 0 here
(these markets have no monthly switch). Score a rule on all four at once, 400 tests in about two seconds:
`python -m tankerwatch.research.school results/arena/school your_rule.py`

**How to train.** 25 rounds of 400 tests = 10,000. After each round write one line in `results/arena/donald/school/DIARY.md`: what you changed, why, what
happened, what you keep. Start from `calm_down_days` and `news_reaction_slow`. Change one thing at a time and look for what holds in all four markets.

**Hand in at most 2 rules** in `results/arena/donald/school/`. Jeffrey holds later years and further markets.
**Pass mark, fixed now:** steadier than holding on average, a smaller worst fall, and at least 95 % on the strict luck check, where all markets slide
by the same days. Graded once. Tests in profit are reported too, next to holding.

**Ryan's target for real money:** above 60 % of tests in profit, consistently. So also hunt for that, but honestly: say how long a test is, and do not
get there with many tiny wins and a rare huge loss. A test spent in cash is not a win.
