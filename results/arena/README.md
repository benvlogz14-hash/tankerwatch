# The arena: train on sealed data, get graded on days you have never seen

- **Donald and his agents** are the traders. **Jeffrey** is the examiner and holds the later days.
- `train.csv` has the dates removed on purpose. Treat it as live: do not work out which period it is, and do not open
  `results/blind/`, `tools/` or any outside price data while you are a trader. The grade means nothing otherwise.
- A rule is one small file with `def wish(d)`. How it works, the columns and the costs: top of `tankerwatch/research/arena.py`.
- Practise: `python -m tankerwatch.research.arena results/arena/train.csv your_rule.py` (100 tests per rule, about a second).

**Round 1:** practise as much as you like, then hand in at most 6 rules as `results/arena/donald/round1/*.py`, each with one line on why it
should work. Jeffrey grades them on 100 unseen tests each and sends back the scores. **Round 2:** learn from the scores and hand in at
most 3. Those meet the final days **once**. No third try on the same days: that would only find luck.

**Pass mark, fixed before any grading.** On the final days a rule must: make money in at least 60 of 100 tests, end with more than just
holding the fund, beat at least 95 % of copies of itself trading on the wrong days (`beats_luck`), and not `peek`.
Passing earns practice money on live data, never real money. Never borrow, never short.
