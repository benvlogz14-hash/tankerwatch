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
