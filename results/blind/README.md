# Blind test on real old oil prices

50 back-to-back stretches of 194 trading days, 1988 to December 2026, $10 each. How it works: `tankerwatch/research/blind.py`.
Prices: US EIA daily WTI spot (public domain), via github.com/datasets/oil-prices. Price signal only; there is no ship history.

**No version of the bot beat simply holding oil.** Do not re-tune on these stretches and call the result a pass: they are used up.

What this test does not include: the live bot's safety stops. The real bot halts after a 10% fall from its best and after
losing 2% in a day; `research_backtest` has neither. The untrained settings, which are the bot's normal ones, fell more than
10% at some point in 32 of the 50 stretches (trained 45, memory 44), so the real bot would have stopped partway through
those. Its results would differ, and this test cannot say whether for better or worse. The deepest falls here (78% for
trained) are falls the real bot is built to stop well before.

Repeated independently on 2026-12-29: all 150 results came out the same.

```
50 stretches of 194 trading days, $10 each
from        to          trained  untrained   memory   just holding
1988-06-06 1989-03-07     10.01      8.49     10.01     10.47
1989-03-08 1989-12-05     13.22      8.18      9.34     10.87
1989-12-06 1990-09-07     10.58     14.68     10.58     14.68
1990-09-10 1991-06-12      9.37      6.59      6.86      6.50
1991-06-13 1992-03-13      8.75     10.16      9.07      9.71
1992-03-16 1992-12-15     10.50      9.94     10.72      9.88
1992-12-16 1993-09-24     10.72      7.84     12.58      9.01
1993-09-27 1994-07-01     10.83      9.35     10.83     11.12
1994-07-05 1995-04-10     10.56      9.37     10.56      9.98
1995-04-11 1996-01-17     10.90      8.37     10.90      9.35
1996-01-18 1996-10-22     12.05      8.26     14.52     13.47
1996-10-23 1997-07-30      8.03      8.42      8.03      8.23
1997-07-31 1998-05-08     10.13      8.75     10.13      7.52
1998-05-11 1999-02-17     11.45      8.16     10.08      7.52
1999-02-18 1999-11-22     10.90     13.14     13.13     23.38
1999-11-23 2000-09-01      9.88      9.42     10.70     12.40
2000-09-05 2001-06-12      7.32      8.60      9.39      8.58
2001-06-13 2002-03-22     13.70      9.15     13.14      8.86
2002-03-25 2002-12-31      8.47     10.62      9.81     12.13
2003-01-02 2003-10-08      7.14     11.00      8.55      9.24
2003-10-09 2004-07-22     10.22      9.28     11.26     13.38
2004-07-23 2005-05-02     10.23     11.03     11.86     12.16
2005-05-03 2006-02-08     10.18     10.62     11.89     12.58
2006-02-09 2006-11-15      8.43      9.65      8.58      9.37
2006-11-16 2007-08-27      9.51     10.43     11.27     12.78
2007-08-28 2008-06-04     12.81     10.84     11.48     17.01
2008-06-05 2009-03-12      2.65      6.11      8.31      3.67
2009-03-13 2009-12-16     13.16     12.19     10.95     15.69
2009-12-17 2010-09-24     10.23     10.78      9.19     10.27
2010-09-27 2011-07-01     14.40      9.35     12.49     12.37
2011-07-05 2012-04-10     10.44     10.36      8.11     10.42
2012-04-11 2013-01-15      8.01     10.36      8.01      9.07
2013-01-16 2013-10-22      9.72      9.82      9.42     10.34
2013-10-23 2014-07-31      8.96      9.08      9.91     10.12
2014-08-01 2015-05-08     11.71     11.61      6.92      6.06
2015-05-11 2016-02-16      6.50      6.36      7.77      4.90
2016-02-17 2016-11-18      9.45     13.27      9.45     14.87
2016-11-21 2017-08-30      8.14     10.09      8.74      9.67
2017-08-31 2018-06-08     11.41      9.90     11.41     13.89
2018-06-11 2019-03-21     10.74      9.93      9.16      9.06
2019-03-22 2019-12-30      9.09      9.41      8.62     10.46
2019-12-31 2020-10-06      7.29      8.86      7.99      6.62
2020-10-07 2021-07-16     11.30     11.75     15.62     17.99
2021-07-19 2022-04-25     13.13     11.71     13.13     14.97
2022-04-26 2023-02-01      6.67      7.90     10.84      7.43
2023-02-02 2023-11-09     10.32     12.08     10.32     10.05
2023-11-13 2024-08-21      9.37      9.65      9.37      9.21
2024-08-22 2025-06-04     10.35      7.63     10.33      8.61
2025-06-05 2026-03-17     12.81     11.97     11.77     14.96
2026-03-18 2026-12-22     11.38      8.15      8.66      9.00
trained  : profit in 30, beat holding in 19, middle result $10.23, average $10.06, best $14.40, worst $2.65, rolled over $3.31, holding: profit in 26, average $10.80, rolled $36.35
untrained: profit in 20, beat holding in 21, middle result $9.65, average $9.77, best $14.68, worst $6.11, rolled over $1.43, holding: profit in 26, average $10.80, rolled $36.35
memory   : profit in 27, beat holding in 20, middle result $10.11, average $10.24, best $15.62, worst $6.86, rolled over $14.47, holding: profit in 26, average $10.80, rolled $36.35
rule violations: 0 | average trades: 14.2
```

Every score, trade count and daily balance is in the JSON file. Run it again with
`python -m tankerwatch.research.blind results/blind/wti-daily.csv`.

## Bigger learner: 4,824 strategies and a next-day model, 100 blind runs on each price

`python -m tankerwatch.research.learner results/blind/wti-daily.csv results/blind/brent-daily.csv`; every result is in `learner.json`.

| $10 at the start | US oil, 1989-2026 | European oil, 1990-2026 |
|---|---|---|
| Just holding oil | $43.67 | $28.99 |
| Follow the best strategy so far | $20.84 | $10.76 |
| Average of the steadiest 5 % | $9.33 | $11.43 |
| Next-day model | $0.51 | $0.14 |

The next-day model was right 50.1 % and 50.5 % of the time; always saying "up" was right 51.8 % and 51.6 %.
**Past prices alone did not predict the next day.** More tuning on this data is not evidence. New information (ships) would be.

## Weekly US oil numbers: 300 blind runs, then the same on fund-like prices

Nine official EIA series (`eia-weekly.csv`: storage, imports, exports, production, refining, use). Code: `tankerwatch/research/stocks.py`; the
learners were committed before the data was opened, the wider list of series and the study were added after. "Better than wrong years" is the
share of 200 reruns on shifted years that the real data beat. $10 at the start, main learner ("crowd"):

| Group | physical oil price, 1993-2026 | better than wrong years | what a fund would earn, 1992-2024 | better than wrong years |
|---|---|---|---|---|
| storage | $74.53 | 100% | $10.82 | 36% |
| movement | $11.92 | 38% | $15.99 | 72% |
| everything | $42.22 | 97% | $13.35 | 44% |
| just holding | $43.17 | | $19.15 | |

**Storage helped predict the physical oil price, but the bot cannot buy physical oil.** The likely reason the gain vanishes: when tanks are full, later
delivery costs more than oil today, so a fund pays more at each monthly switch. `wti-fund-like.csv` is the second futures contract rolled at expiry
(EIA, ends April 2024, no fund fees). The weekly files contain later corrections by the EIA.
**Test every future idea on the fund-like prices, not the physical price.**

## Tanker traffic, and stocks as one simple rule

`tankerwatch/research/history.py`. Three guesses fixed before the first run: hold oil when supply looks low, cash otherwise.
Ship cargo is IMF PortWatch's estimate for 28 sea passages. First run on the physical price, to 30 September 2026. Then, after
the finding above, the same three guesses unchanged on the fund-like price (switch dates corrected 29 December), which ends in April 2024.
$10 at the start:

| Guess | physical price | just holding | luck | what a fund would earn | just holding | luck |
|---|---|---|---|---|---|---|
| Less tanker cargo than usual, all passages, from 2019 | $4.66 | $16.55 | 77 % | $7.73 | $11.14 | 49 % |
| Less tanker cargo than usual, Strait of Hormuz, from 2019 | $3.71 | $16.55 | 87 % | $8.81 | $11.14 | 39 % |
| US crude stocks falling more than usual, from 1987 | $4.29 | $49.41 | 78 % | $24.05 | $38.73 | 25 % |

"Luck" is how often the same trades on wrong dates did at least as well. Under 1.7 % would have been evidence. **None of the three helped.**

This is not a test of the app's own ship signal. It uses cargo through sea passages, known 10 days late; the app also looks at
loading, unloading and floating storage, and sees them the same day. The period is also short. So the ship idea is unproven, not
disproved, and only the practice run on real data can test it. Do not re-tune on these periods and call the result a pass.
