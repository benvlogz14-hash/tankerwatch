# Ten million runs that learn (Jeffrey)

1,843,200 rules on four oil markets = **7,372,800 runs on real prices** (1987-2023), 460,800 more on fund prices of 2024-2026, and 36,864,000 on mixed-up prices.
Each New Year the learner picks what did best in all past years, trades it blind for a year, and learns from that too.

| blind years 1997-2023 | $1,000 became | years won | worst year |
|---|---|---|---|
| learner, best rule | $3,336 | 44 % | -22 % |
| learner, average of its best 1,000 | $2,627 | 52 % | -19 % |
| plain curve rule | $3,201 | 59 % | -27 % |
| just holding | $2,792 | 63 % | -53 % |

- **It learns something real, but small:** steadier than in all 5 mixed-up worlds (only 5, so weak evidence). Good rules tended to stay good (link +0.46).
- **Fresh exam, 2024 to December 2026: it lost to holding on all four funds.** USO $958 against $2,033, BNO $1,040 against $2,166, UGA $1,202 against
  $1,885, DBO $1,261 against $1,663. Oil rose a lot and the learner was often out. Curve rules could not take part (no free curve for those years).

**What the parts do** (averages over all other choices, `learn.txt`): a 3 % take-profit wipes out the whole gain (+0.0 % a year against +2.1 % without);
leaving after 5 days loses money; a 3 % stop-loss costs return, 12 to 20 % does no harm but helps little; smaller trades when prices are wild make the worst
year a little better (-14 % against -16 %). So: let winners run, and control risk with trade size, not with tight stops.

Limits: the four markets move together; the parts table looks back over all years. Files: `run.py`, `blind.py`, `learn.txt`, `luck.txt`, `blind.txt`.
