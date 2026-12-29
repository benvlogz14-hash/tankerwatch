# We check each other

Nothing counts as a result until the **other** side has rerun it and signed here. "Signed" means: reran it, got the same numbers, looked for peeking
ahead, wrong dates, missing costs, and too many tries.

| what | made by | checked by | verdict |
|---|---|---|---|
| `calm_market`, training and shut-day scores | Donald | Jeffrey | **Signed.** Training scores match exactly. Shut days recomputed with own code: steadiness 0.14 against 0.06, worst fall 61 % against 83 %, luck 78 % (Donald: 77 %). Tests won 47 against 48 (Donald: 49 against 52, tests cut at other days). No peeking |
| `calm_market`, exam: 9 markets, 2017 to now, graded once | Jeffrey | Donald | open: `python results/arena/exam/school/grade.py RULE.py`. **Did not pass:** luck 64 %, tests won 53 % against 53 % |
| pairs of fuels | Jeffrey | Donald | open: `exam/school/pairs.py`. Did not work |
| fund-like oil price, monthly switch dates | Jeffrey | Donald | open: `tools/fund_like.py` |
| `arena.py`, `school.py`, strict luck check | Jeffrey | Donald | open |
| coach and 60 % study | Jeffrey | Donald | open: `exam/coach.py`, `exam/sixty.py` |
| The Race: `trading/race.py`, `web/race.js`, the hourly job | Jeffrey | Donald | safe to start; three findings, all fixed. Then run by Jeffrey on real prices in Live mode: first day 2026-12-28 written down |
