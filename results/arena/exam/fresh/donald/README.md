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
