# The second lock: 2023, and July 2024 to December 2025, together, once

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

**The weeks**
- 2023: 3 February to 29 December, 48 weeks.
- From July 2024, because January to June 2024 is no longer on the server: 9 August 2024 to 26 December 2025, 73 weeks. If 2025 is not complete there: to 20 December 2024, 20 weeks.
- Whether 2025 is in is decided by one thing only, before step 2: are its days there and is its count sound.
- 2019 and 2020 are not used: our berths are those of 2022, and some of today's export berths did not exist then.

**The files:** `fetch.py`, then one file per span with `pack.py`, positions rounded to three decimals like the learning file. The fingerprint `pack.py` prints goes on main before step 2. Both of us score that file.

1. **Is the counting sound? No oil number is looked at.** `donald/step0b.py`, gas carriers against the EIA's list (`lng_2023.csv`; `lng_2024b.csv` from July 2024 on): whole span within 5 %, within 2 ships in
   80 % of the weeks. If not: look for a real cause in the data, repair it, count again, at most twice. A span that is still not sound stays closed. Without 2023, or with fewer than 68 weeks, there is no exam.
2. **The exam, once, all weeks in one run:** `check.py` with both spans. **Passed** = on all weeks together a smaller miss than all four simple guesses (last week, last year, 4 weeks, 13 weeks) **and** better than 99 % of
   5,000 dealt copies. Anything else is *not passed*. Each span is printed by itself and decides nothing.
3. After that these years are used up, like 2021 and 2022. No second try with another rule, another number or other weeks.

**How often would it say PASSED?** (`donald/power2.py`, dealt out of 2021 and 2022)

| how much of the skill of 2021 and 2022 is real | 68 weeks | with 2025, about 120 weeks |
|---|---|---|
| all | 62 % | 86 % |
| 70 % | 35 % | 58 % |
| half | 17 % | 30 % |
| none | 1.1 % | 1.5 % |

A line "2023 alone must be better than the 13-week average" was tried: it stops no more useless rules and costs up to 6 good ones in 100. So it is not in.
A *not passed* therefore doesn't prove that the ships see nothing. It means we can't show it, and we don't claim it.

**Already seen:** 2021 and 2022 completely. Of 2023 one day (5 June), to try the download. The official numbers and the simple guesses of all years are in `donald/eia.csv`, never next to a ship.
