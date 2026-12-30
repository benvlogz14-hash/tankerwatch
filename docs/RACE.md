# The Race: four rules on live prices, with pretend money

**Start it:** Connectors, then Live mode. The oil prices are free and need no key. Then open **Race**. Keep the app open, or open it once every trading day.

- You can see a pot that just holds, `calm_down_days`, `calm_market`, the textbook rule `new_high` (buy at a 55-day high, sell at a 20-day low), the textbook rule `curve` (own oil only while next month's futures price is below this month's), and how many of 100 lucky copies each rule beats.
- Each finished trading day the wishes are written down before the next price is known. They never change afterwards. It places no orders.
- **Days 1 to 10** only check the machinery: prices arrive, no day is missed, no wild jumps.
- **Day 63** gives the verdict, once: more money than holding, and better than at least 95 of 100 lucky copies. Fixed before the start.

**A pass on day 63 is no reason for real money, and a fail is no reason to drop a rule** (Donald's question, `results/arena/exam/fresh/verdict_recount.txt`, counted twice with separate code).
On old prices our best rule, the week-ahead call, passes this verdict in 5 % of 63-day stretches, and a worthless copy in 6 %. After a year it is 10 % against 6 %, after five years 32 % against 6 %.
In stretches without an oil crash it almost never passes (2 % or less). The 63 days test the machinery, not the rule.

**What to expect** (3.4 million rehearsed races, started on every day from 2007 to April 2024, `results/arena/exam/rehearsal.txt`; they overlap, so they are not
independent): after two weeks a rule is ahead of holding only about 3 times in 10, because it owns less oil and oil often rises. Its strength is losing
less in crashes. About 1 race in 10 passes on day 63, against 1 in 20 for a lucky copy.
Four rules run at once, so the chance that at least one passes by luck alone is up to about 1 in 5. (`new_high` and `curve` came later and are not in these rehearsal numbers.) So failing on day 63 does not prove a rule is bad, and passing is a
reason to keep testing, not proof.

This does not replace the founders' rules (`docs/TRADING_RISK.md`): real money needs the 90-day practice run, and that clock starts with live ships and prices.

**New-high rule:** it often owns nothing for months. In Donald's rehearsals it passed day 63 in only 1.4 % of races, so a fail on day 63 says almost nothing about it.
A rule that joins a race already running gets no verdict in that race: update the app before you start.

**Curve rule:** three months are short for it too. In Donald's rehearsals it passed 5.7 % of races and a lucky copy 4.5 %, because it is often all in for months
and then does the same as holding. Away from oil it does not hold up: untouched on 26 other futures markets it beat holding in 10
(`results/arena/exam/curve_world`).

**Week-ahead call (fifth rule):** holds oil, but steps out for a week when its rules call a drop. It votes with 200 rise and 200 drop rules on the fund's own past prices.
They were learned from 1987 to 28 December 2026 and are frozen in `trading/week_rules.json`. Blind test 1997-2026 on four oil markets: $1,000 became $12,725, holding $3,907,
stepping out under the 100-day average $6,564 (`results/arena/exam/calls/freeze.txt`). That version was picked after seeing that extra facts made it worse, so only live prices can prove it.
**It is crash insurance.** Nearly all of that lead comes from 2008, 2014 and 2020. Without the three crashes it made $20,974 and holding $36,349, and it was behind holding every year from 2021 to 2025 (`results/arena/exam/fresh`).
The Today page shows the daily call. It never trades.

In 64 to 70 % of three-month stretches the frozen rules never step out (Donald), so "same as holding" is not a fail, and three months may say nothing about this rule.
