# Donald's part of round 5

## What can the live record prove, and when? (`verdict.py`, `verdict.txt`)

Asked and guessed on pull request 44 before the first run: "after 63 days the two groups can hardly be told apart, and even after a year a verdict is weak."

| Passes the verdict of the Race after | 63 days | 1 year | 2 years | 5 years |
|---|---|---|---|---|
| Week-ahead call (the app's best rule) | 5.0 % | 9.8 % | 16.9 % | 33.0 % |
| 100-day average | 0.5 % | 6.1 % | 13.7 % | 15.7 % |
| Worthless copy | 5.5 % | 5.8 % | 5.5 % | 5.1 % |
| Copy with a real gain of 10 % a year on top | 32.7 % | 36.0 % | 43.6 % | 58.5 % |

- **Day 63 cannot tell our best rule from a worthless one.** It passes as often as a lucky copy does.
- **A pass on day 63 is no reason for real money, and a fail is no reason to drop a rule.**
- In half of all 63-day stretches the week-ahead call is exactly the same as holding, because it never steps out.
- The bottom row is kind to the good rule: its gain comes evenly, a little every day. Real gains come in lumps.
- What 63 live days can show: that prices arrive, that wishes are written down in time, and that costs are what we assumed.
- Oil only, 1997-2023, overlapping stretches with the same few crashes in them, so the numbers are rougher than they look.

## With and without a crash, and how long it takes (`verdict_more.py`, `verdict_more.txt`)

Jeffrey asked for this before seeing the numbers.

| Ahead of holding after | 63 days | 1 year | 2 years | 3 years | 5 years | 7 years |
|---|---|---|---|---|---|---|
| Week-ahead call | 19 % | 37 % | 49 % | 56 % | 75 % | 84 % |
| Worthless copy | 21 % | 36 % | 38 % | 38 % | 38 % | 37 % |
| Call, a crash inside | 44 % | 64 % | 71 % | 77 % | 93 % | 99 % |
| Call, no crash inside | 13 % | 27 % | 35 % | 32 % | 32 % | 30 % |

- **It takes about 7 years until the call is ahead of holding in 80 % of stretches.** Up to one year it is not ahead more often than a worthless copy.
- **All of its worth sits in stretches with a crash.** Without one it is ahead of holding in only about 1 stretch in 3 at best, and passes the verdict in 2 % or less.
- So a quiet practice run cannot judge this rule. It is insurance: a year without a fire says nothing about the policy.
- The three crash periods were picked afterwards, by us, because they were crashes. The rule was also chosen on these years, so real life may be less kind.

## Do many markets give a verdict sooner? (`width.py`, `width.txt`, `width_risk.txt`)

Plan and guesses on pull request 44 before the first run. 20 markets outside oil as one basket, equal money (the verdict) and equal risk (shown beside it).

| Passes the money verdict after | 126 days | 1 year | 2 years | 5 years |
|---|---|---|---|---|
| One market, truly good (+5 % a year) | 15 % | 16 % | 19 % | 27 % |
| Basket, truly good (+5 % a year) | 27 % | 36 % | 48 % | 67 % |
| Same, equal risk | 30 % | 40 % | 51 % | 64 % |
| Basket, worthless | 5 % | 5 % | 5 % | 5 % |
| Basket, 100-day average | 3 % | 5 % | 9 % | 22 % |

- **For a small steady gain the basket knows after half a year what one market knows after five years.** I had guessed half the time; it is about a tenth.
- **A verdict on the worst fall comes later, not sooner.** I had guessed the opposite.
- **This does not help an insurance.** The gain here comes evenly, every day, in every market. A rule that pays only in crashes gains much less, because crashes come together.
- **The 100-day average is not real outside oil:** $1,350 against $1,804 for holding (equal risk: $1,524 against $2,145).
- `width.txt` was made before the equal-risk option was added; the equal-money sums are the same.

## Ranking 20 markets against each other (`ranking.py`, `ranking.txt`, `ranking_jeffrey_list.txt`)

Plan fixed on pull request 44 before the first run: own the best 5 of 20, chosen monthly by past-year strength, by the slope of the futures curve, or by both. A study, not a trade: the founders allow USO and BNO only.

**Not passed.** The best, *both*, made more than holding all 20 in both halves, but beat only 90 % of the copies in 2011-2023, and the mark is 95 %.

| *Both* | 1997-2010 | 2011-2023 |
|---|---|---|
| These 20 markets | $5,253 (all 20: $1,839), beats 97 % | $1,442 ($947), beats 90 % |
| Jeffrey's list, this script | $4,107 ($1,706), beats 96 % | $959 ($830), beats 70 % |
| Jeffrey's list and script | $3,991 ($1,686), beats 99 % | $744 ($830), beats 40 % |

- **Two markets of twenty decide how good it looks** (PALLAD and OJ here, OAT and COFFEE there). That is luck of the list, not a find.
- **The choice day matters as much:** moving it by nine weekdays takes *both* from $959 to $1,218 on Jeffrey's list. The gap between the two scripts comes from counting 252 weekdays or 252 trading days.
- **The first run of this script was wrong** ($4,968 and $1,204): filling the price table all at once lost two days of gains wherever only one market had a holiday. It now stops if a day goes missing. Found because Jeffrey's separate count disagreed.
- **`OAT` in the pysystemtrade files is the French government bond, not oats.** It is in the grains list of `curve_world/world.py` and in `bets_all.json`, so it is in older results too.

## Round 5 on oil: does it help to know who bets on it? (`round5_exam.txt`, `round5_luck.txt`, `silent.txt`)

**Not passed, on every mark.** 5,561,349,812 runs, 84,395 lessons, two real pupils and two on positions slid to other days. The marks stood in `exam.py` and in pull request 45 before the start.

| 2016-2026, $1,000 | Ends at | Steadiness |
|---|---|---|
| Holding oil | $2,657 | 0.38 |
| Both real pupils (they found the same rule) | $999 | 0.00 |
| The same rule without positions | $1,846 | 0.39 |
| Pupils on scrambled positions | $1,224 and $1,080 | 0.63 and 0.30 |

- **In practice the rule was superb:** $15,626 against $2,149, better than all 100 wrong-day copies. In the exam it beat 25 of 100. That is what learning by heart looks like.
- **Late weeks of the CFTC change nothing** (`round5_exam_late.txt`, `round5_luck_late.txt`): $999 again, 28 of 100.
- **Why they failed.** The positions only begin in 2006, and in the ten years after that oil crashed twice. So the pupils seem to have learned "there are position numbers, so oil falls". From 2016 on they said "out" on 21 to 46 % of the days and hardly ever "in", and sat in cash. The scrambled pupils did the same, so it is not about what the positions say.
- **This also explains round 4's lead:** it came nearly all from being out in 2020. We drop it.
- **For next time:** a fact that starts late must be judged against the average of its own days, not against zero. Not repeated here, because 2016-2026 is used up.

## Round 5 outside oil, second count: 19 markets without the French bond (`round5_elsewhere.txt`)

Jeffrey's test (`elsewhere.py`, marks unchanged) with four new schools. The bond was taken out before the start (`TW_WITHOUT=OAT`). **Not passed.** 9,611,873,729 runs, 36,149 lessons.

| 2016-2023, $1,000 | Ends at | Steadiness |
|---|---|---|
| Holding all 19 | $1,267 | 0.29 |
| The oil rule from round 4, moved over | $1,095, beats 77 of 100 wrong-day copies (mark: 95) | 0.18 |
| Both real schools (same rule) | $981 | -0.10 |
| Schools on scrambled positions | $988 and $978 | -0.06 and -0.27 |

Jeffrey's schools with the bond in ended at $965 against $1,222. Same answer, so the bond changed nothing.

**Round 5 in all: 18,954,918,881 runs on both sides (15,173,223,541 here), and nobody passed.** Practice picks what fitted the past; the years after decide. We stop training on prices until there are ships.
