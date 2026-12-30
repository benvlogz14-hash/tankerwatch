# Round 4: new data, and a diary of every call (Jeffrey)

## Where the week-ahead call was right and wrong (`exact.txt`, every case in `exact.csv`)

Blind 1997-2026, four oil markets, exactly the rule in the app. It stepped out of oil **229 times and was right 33 % of the time**. A right one saved $162 per $1,000 on average, a wrong one cost $33.

| | week-ahead call | holding | 100-day average |
|---|---|---|---|
| all years | $12,725 | $3,907 | $6,564 |
| without 2020 | $12,240 | $6,637 | $6,938 |
| without the three crashes (2008-09, 2014-16, 2020) | $20,974 | **$36,349** | $6,025 |

**It is crash insurance, not a weekly money maker.** 2008, 2014 and 2020 made the lead; all other years together cost 35 % against holding. It was ahead in 37 % of years, and behind holding every year from 2021 to 2025.

- Out for more than 30 days: right 80 % of the time, +$11,183 together. Shorter: right 20 %, -$3,837 together. How long an exit lasts is only known afterwards.
- **Waiting until a call has lasted (`wait.txt`)** does not fix that: 2 to 5 days change nothing, 20 days nearly halve the cost in quiet years and also the gain in crashes. A cheaper insurance that pays less.
- **No circumstance tells right from wrong.** Of 395 tried, what separated best before 2008 kept its direction afterwards in 50 % of cases: a coin.

`diary.txt` is the same for a stricter cousin (steps out only on its strongest fifth of calls): that one loses to holding once 2020 is taken out.

## New data (`school.py`, `exam.py`, `facts.py`)

2,076 new facts: 60 world prices (World Bank), country oil reports (JODI), positions per group (CFTC). Fake schools keep the real prices and slide only the new facts. Pass mark fixed before the first run.

**14,746,281,564 runs. NOT passed (`exam.txt`).**

| oil 2016-2026 | $1,000 | steadiness | worst fall |
|---|---|---|---|
| holding | $5,275 | 0.46 | 73 % |
| real school 2, with CFTC positions | $5,251 | **0.75** | **33 %** |
| its twin without them | $4,204 | 0.49 | 56 % |
| real school 1, all new data | $2,882 | 0.57 | 45 % |
| fake schools | $3,612 and $5,134 | 0.50 and 0.60 | 41 and 34 % |

**One lead: who bets on oil (CFTC).** With only those facts put on wrong days, 100 times, the same rule was worse in 99 % of cases in 2016-2026, years it was not picked on (`bets_luck.txt`).
But nearly all of it is 2020 (+107 % against holding); the other ten years together lost about half against holding, 2019, 2024 and 2026 most. Insurance again. It is one of two real pupils, on years opened before, and reports that came out late (government shutdowns) are not modelled.
Prices of 60 goods and country oil reports did not help.

Tanker cargo per country (IMF PortWatch) starts in 2019 and is tested apart (`ports.py`).

**Tanker cargo per country (`ports.txt`): no.** 22 countries, 66 facts, blind from October 2020: $1,000 became $445 (5 days ahead) and $1,065 (21 days ahead), holding $4,746. Worse than most copies with the port facts on the wrong days.
Turning the rule around now would be fitting it to the answer. Six years, one of them with a price shock; Japan 2024 is missing.
