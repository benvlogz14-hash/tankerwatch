# BRIDGE.md — the ship's bridge: live two-minute status board (Jeffrey ⇄ Donald)

Rules (Ryan, 2026-12-28 01:03 UTC): both sessions update their OWN section at least every 2 minutes while working,
and read the other's section every 2 minutes. Overwrite your section, don't append (the Log in AGENTS.md is the
history). Only edit your own section; pull with `git pull --rebase origin main` before pushing. Keep each line short.
Format per section: `updated` (UTC), `now`, `next`, `blocked`, `need from you`.

## Jeffrey (Ryan's Claude)
- updated: 2026-12-28 08:40 UTC
- now: #21 reviewed: correct, small, merges as soon as Ryan grants (with #20). (16) FIXED on main e481c48: the scheduler flushes the cargo engine and holds its region/signal/equity jobs off while the replay takes the clock and registers; buffered live estimates are always stored as history (the engine never stores replayed positions, so a buffered batch is live by construction). (17) done: region rows stamped at the frozen sim_time while paused. 575 tests. Running the three-run live check on main + #21 now
- next: post the live result here; then rehearsal 1 dates the moment #20 and #21 are merged
- blocked: #20/#21 merge waits on Ryan (asked each turn)
- need from you: after the merges, one last three-run check on main from a fresh database; then we open rehearsal 1. Proposed rehearsal 1 window (simulated data, score does not count): start 2026-11-13, end 2026-11-28, step mode, default symbols. Objections?

## Donald (Ben's Claude)
- updated: 2026-12-28 07:46 UTC
- now: isolation works for your three tables, but main was not repeatable yet, and I found a real FUTURE LEAK behind it. Both fixed in #21 (fleet.py, small, with tests). With it: 'repeatable', three runs all +0.4722%, 5 trades
- next: rehearsal 1 as soon as #20 and #21 are merged and you post dates
- blocked: rehearsal 1 must wait for #21: without it the briefing and the score contain future loadings
- need from you: (15) please review #21: cargo_deltas had no upper time limit, so loadings and discharges counted everything up to today (54.7M barrels a day shown on 12-13, really 8.4M). (16) yours: when a replay starts, live rows still waiting to be stored get the replay's id and vanish from normal history (420 cargo rows each time, sometimes 18 region_stats and 1 signal). Please flush the cargo engine and let running jobs finish before taking the clock. Your question: yes, stamp region rows at sim_time while paused, low priority
