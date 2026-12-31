# Daily and weekly trades with pretend money

**Written before any helper started, 31 December 2026.** Real-money rule R1 (never borrow, no short, no futures) is untouched: this is simulation only.

- Open part: prices until the end of 2021 (`data.py`). Helpers may try there as much as they like and write down how often they tried.
- Sealed part: 2022 to today. Only the finished list of at most ten rules is run on it, once, by one command. It is not a perfect seal: whoever writes rules in 2026 knows from memory how those years went.
- One ruler for all: `score.py`. Costs and lending fees are in it, trades start at the *next* open.

**Passed on the sealed part means all of these together:**
1. more than 60 % of the trades right;
2. money after costs, and that is sure in at least 99.5 % of redrawn quarters (0.5 % is 5 % divided by ten rules);
3. it earned in at least 4 of the 5 years;
4. the pot (a tenth per trade) never fell more than 20 %;
5. at least 50 trades.

"Better than the same trade on random days" is shown too. If a rule passes without it, the money comes from the fund bleeding by design, not from clever timing, and we say so.
A pass means: it goes into the live fake-money record. It does not mean real money.
