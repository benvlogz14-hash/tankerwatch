# Sudden shocks: does oil still rise after tankers stop passing?

Written down and pushed on 1 January 2027, before the first run. Fake money, old data, one shot.

**Known before:** we remember big events of these years (Suez blocked in March 2021, the Red Sea from late 2023, anything in the news about Hormuz), so this is no blind test. Slow rules on the same traffic failed before (`results/blind/README.md`, M3 in `results/ships/TRIED.md`).

- **Ships:** IMF PortWatch, tankers a day, 2019 to 27 December 2026. Six passages oil depends on: Hormuz, Malacca, Suez, Bab el-Mandeb, Bosporus, Panama.
- **Shock:** the average of two days is 60 % or less of the average of the 56 days that ended three days before. Only the first one in 30 days at the same passage. Shocks less than 5 trading days after the last trade began belong to that trade.
- **Trade:** buy BNO (the Brent fund) at the open of the first trading day after the second day, sell at the close of the fifth trading day. Costs 0.2 %. Only buying: less oil coming through should mean a higher price.
- **This is the kind version:** it pretends we see the ships the same day. PortWatch is about 4 to 10 days late; a live feed would be needed.

**The one number that decides:** average profit per trade after costs. Passed only if all four hold:
1. at least 10 trades,
2. above zero,
3. still above zero without its best trade,
4. better than 95 % of 5,000 sets with the same number of trades a year on random days.

**Shown, decides nothing:** USO; selling after 1 and 10 days; buying 10 days late (what the free data allows); how far the price had already moved in the 5 days before; each passage; each trade.

If it fails, the 60 %, the days and the passages are not changed to make it pass.

## Result, 1 January 2027: NOT PASSED (`result.txt`, one run)

- 67 trades, average **-0.19 %** after costs (-0.44 % without the best one), right 51 % of the time. Random days of the same years: +0.31 %. Better than only 22.8 % of 5,000 random sets; the mark was 95 %.
- $50 put through every trade became **$39.08**. Just holding BNO from the first trade on: $143.51. Holding carries oil's full risk the whole time, a trade only five days.
- This was the kind version, which sees the ships the same day. So a faster ship feed would not have saved this rule.
- The biggest win, Hormuz on 1 March 2026 (+16.8 %), was followed by Hormuz on 1 April (-11.1 %), 2 May with Suez (-9.3 %) and 5 June (-8.0 %).
- Bab el-Mandeb (+1.84 % in 16 trades) and holding 10 days (+0.86 %) look better, but they are two of many lines that were shown and decide nothing. They are not followed up on the same years.
- Limits: most alarms are storms, holidays or gaps in the data, not crises; real crises are few. This tests this one rule, not every way to trade a crisis.
