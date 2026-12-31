# The finalists, frozen on 31 December 2026 before the sealed years were opened

- `three_legs.py` (main): fear fund short after a panic or before the monthly settlement; one chased tanker share short; the month's loser bought before month end. All legs held 5 trading days.
- `settle_week.py`: only the settlement part, alone. It is inside the main one, so two passes are not two proofs.
- 39 ideas, 382 variants on the open prices (until 2021), 38 helpers, everything in `../round1/notebook.json`. The joined main file is number 382 and was not graded by a helper judge.
- **The helpers' own guess for the sealed years:** 61 to 65 % right and +1 to +1.5 % a trade, not the 70 % of the open prices. If half the edge is luck, a pass happens in one of four or five cases.
- `../exam.py` is the one run, against the five marks of `../README.md`. Worst case to plan for: one fear fund trade of -50 % to -85 %, which is 5 to 8.5 % of the pot.

**Before the seal, after Donald's check (31 December, 06:22 UTC):** the exam is run with Donald's repaired ruler, commit `5191e06` of pull request 60, and with one more mark from Donald: *still above zero with one more loss of the worst size there ever was*.
Printed next to it and deciding nothing (`../side.py`): entry at the next close instead of the open, 10 % lending fee for tanker shares, the share of right *bets* (trades of one leg that start on the same day count as one).
