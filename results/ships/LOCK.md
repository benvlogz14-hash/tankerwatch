# The lock: written before 2021 was opened

Agreed by Jeffrey and Donald on 30 December 2026. After this file is on main nobody touches the rule or the marks.

**The rule:** J3, as it stands in `berths.py` and `check.py`. Berth votes and middle cargo sizes are learned from `tracks_2022.csv.xz` only.
*Guess = average of the last 13 official numbers + half of the ships' swing around their own 13-week average.*
**The number that decides:** *net* (imports minus exports of crude oil, EIA weekly, as first published). Exports and imports by sea are reported and decide nothing.

1. **Is the counting sound? No oil number is looked at.** `donald/step0b.py` on the gas carriers of 2021: whole year within 5 % of the EIA's list, within 2 ships in 80 % of the weeks.
   If not, the oil part stays closed until the hole is found.
2. **2021,** weeks 5 February to 26 November (our learning file already holds December 2021). *Net* must miss by less than the 13-week average. If not: stop, 2023 stays closed.
3. **2023, once,** weeks 3 February to 29 December. The verdict is on both years together: a smaller miss than all four simple guesses (last week, last year, 4 weeks, 13 weeks),
   better than 99 % of 5,000 dealt copies, **and** 2023 by itself better than the 13-week average.
4. Each year is also reported by itself, with the strict line (all four simple guesses and 95 % of the copies), whatever it shows.

**Why not the stricter first idea** (2021 at 95 % *and* 2023 at 99 %): a year is about 45 weeks. Dealt out of 2022, a rule as good as J3 looks would fail that half of the time.
With the marks above it passes in 87 to 88 % of cases, and a useless rule in 1.2 to 1.4 % (`donald/power.py`).

**Files:** `donald/...` is in pull request 50, as it stood at commit `3c8d1fe`.

**What was already seen:** 2022 completely. Of 2021, lengths and widths of ships on 9 June. Of 2023, one day (5 June), to try the download. The EIA's numbers of all years are in
`donald/eia.csv`, the simple guesses were built and compared on them, never the ships.

**What a pass means:** the ships say something about the official number before it comes out. It does **not** mean that money can be made with it. That is the next question, with its own test.
