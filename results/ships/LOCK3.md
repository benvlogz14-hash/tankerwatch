# The third lock: the blend, on the whole of 2026, once

Proposed by Donald on 31 December 2026, to be vetted by Jeffrey. It holds from the moment it is on main. **No ship of 2026 has been read, and no official number of 2026 is in `donald/eia.csv`.**

**Why another one:** J3 passed on 2023 to 2025 (`LOCK2.md`), but its lead over the 4-week average is only 3 %. Afterwards a blend of the past official numbers *and* the ships looked clearly better.
That was seen after the exam, so it needs new weeks.

**The blend,** fitted once on all 242 weeks of 2021 to 2025 and frozen (`donald/blend.py`, `donald/blend.json`). Everything is a distance from the average of the last 13 official numbers, *imports by sea minus exports*:

`-11.2 - 0.087 x last week + 0.350 x average of the last 4 weeks + 1.656 x the ships' part of J3`

**The rival that counts** is the same blend without the ships (*plain*), fitted on the same weeks: `-29.7 - 0.019 x last week + 0.346 x average of the last 4 weeks`.

| each week guessed by a blend that only knew the weeks before it | blend | plain | J3 | best simple guess |
|---|---|---|---|---|
| 2023 | 850 | 878 | 864 | **806** |
| 2024 | 500 | 559 | **499** | 541 |
| 2025 | **500** | 572 | 524 | 548 |
| all 152 weeks | **611** | 664 | 623 | 642 |

**The weeks:** 2 January to 25 December 2026, 52 weeks, with the end of 2025 as the run-up. NOAA has January to September already (273 days, seen by Jeffrey on 31 December); the rest will come some time in 2027. **We wait for the whole year.**
Nine months alone say less (57 % against 65 %, see below), and looking early would spoil the rest.

**Now, sealed:** download what is there, `known.py`, `pack.py`, fingerprint on main. Then the count of the gas carriers, same marks as in `LOCK2.md` (within 5 %, within 2 ships in 80 % of the weeks, at most two repairs).
*Done on 31 December for January to September:* 991 against 1,016, -2.5 %, within 2 in 89 % of the weeks. Sound at the first count, the same for both of us. October to December come as a second file and are counted the same way.

**The exam, once:** passed = a smaller miss than *plain*, a smaller miss than all four simple guesses, and better than 95 % of 5,000 copies with the ships' part dealt to other weeks.
The script is written now: `donald/exam_2026.py`. It takes the two files of 2026 joined with +, checks their fingerprints, and stops without counting an oil ship as long as one day of ships or one official number of the year is missing, or the gas ship count of the whole year is not sound.
95 and not 99 %, because it is one rule, one number and one try, and because J3 has already passed at 99 %.

| how much of the ships' part is real | 26 weeks | 39 weeks | 50 weeks |
|---|---|---|---|
| all | 39 % | 57 % | 65 % |
| half | 17 % | 20 % | 24 % |
| none | 5 % | 4 % | 4 % |

So a *not passed* would be no surprise even if the blend is good. Then J3 stays what we show.

**A pass means** the ships add something to what everybody can read off the old numbers. **It is not money:** knowing the number perfectly the evening before earned nothing sure (M1, M4).
