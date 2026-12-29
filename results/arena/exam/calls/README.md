# Calls an hour, a day and a week ahead (Jeffrey)

`calls.py`: rules are every pair of yes/no facts (own prices, curve, weekly oil numbers, outside markets, big traders, war risk, weather). The best 200 for up and for down vote on
the next stretch blind, then it is added to what they learn from. Round 2 (`*-deep`) pairs the winners again. Daily prices: blind 1997-2026, four markets. Hourly: blind from August 2025.

| ahead | drop calls right (any moment) | rise calls right (any moment) | $1,000 following the rise calls | holding |
|---|---|---|---|---|
| hour | 45.5 % (49.9 %) | 48.5 % (50.1 %) | $67 | $1,172 |
| day | 48.9 % (48.8 %) | 51.8 % (51.2 %) | $931 | $3,907 |
| week | 50.0 % (47.1 %) | 54.1 % (52.9 %) | $1,886 | $3,907 |

(The hour row covers 17 months of hourly prices, the others 30 years.) The hour is worse than a coin and fees eat everything.

**What works best: hold oil, step out for a week when a drop is called.** $7,134 against $3,907, worst fall 64 % against 91 %, better than 98 % of 40 lucky worlds, and better than holding
on each of the four markets alone. 27 of 28 changes to the settings, fees and delays still beat holding (`break_week.txt`).

**Do not oversell it**
- This way of using the calls was thought of after seeing the first result.
- "Step out under the 100-day average" makes $6,564: most of this is plain trend following. The learner adds little.
- It lost to holding in 1997-2003 and only matched it in 2024-2026. A worst fall of 64 % is still brutal.
- The clock on real prices has not started. Rounds 6 and 7 with the new web data alone made the learner worse.
