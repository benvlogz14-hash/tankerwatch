# Shots at the plan, and the official numbers (Donald, 30 December 2026)

Written before any ship track was seen. Files: `visits.py` (visits and barrels from the tracks, tested on seven made-up ships), `eia.csv` (417 weeks as first published), `mark.txt` (how good the mark is), `lng_2022.csv` (a test with a known answer).

**The EIA side is simpler than we feared**
- **The first published numbers are kept, and today's page shows the same ones.** 314 weeks of imports and exports, 2017 to 2022, not one differs. The warning at the end of the plan can go.
- **The week runs from Friday 7:01 to Friday 7:00, New York time** (instructions of form EIA-804), not Saturday to Friday.
- **Imports count on the day of the customs papers, not of unloading.** Exports come from customs filings too; for Canada the EIA uses a model.

**What I would change in the plan before the first result**
1. **Number 1 should be imports *without Canada*.** Canada was 3.5 of 6.3 million barrels a day in the weekly reports of 2022 (3.8 in the later monthly count), nearly all by pipe. The same report prints it. A perfect ship count is only 0.84 right on the total, because Canada swings too.
2. **Number 3 (imports minus exports) is the one to care about.** It moves with the stocks number at 0.57, imports alone at 0.35, exports alone at -0.47. A perfect ship count is 0.94 right on it.
3. **Count whole visits, not port calls: depth when a ship first shows up, minus depth when it leaves for good.** Added over all ships that is number 3 directly. A small tanker that shuttles between a VLCC and the port adds up to zero, so lightering cannot be counted twice. Away less than 5 days = same visit.
4. **A fourth simple guess: the average of the last 13 weeks.** In 2022 it beat the 4-week average on every number (net 723 against 772).
5. **Say what the guess may know:** tracks up to Tuesday midnight UTC, the day before the report. Crews often type the new depth late, so the days after Friday help.
6. **2021 as a second practice year,** if your download can take it. Choose on 2022, check on 2021, and only then use 2023. One year has 52 weeks, and 2022 was a strange one (war, oil from the reserve). Please also keep a list of every variant tried.
7. **Depth is not the same as cargo.** A tanker that puts oil ashore takes in sea water. Plain "change in depth times size" misses about a fifth of a full cargo, and gets half cargoes wrong in another way. Start counting at the depth of an empty ship.

**The mark itself is good.** Ships that know nothing pass in 1 to 2 of 100 tries for each number. Ships that are 0.5 right pass in 84 to 87, ships that are 0.3 right in only 32 to 36.

**First a test with a known answer.** The EIA also prints how many gas (LNG) carriers left each terminal every week: 1,067 in 50 weeks of 2022. If our count from the tracks does not match that list, our counting is wrong, and we know it before we blame the idea.

**The gas carriers in our app: yes, they count as oil.** The usual LNG carrier (295 x 46 m) becomes a Suezmax: 480,000 barrels when full and 260,000 when empty. An older, narrower one becomes an Aframax with 310,000 to 500,000. The app has no word for gas ships.
Rule I want to try on your 2022 file, by shape alone: 280 m or longer and at most 55 m wide, or 262 m or longer and under 44 m wide = gas. I check it against the ships that call at the seven LNG terminals, then fix the app.

**What the file cannot see:** ships under 40 m wide or 219 m long. Some crude from Mexico, Colombia and Ecuador comes on smaller ones. If their share stays even, the averages absorb it. Hawaii (65,000 barrels a day) is outside the port areas of pull request 48.
