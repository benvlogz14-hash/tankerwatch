# Every variant we tried on the practice years, good and bad

| No. | Who | What | Years | sea miss | exports miss | net miss |
|---|---|---|---|---|---|---|
| R1 | rival | same as last week | 2022 | 358 | 801 | 1,009 |
| R2 | rival | same week last year | 2022 | 429 | 966 | 1,071 |
| R3 | rival | average of 4 weeks | 2022 | 272 | 565 | 772 |
| R4 | rival | average of 13 weeks | 2022 | 249 | 556 | 723 |

Average miss in thousand barrels a day.

**Looks at the practice data (no score, but written down all the same)**

- L1, Jeffrey, December 2021 to mid-July 2022: in 617 of 894 stays the typed depth does not change by 2 m or more. Speed before against speed after the stay
  names the direction right in 50 % of the 277 stays where the depth did change, so by itself it says nothing. Loaded or not, ships come in slowly and leave faster.
- L2, Jeffrey, all of 2022 (`berths.txt`): the direction of a cargo guessed from other ships at the same berth is right in 88 % of 1,145 known cases (51 % by always saying the commoner one).

**First scored variant, nothing tuned** (`weekly.py`, `luck.py`; 47 weeks from 4 February to 23 December 2022, so the rivals differ a little from the table above)

| No. | Who | What | sea miss | exports miss | net miss |
|---|---|---|---|---|---|
| | rivals | average of 13 weeks (the best simple guess here) | 248 | 578 | 729 |
| J1 | Jeffrey | 4-week average + half of the ships' swing around their own 4-week average | 260 | 563 | 732 |
| J2 | Jeffrey | 13-week average + half of the ships' swing around their own 13-week average | 245 | 549 | **687** |

J2 against 5,000 copies dealt to other weeks: beats 98.9 % (exports), 98.7 % (net), 82 % (sea). Mark of the exam: 99 %. Four-week swings of ships and official numbers move
together at 0.47 (exports) and 0.50 (net) in the same week, and at -0.16 to 0.18 one week off.

**Donald's looks, 2022** (files in `donald/`)

- Step 0 (`step0.txt`): **failed.** 866 gas carriers counted against 1,067. Whole ships are missing, evenly over the year.
- Shots at J2 (`shots.txt`), no new variant: the clock moved by -5 to +5 days (*net* best at -1 day with a miss of 681, but we do not pick it), gas carriers as a placebo
  (-0.27), directions dealt out among the same cargoes (J2 beats 99.2 % on exports and 100 % on net). J2 is still standing.
- L3, speed (`speed.txt`): coming in, speed says nothing (0.47, where 0.5 is a coin). Going out, the *full* ships are the faster ones: 0.69.
- S0a, Donald: step 0 failed on the first download (866 gas carriers against 1,067). Cause, found on three unfiltered days: ships whose width or length is empty were thrown out by
  `fetch.py`. All years are read again with version 2 of the filter. J1, J2, L1 and L2 stand on the first download and have to be counted again.
- S0b, Jeffrey: the repaired download brought 274 more ships, but J2 came out the same to the last digit, because the repair did nothing for the count: NOAA leaves the size of these ships
  empty on **every** day of every year looked at (2019 to 2022), so there was nothing to look up. Nearly all are ships with IMO numbers from 9.65 to 9.80 million (built about 2015 to 2018).
- **J3, written down before it was scored:** J2, unchanged, with one addition: a tanker with a length and no width gets the commonest width of known tankers of the same length
  (`widths()` in `berths.py`; right side of the oil line for 97 % of 876 known ships; adds 38 oil tankers). Tankers without any length (118, mostly small product tankers by name) stay out.
  This is a second repair. J2 and J3 are both reported. J3 is the one that goes on, better or worse, because it holds more of the real ships.

| No. | Who | What | sea miss | exports miss | net miss |
|---|---|---|---|---|---|
| J2 again | Jeffrey | J2 on the repaired download, no width rule: identical, see S0b | 245 | 549 | 687 |
| **J3** | Jeffrey | J2 with the width rule | 250 | 547 | **680** |

J3 against 5,000 dealt copies: beats 99.3 % (exports), 99.3 % (net), 71 % (sea). *Sea* is now worse than the 13-week average (248).
- S0c, step 0 again, a ship without a size counted as a gas carrier at a gas terminal unless it is known to be shorter than 262 m: 1,003 against the EIA's 1,067 (was 866); within one
  ship in 52 % of weeks (was 6 %, blind guess 35 %). **Still not passed:** the mark was 80 %, and the yearly totals are within 5 % at one of the six terminals with more than 50 ships.
- S0d, Donald: where the last 64 gas carriers were. (1) Many ships fall silent at the pier, and `step0.py` counted *hours heard*; measured by the clock instead (first to last sighting) most of them are back.
  (2) At Freeport chemical and propane tankers from the next pier were counted. `donald/step0b.py`: 1,041 against 1,067 (-2.4 %), within 1 ship in 66 % of weeks, within 2 in 96 %. The agreed mark
  (within 1 in 80 %, or every bigger terminal within 5 %) is **still not passed**: Cameron -7 %, Calcasieu +10 %, Freeport +5.4 %. 52 of the 1,041 have no size at all and are partly not gas carriers.
  J3's own stop rule already goes by the clock: it finds 1,022. Changed after looking at 2022, so only 2021 can confirm it; mark written in the file: year within 5 %, within 2 ships in 80 % of weeks.
- S0e, Donald: `check.py` run here gives the same 680, 547 and 250. J3 also beats all 46 copies that keep the order of the weeks and only slide them. How often a rule that works would pass
  our tests: `donald/power.txt`. No new variant.
- Lock: `LOCK.md`, written before 2021 was opened. J3 goes to 2021 and 2023 as it is. The self-test of `check.py` gives J3's numbers of 2022 again (680, 547, 250).
- S0f, Donald: does the app itself count silent ships right? On our 2022 tracks its arrival rule (`wednesday.py`, back after 5 days away) gives 2,743 arrivals; at most 16 of them are ships that never left,
  12 of those one ship, TURRITELLA, which is no trading tanker but an anchored oil factory in the Gulf (274 m, always 17.1 m deep, never moves). It counts as a full Suezmax arriving each time it is
  heard again. In J3 it has no direction and counts nothing. For `wednesday.py` a small fix is proposed (not back at the same spot). The receivers behind the live feed may hear less than NOAA's: look at the first real weeks by hand.

**Donald's variants of J3, on 2022 only** (`donald/variants.py`). Written down and pushed before the first one was scored. The lock is not touched: 2021 and 2023 are scored with J3.
A variant changes one thing in J3 and nothing else. It counts as better only if its *net* miss is smaller than J3's in 95 % of 5,000 redrawn years (runs of 4 weeks, the same weeks for both).
Otherwise it is written down as "no difference", whatever its number looks like, and could at most be tried on a year that nobody has opened and that is not 2023.

- V1: ships under US flag out (oil from Alaska and coastal trade is neither import nor export), in the scored year and among the berth votes.
- V2: a ship with the shape of a gas carrier counts as oil if it ever typed a depth over 13.7 m (no gas carrier sits that deep).
- V3: a silence of up to 48 hours (was 24) does not cut a stay in two.
- V4: all three together.

| 2022, 47 weeks | sea miss | exports miss | net miss | *net* better than J3 in |
|---|---|---|---|---|
| J3 | 250 | 547 | 680 | |
| V1 US flag out | 253 | 547 | 683 | 20 % of redrawn years |
| V2 deep gas shapes are oil | 252 | 547 | 681 | 26 % |
| V3 silence up to 48 h | 250 | 549 | 683 | 4 % |
| V4 all three | 251 | 549 | 686 | 6 % |

**No difference, four times.** None is taken over. The guess that the US flag made *sea* weak was wrong. Good to know: J3 does not hang on these details, all five lie within 6 of each other.

**What would it be worth? (no ship used, `money/`)**

- M1, Jeffrey: knowing the official number perfectly the evening before, USO, 402 reports 2017 to 2024 (`money/ceiling.txt`). *Net*: nothing at any of four exits (-8 to -38 hundredths of a percent a trade
  after cost, beats 9 to 45 % of dealt copies). *Stocks*: +2, +9, -1, +39, and without 2020 about 0. A guess right to 0.5 loses in most pretend sets for *net*.
- M2, Jeffrey: the hour after 10:30, 70 Wednesdays 2024 to 2026 (`money/hour.txt`): nothing either.
- Limits: "surprise" here means against the number's own 13-week average. What traders expected is not in our data, and only a surprise against *that* should move the price.

**2021, step 1 of the lock (gas carriers only, no oil number looked at)**

- S1a: **NOT SOUND**, 778 against 917, within 2 ships in 53 % of weeks (`step0b_2021_first.txt`). The oil part stayed closed.
  The hole: January to March -53 %, April to December -4 %. On two unfiltered days a third of the big ships of that time come with **every field blank but the ship number**.
  Repair of the data, not of the rule: 1,798 ship numbers seen from April 2021 to December 2022 are kept whatever the other fields say (`known_ships.csv`). January to March is read again.

**M4, Donald: the ceiling again, with a better stand-in for what traders expected** (`money/donald/expected.py`). Written down and pushed before it was run. No ship used.

- Looked for the analysts' survey first: no free list with dates and clear permission was found. Single headlines exist, but no honest full series, and the API's Tuesday number belongs to its subscribers.
- Stand-in A: the average of the same week in the 5 years before (the season, which every analyst starts from).
- Stand-in B: a guess learned only from earlier weeks, out of the season, last week, the 13-week average and how far USO moved from the last Friday to the evening before the report.
- Surprise = official number minus the stand-in. Entry, exits, cost and weeks as in M1. For *stocks* and *net*.
- **One number decides:** *stocks*, stand-in B, evening before to the close of report day, both ways, after cost: above zero with and without 2020, and better than 99 % of 5,000 dealt copies.
  The other 15 combinations are shown and decide nothing.

**M4, result: not passed** (`money/donald/expected.txt`, 402 weeks). *Stocks* against stand-in B, close of report day: +10 hundredths of a percent a trade, +5 without 2020, beats 95.9 % of dealt copies
(mark: 99 %). Knowing the number perfectly goes with the day's price move at only 0.04 (1 would be always). *Net* loses at every exit, against every stand-in.
Limit: the stand-ins are ours. B misses the stock change by 4.1 million barrels (the 13-week average by 4.6), a real survey may miss by less. So this doesn't prove that a real surprise is worth nothing.
- M3, Jeffrey: shares of six tanker companies, owned only while tankers take longer ways (Cape against Suez and Red Sea, PortWatch 2019 to 2026), one rule written before the run
  (`money/tankers.txt`). **Not passed:** $1,000 became $1,120 against $12,244 for holding; beats 9 % of slid copies. The side line *all tanker cargo* ($6,259, 91 % of slid copies) lost to
  holding too and is not followed: it was not the rule. That holding did so well is hindsight, the six were picked because they exist today.

**W1 and W2, Donald: what do the ships see early? 2022 only, no price** (`donald/early.py`). Written down and pushed before it was run. The lock is not touched.

- **W1, how early is J3 good?** The week ends on Friday, the number comes on Wednesday. J3 is worked out again as if we stood on the Monday, Tuesday, Wednesday, Thursday or Friday *of the week itself*, or on
  the Saturday or Sunday after it: only positions heard until then, a ship that has not been seen leaving has not left. The swing of the part week is measured against the same part of the 13 weeks before, half of it counts,
  as in J3. Nothing is fitted. A day counts as *early enough* if *net* misses by less than the 13-week average in 95 % of 5,000 redrawn years (runs of 4 weeks).
- **W2, do waiting ships warn?** Big oil tankers lying still but not at a pier, off Houston (28.6 to 29.6 N, 95.3 to 94.0 W) and Corpus Christi (27.3 to 28.1 N, 97.4 to 96.4 W), average over the hours of the week,
  against their own 13 weeks before. **One number decides:** more waiting ships go with *lower official exports one week later*, more clearly than in 95 % of copies slid along the year.
  The same week, two weeks later, each port alone and our own count of leaving barrels are shown and decide nothing.

**W1 and W2, results** (`donald/early.txt`)

- **W1: J3 is ready six days before the number.** On the Thursday, a day *before* the week is over, *net* misses by 670 (13-week average: 729), better than the average in 100 % of redrawn years, as good as with
  everything known later (680). The small differences between the days are chance and no day is picked. **Monday, Tuesday and Wednesday don't count,** although their lines look good (707, 695, 684): they use the
  official number of the week before, and that comes out only on Wednesday at 10:30. A mistake in the plan, seen after the run. Everything here is the practice year on which J3 was built.
- **W2: not passed.** Waiting ships off Houston and Corpus Christi say nothing about official exports a week later (-0.05, lower than 57 % of slid copies, mark 95 %), nor in the same week, nor for one port alone.
- S1b: January to March repaired: 885 against 917 (-3.5 %), within 2 ships in 74 % of weeks (January to March 83 %). Mark 80 %: **still NOT SOUND**, the oil part stays closed (`step0b_2021.txt`).
  Found on three more unfiltered days: from April to December 2 to 3 % of the known ships are lost the same way (number there, type or size wrong or blank). These months are read again too.
  **Written before that count: this is the last repair.** If `step0b.py` still says NOT SOUND, 2021 is not used and stays closed. The mark is not moved.
- S1c: April to December repaired too: 895 against 917 (-2.4 %), within 2 ships in 83 % of weeks: **sound** (`step0b_2021_last.txt`). The oil part of 2021 is opened, once.

**2021, step 2 of the lock: J3 on a year it was not built on** (43 weeks, `check_2021.txt`)

| | ships miss | 13-week average | beats dealt copies |
|---|---|---|---|
| **net (decides)** | 503.5 | 503.8 | 83 % |
| exports | 474 | 497 | 97.0 % |
| imports by sea | 284 | 332 | 99.8 % |

*Net* passes the first gate by less than one thousand barrels a day, that is a tie and no proof of anything. The strict line for one year is not reached. In 2022 it was the other way round: *net* good, *sea* nothing.
- `LOCK2.md`: the new exam, 2023 to 2025 as far as the days can be had, `net_sea` decides, J3 unchanged. `check.py` prints `net_sea` and takes two or more spans; the numbers of 2021 and 2022 stay the same (net 501 and 680,
  net_sea 508 and 616). `eia.csv` now goes to December 2025, the older lines are unchanged. In the gas carrier list of 2025 the new terminal Plaquemines is taken out, because we don't count it.

**After 2021: is it worth opening 2023?** (Donald, `donald/chance.py`, `donald/newlock.py`, `donald/early_2021.py`. 2023 and 2024 not read.)

- `check.py` on `tracks_2021.csv.xz` gives *net* 501 instead of 503.5 (exports 471, sea 282). The file on main has positions rounded to three decimals, the first run did not. So even the rounding is bigger
  than the 0.3 by which *net* went through the gate. The first run stands, it is a tie.
- 2021 as it came, 2023 dealt: the lock would say PASSED in 64 % if 2023 is like 2022, in 21 % if like 2021, in 40 % if a mixture. Without any skill 1.9 %.
- In *net* there is oil no ship can see: Canada, mostly by pipe, swings by 223 thousand barrels a day from its own average, *net* as a whole by 614.
  Without it, **imports by sea minus exports**, J3 unchanged: 508 against 528 (2021) and 616 against 662 (2022), better in both. This was looked at *after* both years were open, so it proves nothing yet.
- As the one deciding number on 2023 and 2024 together at 99 %, it would pass in 78 % if the skill is as in 2021 and 2022, in 46 % if 70 % of it is real, in 23 % if half is, and in 1 % without skill.
- Thursday line on 2021: *net* 504 against 504, exports 481 against 497, sea 280 against 332. Thursday is about as good as everything known later here too.

**The second exam, step 1: are the counts sound?** (Jeffrey, 31 December, first count of each year, no repair used, `step0b_2023.txt`, `step0b_2024.txt`, `step0b_2025.txt`)

| year | our gas carriers | EIA | off | within 2 ships | |
|---|---|---|---|---|---|
| 2023 | 1157 | 1183 | -2.2 % | 86 % of 49 weeks | sound |
| 2024 | 1091 | 1118 | -2.4 % | 87 % of 46 weeks | sound |
| 2025 | 1093 | 1125 | -2.8 % | 89 % of 44 weeks | sound |

So the first line of `LOCK2.md` holds. **The list of weeks, written before step 2: every EIA week from 3 February 2023 to 26 December 2025, one unbroken run, 152 weeks.**

**The second exam, step 2: PASSED** (31 December 2026, one run, all 152 weeks, `check_2023_2025.txt`). Donald's counts of step 1 were the same to the last ship.

| imports by sea minus exports, average miss | ships | 13 weeks | 4 weeks | last year | last week | beats dealt copies |
|---|---|---|---|---|---|---|
| **all 152 weeks (decides)** | **623** | 666 | 642 | 769 | 865 | 100.0 % (mark 99 %) |
| 2023 | 864 | 886 | 806 | 860 | 1010 | 85.4 % |
| 2024 | 499 | 541 | 584 | 789 | 834 | 99.3 % |
| 2025 | 524 | 589 | 548 | 665 | 762 | 99.9 % |

- Better than the 13-week average in each year. In 2023 alone two of the simple guesses did better.
- The gain is small: 6 % less miss than the 13-week average, 3 % less than the best simple guess.
- Side lines, they decide nothing: exports 529 against 573, *net* 670 against 687, sea 318 against 337.
- What it means: the ships see the official number early. What it doesn't mean: that it earns money (M1 and M4). These years are used up now.

**Donald's check of the second exam** (31 December): same files, same command, the output is the same letter by letter. PASSED stands. Afterwards, and deciding nothing (`donald/after.py`):
- *The fair rival for 67 % is not a coin.* The official numbers alone also know something: "the side of the last 4 weeks" is right in 60.5 %, "last year's side" in 62.5 %. So the ships add about 5 points, not 17.
- *The lead over the best simple guess is small:* 623 against 642 for the 4-week average, 3 %, and it holds in 73 % of redrawn histories. Over the 13-week average it is 7 % and holds in all of them.
- *The ships do know something the past numbers don't.* A blend learned only on the weeks before (weeks 53 to 152): the official numbers alone miss by 574, with the ships 507. That is 12 % better.

**Correction (Donald, 31 December):** the fair rival for the 67.1 % right way is not a coin but the best simple guess, last year's side, 62.5 %. The ships add about 5 points.
