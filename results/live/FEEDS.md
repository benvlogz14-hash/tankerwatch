# Which paid ship feed could replace AISStream? (1 January 2027)

Short answer: **MyShipTracking is the only one with public signs that it hears both Corpus Christi and Los Angeles. Nobody has proved it hears enough.** That can be tested for free, first by eye, then with a trial key. Buy nothing before that.

How this was made: from search results that quote the sellers' pages. The sellers' own sites are blocked from our machines, so **every price and limit must be read again on the seller's page**. No account was made, no feed was called.

## What we need (`feed_need.py`, years 2023 to 2025, already used up)

- **One look every 2 hours is enough, every hour is best.** J3 misses by 622 to 625 at 1, 2 or 3 hours and does not get worse with fewer looks. The gas ship count, which tells us whether the feed hears enough, does: its mark holds in 99 % of the 8-week stretches at 1 hour, 92 to 95 % at 2, 73 to 91 % at 4. The small differences in J3 and "right side" are luck, so this is no reason to change the rule.
- **Depth is nice, not necessary.** Without any depth J3 misses by 632 instead of 623 (the 13-week average: 666). The berths know the direction.
- **Needed:** ship number, place, time, speed and status ("moored"), from ten or so small areas. Large tankers in them: about 100 at any hour. Length and width we can take from NOAA's files for known ships.

## The sellers

| | Price a month | How it counts | Status / depth | Corpus Christi and Los Angeles | Free test |
|---|---|---|---|---|---|
| **MyShipTracking** | €90 for 50,000 credits, €185 for 200,000, €350 without limit, plus VAT | 1 credit per ship found, 3 with depth, all kinds of ships, at most 500 per look | yes / yes | **Signs of both:** its port pages show ships in port, a tanker lying in Corpus Christi on 21 December, another near Long Beach on 29 December | trial key, 2,000 credits, 10 days |
| **VesselAPI** | $14.99 for 1,500 calls, $59.99 for 15,000, $159.99 for 30,000 or 60,000 (its pages differ) | per call, 50 ships a page, areas up to 4 degrees | yes / only ship by ship | nothing found. Lives partly on volunteer networks, and its satellite backup ended in November | 150 calls a month, no card |
| **Datalastic** | €199 for 20,000 credits; 80,000 costs more, price not found | 1 credit per ship found, can ask for tankers only | not confirmed for areas | nothing found | two weeks for about €9 |
| **Data Docked** | from €80 | 10 credits per circle of 50 km | not shown for areas, so probably useless to us | nothing found | 20 credits |
| **AISbox** | $500 (28 days) per area watch | flat | not found | nothing found | none found |
| **VesselFinder, VT Explorer** | on request | flat fee per area, VesselFinder can filter tankers | yes / yes (VesselFinder) | VesselFinder has a page of ships at Corpus Christi; Los Angeles not found | ask |
| **Kpler (MarineTraffic)** | on request, by contract | | | | |

**Gangway AIS** wrote to us under pull request 63 on 2 January (the seller's own comment, which also gave the tip about the age of positions in step 1). Paid, access agreed with each client. We could not open its site, so nothing about it is checked; it would have to pass the same free test as the others.

AISHub gives its whole network free to anyone whose own receiver hears ten ships or more, 90 % of the time. It lists stations in Corpus Christi (58 ships), Wilmington in Los Angeles (54) and Sabine Pass (417). Only an option if one of us lives near a busy harbour, and its rules forbid passing the raw data on.

## What it would cost us

- **MyShipTracking, about €185.** Every 2 hours the 100 or so known tankers (about 36,000 credits a month) plus one full look a day for new ones (about 45,000 if it finds 1,500 ships, my guess). €90 is too tight.
- **VesselAPI, about $60.** 15,000 calls are 41 pages per look at one look every 2 hours, or about 2,000 ships.
- The first guess that counts comes after about 12 weeks and the verdict needs 52 more, so about 15 months: near €2,800 plus VAT, or $900.

## Before anybody pays

1. **By eye, free, no account, 5 minutes:** open the map on myshiptracking.com, zoom in on Ingleside (Corpus Christi) and on Long Beach and El Segundo (Los Angeles). Are tankers lying at the piers, and **how old is each one's last position**? A moored ship still reports about every 3 minutes, so a few minutes old is good and an hour old means the feed hears that pier badly. Look three or four times over a day or two, because one good look can be luck. The same on vesselfinder.com.
2. **Trial key:** one look at the berths of 2022 and the seven gas piers, as in `feed_check.py`. Small areas, because 2,000 credits are 2,000 ships. I would ask for at least 80 % of the berths, weighted by stops, and the four big gas piers (Sabine Pass, Corpus Christi, Cameron, Freeport). Without one of those four our own mark never holds.
3. **Read the terms.** MyShipTracking's say: for internal use only, nothing made from the data may be published, and everything must be destroyed when the subscription ends. Our weekly record is public on GitHub, so **ask them in writing first**. VesselAPI's also say internal use only.

## Is it worth it?

Not yet, I think. Knowing the official number early earned nothing sure in our tests (M1 and M4 in `TRIED.md`). NOAA's files of 2026 are free and will give the locked exam (LOCK3) some time in 2027. If the ships fail there, a paid feed would have been wasted. The free tests above cost nothing and can be done now.

Sources: [MyShipTracking prices](https://api.myshiptracking.com/api-pricing), [areas](https://api.myshiptracking.com/docs/vessels-in-zone), [terms](https://api.myshiptracking.com/docs/terms), [Corpus Christi](https://www.myshiptracking.com/ports/port-of-corpus-christi-in-us-usa-id-129), [Los Angeles](https://www.myshiptracking.com/ports/port-of-los-angeles-in-us-usa-id-279), [Golden State](https://www.myshiptracking.com/vessels/golden-state-mmsi-367342960-imo-9407562), [Ohio](https://www.myshiptracking.com/vessels/ohio-mmsi-338227000-imo-9704776) · [VesselAPI prices](https://vesselapi.com/pricing), [docs](https://vesselapi.com/docs/vessels), [terms](https://vesselapi.com/terms-and-conditions), [sources](https://vesselapi.com/privacy-policy) · [Datalastic](https://datalastic.com/pricing/) · [Data Docked](https://datadocked.com/vessels-by-area-api) · [AISbox](https://aisbox.net/) · [VesselFinder](https://www.vesselfinder.com/vessel-positions-custom-area-api) · [VT Explorer](https://www.vtexplorer.com/ais-data-en/) · AISHub stations [3577](https://www.aishub.net/stations/3577), [2135](https://www.aishub.net/stations/2135), [2650](https://www.aishub.net/stations/2650) · [AISWire's comparison](https://github.com/IberiaTech-Solutions/aiswire) · [AISStream's goodbye](https://github.com/aisstream/issues/issues/387)
