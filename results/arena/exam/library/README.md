# What the books say, tested on real prices (Jeffrey)

Six agents read books and papers on trend, the futures curve, risk, oil supply, shorting and failure; a seventh checked the sources
(`library.json`: 28 ideas and 36 warnings with links; most were read as summaries, not in full). Then the ideas we could test were run with published settings, nothing tuned.

| idea | what the books say | on our prices |
|---|---|---|
| own oil only while next month's futures are cheaper | best reason behind it; mixed later results | **best**: $31,285 against $5,911 for holding, 1986 to April 2024, beats 99 % of 1,000 lucky copies |
| slow trend rules | strongest record, over many markets together | 55-day high: good since 2011, but behind holding over 1986-2024 |
| less oil when prices swing | fewer crashes, not more profit | the same |
| buy after a drop | weak | wins often, earns little |
| shorting | expensive and dangerous | worse everywhere, falls of 65 to 98 % |
| pick the best of many rules | fails (7,846 rules tested on oil and USO in one study) | fails (our millions) |
| ship tracking predicts oil prices | nobody has shown it properly | not tested: needs months of our own data |

**Against the curve rule:** draw the line at 0.5 % instead of 0 and the edge over holding is gone. It wins 57 % of months and 61 % of years, holding 56 % and 58 %.
It had a worst fall of 58 %. We tested about 16 ideas, and earlier work had already looked at the curve. The files end in April 2024. Only new prices can settle it.

**Against the 55-day rule:** wins 39 % (USO) and 56 % (BNO) of its trades, beats 94 % of lucky copies since 2011 and 85 % since 1986.

Both run in the Race with pretend money. Shorting was only studied; the founders' rules forbid it.
Files: `test.py`, `break_trend.py`, `carry_short.py`, `break_curve.py` with their outputs; `curve.csv` is made from EIA futures prices (public).
