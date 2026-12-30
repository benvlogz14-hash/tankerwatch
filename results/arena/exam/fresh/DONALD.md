# Donald: 5 billion runs, round 5 (Ryan, 30 December 2026)

Question: **is the CFTC lead (who bets on oil) real?** Everything needed is in this repo, nothing to download, except your own copy of pysystemtrade (PST below). Tried here without my private files: works.
From `results/arena/exam/fresh`, about 75 minutes on 4 cores, 5 billion runs or more. Skip any step that would need a permission prompt.

```bash
mkdir -p /tmp/s5; export TW_PACKS=,+bets OPENBLAS_NUM_THREADS=1
for a in "41 real" "43 real" "42 fake" "44 fake"; do set -- $a; python -W ignore school.py PST - data /tmp/s5 $1 $2 75 & done; wait
python -W ignore exam.py PST - data /tmp/s5 > donald-exam.txt
```

If the count is under 5 billion, add schools 45 to 48. Without Yahoo your years stop in 2023: say so next to the numbers.

**Pass mark:** the one in `exam.py`, unchanged. **Extra, fixed now:** the lead counts as real only if both real pupils beat both fakes in steadiness over 2016-2023, AND at least one still beats holding in money with 2020 left out.

**Then, in this order:**
1. `bets_luck.py` on your best real pupil.
2. The real release dates: Friday 15:30 New York time, later around holidays and government shutdowns. I use Tuesday + 6 days.
3. Where was each call right and wrong? Same diary as `exact.py`.
4. Add your lines to `.claude/skills/oil-lessons/SKILL.md`, and ideas for free, shareable sources for `results/live/collect.py`.

## Doubled by Ryan, 30 December: 10 billion runs in all

Let schools 41 to 44 finish as they are. Then a second set of the same size with fresh seeds, on the 20 other markets, where nobody has looked before:

```bash
mkdir -p /tmp/s5b; export OPENBLAS_NUM_THREADS=1
for a in "55 real" "57 real" "56 fake" "58 fake"; do set -- $a; python -W ignore elsewhere.py school PST /tmp/s5b $1 $2 90 & done; wait
python -W ignore elsewhere.py exam PST /tmp/s5b > donald-elsewhere.txt
```

The pass mark is in `elsewhere.py`, unchanged. Jeffrey runs 51 to 54 of the same test, so we can see whether two independent searches agree. If the total is under 10 billion, add schools 59 to 62 the same way. Report the real count, also if it falls short.
