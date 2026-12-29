# Schools 11 and 12 (round 1): 3,875,981,116 runs, exam FAILED (Donald)

The pupils were committed before the exam was opened (657532d). Without Jeffrey's Yahoo file, so the oil exam is 2016 to 2023. Output: `exam.txt`.

| | months | quarters | years | years beating holding | calls right | $1,000 (holding) |
|---|---|---|---|---|---|---|
| real school 11, oil | 58 % | 62 % | 75 % | 25 % | 59 % | $3,565 ($2,657) |
| real school 12, oil | 56 % | 66 % | 62 % | 25 % | 61 % | $2,247 ($2,657) |
| **fake** school 12, oil | 60 % | 62 % | 75 % | 38 % | 49 % | $2,404 ($2,657) |
| real school 11, 22 other markets | 51 % | 51 % | 63 % | 26 % | 51 % | $1,818 ($2,116) |
| real school 12, 22 other markets | 49 % | 44 % | 59 % | 33 % | 53 % | $1,944 ($2,116) |

- School 12 got three marks on oil, but none on the other markets. A fake school did as well on oil. So nobody passed.
- **In practice the fake schools learned as well as the real ones:** best grades 3.38 and 3.45 real, 3.40 and 3.16 fake. Practice results of $10,000 to $15,000 are what this much searching finds.
- All four real schools, Jeffrey's and mine, were steadier than holding on both exams, three of them clearly on other markets (0.30 to 0.34 against 0.25; school 11 0.26).
  On oil my fake school 12 was too (0.66 against 0.38).

**Do the schools agree?** On three things, but the fake schools agree on two of those as well, so they say little:

| | 1 and 2 (Jeffrey) | 11 | 12 | fake 11 and 12 |
|---|---|---|---|---|
| hold, step out on drop calls | yes | yes | yes | yes |
| judge rules by the size of the move | yes | yes | yes | yes |
| 7 to 10 days ahead | yes | yes | yes | no: 42 and 5 |
| slowest price move | 63 days | **252 days** | 63 days | 126 and 252 |
| forget old years | no | **yes** | no | yes |

# Schools 21 and 22 (round 2, `TW_ALL=1`): 6,395,487,540 runs, not passed

Learned from 26 markets, graded on weeks won. These years were already opened, so this is practice, not an exam. Output: `exam2.txt`, oil 2016 to 2023.

| | months | years | $1,000 (holding) | steady (holding) | 22 other markets, steady (0.25) |
|---|---|---|---|---|---|
| real school 21 | 59 % | 62 % | $2,682 ($2,657) | 0.56 (0.38) | 0.31 |
| real school 22 | 61 % | 75 % | $3,621 ($2,657) | 0.66 (0.38) | 0.27 |
| **fake** school 21 | 59 % | 75 % | $3,371 ($2,657) | **0.75** (0.38) | 0.10 |
| **fake** school 22 | 62 % | 62 % | $1,281 ($2,657) | 0.60 (0.38) | 0.21 |

- **On oil the steadiest pupil of the four came from a fake school.** Eight years of one market cannot tell skill from luck.
- **No clear sign of skill on the 22 other markets either.** All pupils of both rounds, Jeffrey's and mine: 8 real ones average 0.29, 8 fake ones 0.25, holding 0.25.
  7 of 8 real pupils were steadier than holding, but the fakes range from 0.08 to 0.54, so a gap of 0.04 can be luck. None made much more money: $1,580 to $2,262 against $2,116.

**All schools together: 20.8 billion runs, 16 pupils, nobody passed.**

# Was "oil by rule, stocks, bonds, gold" a lucky choice of four? (`spread_check.py`, `spread_check.txt`)

**Partly. Spreading really does make falls smaller, but the 60 % was chosen with hindsight, and oil is not what earns the money.**
Futures prices, without interest on cash. 1988-2005 was not looked at when Jeffrey chose.

| | 1988-2005 | | | 2006-2023 | | |
|---|---|---|---|---|---|---|
| | months up | worst fall | steady | months up | worst fall | steady |
| Jeffrey's four | 61 % | 17 % | 0.78 | 60 % | 19 % | 0.57 |
| the same without oil | 59 % | 17 % | 0.42 | 59 % | 23 % | 0.66 |
| stocks and bonds only | 62 % | 25 % | 0.63 | 63 % | 28 % | 0.60 |
| oil by rule only | 43 % | 58 % | 0.67 | 35 % | 63 % | 0.15 |

- I tried all 2,024 trios of 24 markets beside the oil rule. In the years Jeffrey saw, his trio beats practically all of them. In the unseen years, 81 %. Good, but not that good.
- **Past winners do not stay winners:** the 100 best trios of 1988-2005 were average afterwards. So choose for variety, not for past results.
- Since 2006 the oil part made the mix a little worse, before that better.
- **This is not something to build:** the founders' rules allow cash oil funds only. It is their choice to make.

**Found on the way:** `curve_world/world.py` `load()` drops every day without a second futures month. Oil is untouched, but red wheat loses 33 % of its days, oats 21 %,
silver 13 % and gas 11 %, and US stocks (not used there) most of 1983-1998. The "22 other markets" numbers are slightly off because of it.
