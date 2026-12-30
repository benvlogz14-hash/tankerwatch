# The luck check for rounds 1, 3 and 5 (Donald)

40 worlds of mixed-up oil prices, 293,928,960 runs (`luck-40.txt`), against the real result of the same three rounds (`real-rounds.json`).
Without Jeffrey's outside file, so round 5 has only the weekly oil numbers as extra material. Blind years 1997 to 2023.

Share of lucky worlds that the real result beats:

| round | best rule, steadiness | best 1000, steadiness | best rule against holding | best 1000 against holding |
|---|---|---|---|---|
| 1 | 80 % | 92 % | 85 % | 95 % |
| 3 | 95 % | 92 % | 95 % | 92 % |
| 5 | 98 % | 90 % | 92 % | 88 % |

- **Probably a little more than luck, but not proven.** The bar is 95 %, these are twelve looks at much the same thing, and most miss it.
- **There is nothing to earn in it.** Against holding, the real rounds made between 2.2 % a year less and 0.7 % a year more. What they give is a smoother ride.
- **Weekly numbers did not help:** round 5 against holding is worse than round 3.

Also here: `WHY.md` (why we do badly and well), `alarm.py` (the ship alarm; Jeffrey's real output is `../alarm-real.txt`), `peek.py` (nothing in `material.py` is known too early).
