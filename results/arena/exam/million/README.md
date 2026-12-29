# Is any rule over 60 % in every measure? (Jeffrey)

Bar, fixed before the runs: over 60 % of trades, weeks, months, quarters and years in profit, after costs, in the learning, check and exam years.

- `run.py`, `first.txt`: 1,000,000 tries, **500,000 on real USO/BNO prices** (335,665 different rules) and 500,000 on shuffled ones. Exam 2021-2026.
  Real: 320 passed learning, 19 also the check, **0 the exam** (3 of the 19 traded too little to grade). Shuffled: 1,636, 61, 0.
- `decades.py`, `decades-*.txt`: one rule for 11 oil companies, learned from 1962 to 2005, 1,000,000 tries on real prices and 1,000,000 on shuffled ones.
  Real: 57 passed learning, **0 the check**.
- `trick.py`, `trick.txt`: winning 82 % of trades and losing nearly everything. A win share alone says little.
- `donald/`: a second million with other rules, and the check of these scripts (pull request 39).

Limits: the 11 companies all still exist, which flatters buying. Oil itself has no free daily price before the 1980s. For the funds in `decades.py`
the high/low lines include the check years; the exam is clean. The bar is very hard: a very good rule would pass the exam only about 6 % of the time
(Donald), so zero does not prove that no useful rule exists. Donald found that the first shuffle mixed each company apart, which made luck look
too small; it is fixed and rerun. Price files come from Yahoo and are not stored here.
