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

**What would it be worth? (no ship used, `money/`)**

- M1, Jeffrey: knowing the official number perfectly the evening before, USO, 402 reports 2017 to 2024 (`money/ceiling.txt`). *Net*: nothing at any of four exits (-8 to -38 hundredths of a percent a trade
  after cost, beats 9 to 45 % of dealt copies). *Stocks*: +2, +9, -1, +39, and without 2020 about 0. A guess right to 0.5 loses in most pretend sets for *net*.
- M2, Jeffrey: the hour after 10:30, 70 Wednesdays 2024 to 2026 (`money/hour.txt`): nothing either.
- Limits: "surprise" here means against the number's own 13-week average. What traders expected is not in our data, and only a surprise against *that* should move the price.

**2021, step 1 of the lock (gas carriers only, no oil number looked at)**

- S1a: **NOT SOUND**, 778 against 917, within 2 ships in 53 % of weeks (`step0b_2021_first.txt`). The oil part stayed closed.
  The hole: January to March -53 %, April to December -4 %. On two unfiltered days a third of the big ships of that time come with **every field blank but the ship number**.
  Repair of the data, not of the rule: 1,798 ship numbers seen from April 2021 to December 2022 are kept whatever the other fields say (`known_ships.csv`). January to March is read again.
- M3, Jeffrey: shares of six tanker companies, owned only while tankers take longer ways (Cape against Suez and Red Sea, PortWatch 2019 to 2026), one rule written before the run
  (`money/tankers.txt`). **Not passed:** $1,000 became $1,120 against $12,244 for holding; beats 9 % of slid copies. The side line *all tanker cargo* ($6,259, 91 % of slid copies) lost to
  holding too and is not followed: it was not the rule. That holding did so well is hindsight, the six were picked because they exist today.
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
- `LOCK2.md`: the new exam, 2023 and from July 2024 on, `net_sea` decides, J3 unchanged. `check.py` prints `net_sea` and takes two or more spans; the numbers of 2021 and 2022 stay the same (net 501 and 680,
  net_sea 508 and 616). `eia.csv` now goes to December 2025, the older lines are unchanged. In the gas carrier list of 2025 the new terminal Plaquemines is taken out, because we don't count it.
