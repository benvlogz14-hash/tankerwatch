# Can ships tell us an official oil number before it is published?

Ryan's goal (30 December 2026): use each tanker's position, speed and depth in the water to work out how much oil is moving, and so guess
official oil numbers before they come out. Written down before any result was seen.

**Files:** `tracks_2022.csv.xz` holds December 2021 and all of 2022, thinned from NOAA (public domain).
**Data:** real ship tracks of US waters from NOAA (free, public), one line per big tanker and hour. Speed always, depth for about 95 %.
**Practice year: 2022.** Look at it, tune on it, as often as we like.
**Exam year: 2023.** Jeffrey downloads it and does not open it. Donald does not get it. It is used once, after the rules are locked on main.

| Number | Who publishes it | When | Why ships could know it |
|---|---|---|---|
| 1. US crude imports by sea | EIA | Wednesday, for the week to Friday | loaded tankers arriving |
| 2. US crude exports | EIA | same | tankers leaving loaded that came in empty |
| 3. Imports minus exports | EIA | same | both together, and it moves the stocks number that traders watch |

**What gets better step by step (each step has to beat the one before on 2022):**
1. Donald's rule from pull request 48 as it is.
2. Barrels from *change in depth*: how deep before and after the port call, times the ship's size. That is oil put ashore, not oil on board.
3. Speed: loaded ships are slower. Measure how much on real ships, use it where the depth is missing or old, and to guess the hour of arrival.
4. Leave out gas carriers. They are in the same ship group and as long as the biggest oil tankers, but never sit deep.

**Exam mark, for each of the three numbers:** smaller average miss in 2023 than all three simple guesses (same as last week, same week last year,
average of the last 4 weeks), and better than 99 % of 1,000 copies with the ship part dealt to other weeks (99 and not 95, because we try three numbers).
**What a pass means:** the ships can count. It does not mean the price can be guessed. That is the next question, with its own test.
**What this cannot show:** the archive has better receivers than the free live feed. A pass here must be repeated live. EIA's page shows today's
numbers for 2022 and 2023, which may differ a little from the first published ones.

## Version 2 (30 December 2026, 17:05 UTC, still before any result). Where it differs, this part counts.

Donald's seven points are in (`donald/ANSWER.md`), checked by Jeffrey against the EIA's own page: 314 weeks, no difference.

- **Step 0, a test with a known answer:** count the gas (LNG) carriers that leave each US terminal per week in 2022 and compare with the EIA's list.
  If our weekly count is not within 1 ship in at least 8 of 10 weeks, we repair the counting before we look at any oil number.
- **Three numbers:** 1. imports without Canada (`sea`). 2. exports. 3. **imports minus exports (`net`), the main one,** because it moves with the stocks number (0.57).
- **Whole visits:** depth when a ship first shows up, minus depth when it leaves for good. Away less than 5 days is the same visit.
- **Four simple guesses to beat:** last week, same week last year, average of 4 weeks, average of 13 weeks.
- **What a guess may know:** tracks up to Tuesday midnight UTC before the report. The EIA's week runs from Friday 7:01 to Friday 7:00 New York time.
- **Practice 2022, check on 2021, exam 2023, once.** The rule goes to main before 2023 is opened.
- **Every variant tried goes into `TRIED.md`,** with its result, also the bad ones.
- **Mark:** as above, against four rivals and 99 % of the copies. `net` decides. `sea` and `exports` alone are half a success and are called that.
