# The second lock: 2023 to 2025, together, once

Proposed by Donald on 30 December 2026, to be vetted by Jeffrey. **It holds from the moment it is on main. Until then, and until step 1 is passed, nobody opens an oil number next to a ship of these years.**
The first lock (`LOCK.md`) ended with a tie on 2021 (*net* 503.5 against 503.8). It stays on the page as that. Its last step, 2023, was not taken.

**What is asked:** do the ships see the official weekly number before it comes out? A pass means exactly that. **It does not mean that it earns money:** knowing the number perfectly
the evening before earned nothing that is clearly more than luck (M1 and M4 in `TRIED.md`). No trade is built on it, whatever comes out here.

**The rule:** J3, unchanged (`berths.py`, `check.py`): average of the last 13 official numbers + half of the ships' swing around their own 13-week average.
Berths and middle cargo sizes are learned from `tracks_2022.csv.xz` only. Nothing from 2021 goes into it.

**The number that decides:** `net_sea` = imports by sea minus exports, EIA weekly, as first published. *Net*, exports and sea are printed and decide nothing.
- Why this one: no ship can see Canada's oil, nearly all of it comes by pipe.
- Not found afterwards: it stood in `donald/mark.py` and `donald/visits.py` before any ship was read. *But it was chosen as the deciding one after 2021 and 2022 were open,* where it does well
  (508 against 528, 616 against 662). So those two years prove nothing for it.

**The weeks** (on 30 December NOAA listed every day of 2024 and 2025, and all of 2023 is downloaded; so the first line should hold)
- If all three years can be had: 3 February 2023 to 26 December 2025 in one piece, 152 weeks.
- If January to June 2024 is missing: 2023 (48 weeks) and 9 August 2024 to 26 December 2025 (73 weeks).
- If 2025 is missing or not sound, it ends on 20 December 2024. In general: every unbroken run of sound days starts with the first Friday at least 33 days after its first day.
- What is in is decided by two things only, both before step 2: are the days there, and is the count sound. The list of weeks goes on main before step 2.
- 2019 and 2020 are not used: our berths are those of 2022, and some of today's export berths did not exist then.

**The files:** `fetch.py`, then one file per year with `pack.py`, positions rounded to three decimals like the learning file. The fingerprint `pack.py` prints goes on main before step 2. Both of us score those files.

**Before the first count** (preparation, costs no repair, no oil number is looked at)
- *Same ruler: done on 30 December.* 2024 and 2025 come from NOAA's new store and in another form than the learning year. Five days of July to December 2024 went through the filter both ways. Of the ship hours
  99.28 % to 100 % are in both (mark: 99 %). The mark for the ships was "the same ships". Word for word that is not reached: the new files leave out an aircraft carrier, some platforms and one ship with a garbled name.
  **Changed after seeing this:** the same ships, *apart from ones that are named and are not tankers*. The one left out on 18 September is a platform (Lucius spar).
  One stays open: a ship on 21 August, 278 m by 62 m, 7 hours, with broken name and type. It could be a tanker, nobody can tell. One such ship in five days is accepted.
- *Ship numbers.* `known_ships.csv` only knows ships up to 2022. The ship numbers of the new years are collected first, because of the blank fields that spoiled the first count of 2021.
  Order: `known.py` on all years, then `pack.py` on each year, then the fingerprint.

1. **Is the counting sound? No oil number is looked at.** `donald/step0b.py`, each year by itself, gas carriers against the EIA's list (`lng_2023.csv`, `lng_2024.csv`, `lng_2025.csv`; `lng_2024b.csv` if only July 2024 on is there):
   the year within 5 %, within 2 ships in 80 % of the weeks. If not: look for a real cause in the data, repair it, count again, at most twice per year. A year that is still not sound stays closed.
   Without 2023, or with fewer than 68 weeks, there is no exam.
2. **The exam, once, all weeks in one run:** `check.py` with all runs. **Passed** = on all weeks together a smaller miss than all four simple guesses (last week, last year, 4 weeks, 13 weeks) **and** better than 99 % of
   5,000 dealt copies. Anything else is *not passed*. Each year is printed by itself and decides nothing.
3. After that these years are used up, like 2021 and 2022. No second try with another rule, another number or other weeks.

**How often would it say PASSED?** (`donald/power2.py`, dealt out of 2021 and 2022)

| how much of the skill of 2021 and 2022 is real | 68 weeks | 121 weeks | 152 weeks, no gap |
|---|---|---|---|
| all | 62 % | 86 % | 93 % |
| 70 % | 35 % | 58 % | 68 % |
| half | 17 % | 32 % | 39 % |
| none | 1.1 % | 1.3 % | 1.1 % |

These odds take for granted that the ships see 2025 as well as 2021 and 2022. They may not: our berths are those of 2022, and a pier built since then is unknown to us, unless the ship types in its own depth. We don't learn new berths for it.
A line "2023 alone must be better than the 13-week average" was tried: it stops no more useless rules and costs up to 9 good ones in 100. So it is not in.
A *not passed* therefore doesn't prove that the ships see nothing. It means we can't show it, and we don't claim it.

**Already seen:** 2021 and 2022 completely. Of 2023 one day (5 June), to try the download, and three days (in February, August and November) to look for blank ships. Of 2024 the five days above. No oil number was next to any of them. The official numbers and the simple guesses of all years are in `donald/eia.csv`, never next to a ship.

## Step 1, 31 December 2026: all three years are sound at the first count

`donald/step0b.py` on the sealed files, after this lock came onto main (31 December, 05:52 UTC). No repair was needed. Donald's count, whole output in `donald/step0b_exam.txt`:

| year | ours | EIA | off | within 2 ships | |
|---|---|---|---|---|---|
| 2023 | 1,157 | 1,183 | -2.2 % | 86 % of 49 weeks | sound |
| 2024 | 1,091 | 1,118 | -2.4 % | 87 % of 46 weeks | sound |
| 2025 | 1,093 | 1,125 | -2.8 % | 89 % of 44 weeks | sound |

So **the weeks of step 2 are fixed: 3 February 2023 to 26 December 2025, one piece, 152 weeks.** The one run, as soon as both counts are the same:

```bash
python results/ships/check.py results/ships/donald/eia.csv results/ships/tracks_2023.csv.xz+results/ships/tracks_2024.csv.xz+results/ships/tracks_2025.csv.xz 2023-02-03 2025-12-26
```
