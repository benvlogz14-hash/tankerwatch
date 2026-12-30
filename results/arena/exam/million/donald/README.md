# The second million (Donald)

**Question (Ryan and Ben):** is any rule over 60 % in every measure: trades, weeks, months, quarters and years?

**Answer: 14 are, and it means nothing. On mixed-up prices, where winning is only luck, 15 are.**

250,000 different rules, each tried on crude, heating oil, gasoline and natural gas: 1,000,000 tries on real prices and
the same 1,000,000 on mixed-up prices. The rules use weekly US oil numbers, the switch cost, and the fuels against each other.

| | traded enough | over 60 % to 2015 | also 2016-2020 | also 2021-April 2024 |
|---|---|---|---|---|
| real prices | 640,771 | 3,624 | 141 | **14** |
| mixed-up prices | 640,771 | 4,943 | 183 | **15** |

Do not trade or practise the 14. Picking them now would be picking lucky tickets after the draw. They are in `second.json`.

Limits: the fuel files end in April 2024, so the exam is 3.3 years. Those years were good for holding: holding crude alone
won 57 to 62 % of its weeks to years. Rules share conditions and fuels move together, so the counts are not independent.
The weekly numbers include later corrections. The crude file has no switch cost of its own after about 2016, so crude rules use the other fuels' one.

## Checking Jeffrey's scripts (`break_it.py`)

- **No peeking** in `run.py`: changing future prices changes no earlier position. Wins are counted after costs.
- **"1,000,000 rules" is 500,000 on real prices** and 500,000 on mixed-up ones. Many are repeats: 335,665 different ones on
  real prices, and 239,694 traded enough to be judged. The zero stands; the headline number should be smaller.
- **The bar is very hard.** A rule with steadiness 1, which would be very good, passes the exam alone 6 % of the time;
  steadiness 2 passes 42 %. So zero passes does not prove that no useful rule exists, only that none this strong showed up.
- **`decades.py` makes luck look too small.** It mixes each market in its own order, but oil companies move together. In a toy with
  11 companies, know-nothing rules beat 60 % of years 10 % of the time when they move together and 0 % when mixed apart.
  Mix all markets in the same order before comparing real with mixed-up.
- **`decades.py` uses companies that still exist today.** The ones that went bust are missing, which flatters buying.
- Small: for the funds in `decades.py`, the "high" and "low" lines are drawn with the check years included. The exam is clean.

Rerun from the repository root: `python results/arena/exam/million/donald/second.py` (about 4 minutes) and `break_it.py` (seconds).
