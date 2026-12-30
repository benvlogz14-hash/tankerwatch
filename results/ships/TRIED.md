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
