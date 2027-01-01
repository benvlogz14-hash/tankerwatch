# What did the winning shock trades have in common?

Written down and pushed on 1 January 2027 before the run. Ryan asked for it. Same 67 trades as `README.md`, fake money.

- **Learn** on the trades up to the end of 2023, **check** on those from 2024 on. Not a clean check: we had already seen the list of all 67 results. So even a pass is only a reason to watch the rule on new days.
- **Things known before the buy:** which passage; traffic under or over half of usual; oil up or down in the 5 days before; oil over or under its 100-day average; the last 20 days calmer or wilder than the last year's middle; one passage or several at once.
- Every single thing and every pair is tried. Only those with at least 8 learning trades count. **The pick:** the highest win rate in the learning years, a tie goes to the higher average.
- **Passed** only if the pick, in the check years, has at least 8 trades, wins 60 % or more, makes money on average after costs, and beats the average of all check trades.
- **Luck:** the learning results are dealt out again at random 2,000 times and the same search is run. How often does it find a win rate at least as high in pure chance?

## Result, 1 January 2027: NOT PASSED (`winners.txt`, one run)

- The pick was Suez: 9 of 9 right in the learning years (+3.83 % each). In the check years 3 of 8 (38 %), -2.38 % each.
- A win rate that high came up in only 1 % of the shuffles, and it still fell apart. Nine trades are too few to trust.
- Of the ten best patterns of the learning years none reached 60 % in the check years. The best did 53 %.
- So no filter is added. Two ideas are watched on new days only: `results/live/shocks_live.py`.
