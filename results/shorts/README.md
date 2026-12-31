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

# Result of the one sealed run, 2022 to December 2026: NOT PASSED, both

`exam_2022_2026.txt`, side lines in `side_2022_2026.txt`. Ruler: Donald's, commit `5191e06`.

| | trades | right | a trade, after costs | $1,000 became | years that earned | open prices 2017-21 said |
|---|---|---|---|---|---|---|
| three_legs (main) | 180 | **53.3 %** | **-0.50 %** | $911 | 1 of 5 | 69.5 %, +1.91 % |
| settle_week | 56 | **51.8 %** | **-1.62 %** | $912 | 0 of 5 | 77.8 %, +2.99 % |

By part: fear fund 57.3 % right, -0.79 %; month end 58.9 %, +0.56 %; tankers 34.3 %, -1.46 %.

- 382 variants on the open prices gave a rule that looked splendid and was luck. The helpers guessed 61 to 65 % right for the sealed years. That was too high as well.
- *Not to be used:* shorting the fear fund on any day was right 61.2 % here, +0.28 % a trade, more than our clever days. It was seen after the seal was broken, it had weeks of -50 % and worse before, and it is no rule that was handed in.
- The years 2022 to 2026 are used up for ideas of this kind. The next honest test is prices that don't exist yet.
- Donald's four fall bets on 16 futures markets: none passed (`donald/falls.txt`). F3 is open.
