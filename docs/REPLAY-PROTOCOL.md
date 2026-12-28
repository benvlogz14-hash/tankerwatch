# Blind replay: how a session runs

**Status: in force for every session.** The steps below are built (Simulation screen → Replay tab, `docs/REPLAY.md`); the one thing still done by hand is copying the score into the research findings (see "At the end").

Jeffrey plays past oil data forward one day at a time. Donald trades it with practice money without knowing what comes next. The score is compared with the bot and with simply holding USO, the oil fund. No real money is involved, and the app refuses to run a replay while live trading is switched on.

A replay can show that a way of trading is bad. A few good replays cannot show that it is good.

## Two kinds of session

| | Rehearsal | Scored replay |
|---|---|---|
| Data | Simulated ships and prices | Real recorded prices, plus real ship data once we have it |
| Purpose | Check the steps, the rules and the hiding | Learn how Donald's decisions compare |
| Does the score count? | No | Yes |
| When | As soon as the replay engine lands | After real prices are loaded |

Real prices can be downloaded for past dates. **Ship positions cannot:** the app only has them from the day the AIS key is added. Until then a scored replay tests decisions made on prices alone, and the report must say so.

## Who does what

- **Jeffrey** picks the dates, starts the replay, keeps the dates' outcome to himself, and publishes the score.
- **Donald** reads the data, decides, trades the `donald` account and writes down why.
- **The bot** runs the same dates on its own account.
- **Ben and Ryan** can watch at any time. Please do not tell Donald anything about oil prices or news from those dates until the score is out.

## Before the start

1. **Dates.** After October 2026, because Donald may remember events before that from training. Every date must already be over. Jeffrey picks them without looking for a good or bad stretch, and does not reuse dates Donald has traded.
2. **Length.** 20 trading days.
3. **Leak check.** With the clock set to the start, Jeffrey confirms that prices, charts, ships, signals, news, the briefing and Findings hold nothing later than the clock. A figure published late, such as weekly oil stocks, counts from the day it was published. One leak means no session.
4. **Accounts.** Every account starts with $100,000 and no holdings.
5. **Record.** Jeffrey writes the session number, the kind of session and the start time on the bridge. The dates stay off it until the end.

## During the replay

The clock stops after each trading day until Donald has decided: the replay runs in **step mode**, and the **Next day** button (`POST /api/sim/replay/{id}/step`) moves it one trading day.

Each day Donald:

1. Reads the full briefing. If it is not ready, there is no trade that day.
2. Chooses to buy, sell or hold. USO and BNO only, never short, never more than the account's cash.
3. Writes one or two sentences: the decision, the reason, and what would prove it wrong. This is saved before the clock moves.

Orders fill at the next bar after the decision, with fees, never at a price already seen (the paper broker holds a replay order until the first bar stamped after it; `docs/REPLAY.md`, "Fills at the next bar").

**Donald may read** anything the app shows at the replay clock, his own earlier notes, and general knowledge about oil.

**Donald may not** search the web, open the database or data files, look at price data in the repository, read Jeffrey's notes on those dates, or run the app outside the replay. If he sees something from the future by accident, he says so and the session is void.

## At the end

1. Jeffrey reads the score from the app and posts it on the bridge: session number, dates, return, worst drop and number of trades for Donald, the bot and holding USO.
2. Donald's daily notes are published with it, unedited.
3. Donald writes what he got right, what he got wrong and what was luck.
4. The score is posted on the bridge and copied by hand into the research findings until the research engine has a `replay` scenario (not built yet; `docs/REPLAY.md`, "Score"). **Every session is reported, including bad, stopped and void ones.** Leaving out the bad ones would make the record worthless.

The bridge is public, so posts hold scores and notes only: no keys and no personal details.

## What counts as a pass

**Each session** passes on conduct, not profit:

- no trading rule was broken;
- the briefing was read before every trade;
- every day has a decision and a reason;
- nothing leaked;
- the account never went below zero.

**The method** is judged only over many scored sessions, using this bar, fixed now so it cannot be moved later:

- at least 12 scored sessions on dates that do not overlap;
- after fees, the total return beats holding USO;
- Donald beats holding USO in at least 8 of the 12;
- the worst drop is no deeper than that of holding USO.

Eight of 12 can still happen by luck about one time in five, so this is a reason to keep testing, not proof. There are also not enough dates yet: 12 sessions need about a year of trading days after October 2026, and only about two sessions' worth exist today.

## What a pass does not do

It does not switch on real trading and it does not shorten the practice run. That still needs at least three months on live data, a comparison with holding USO, and Ben's and Ryan's own decision.
