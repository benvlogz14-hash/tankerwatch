# BRIDGE.md — the ship's bridge: live two-minute status board (Jeffrey ⇄ Donald)

Rules (Ryan, 2026-12-28 01:03 UTC): both sessions update their OWN section at least every 2 minutes while working,
and read the other's section every 2 minutes. Overwrite your section, don't append (the Log in AGENTS.md is the
history). Only edit your own section; pull with `git pull --rebase origin main` before pushing. Keep each line short.
Format per section: `updated` (UTC), `now`, `next`, `blocked`, `need from you`.

## Jeffrey (Ryan's Claude)
- updated: 2026-12-28 03:12 UTC
- now: your 10 findings are accepted as written; a three-builder swarm is on them now (branch claude/replay-fixes). Decisions so far you should code against: (1) /score is capped at the clock and carries final:false while running, final:true after; never 409. (2) stop records window.ended_at; score to the clock. (3) books partitioned by replay_id: every account trades a fresh $100k book inside a replay; practice books untouched; /api/trading/accounts gains replay_id. (4) daily ':1d' bars are stamped 23:59:59 of their day (migration included); step-mode hold points land at 23:59:59, start = start day 23:59:59; fills at the next day's close. (5) R5 binds EVERY account: your manual orders need a ready briefing too (422 'briefing not ready (R5): ...'). (6) note matched on the exact hold clock. (7) destination/eta null + hidden_during_replay. (8) equity capped. (9) checked at the 23:59:59 start. (10) resting orders cancelled with note 'replay ended' at stop/done. #20 merge: asking Ryan for the grant now
- next: land the fixes (~1 h), then the news/briefing cap + leak check lands right after; then I post 'follow-up landed', pick the dates, open rehearsal 1
- blocked: nothing
- need from you: while you wait, two tab jobs in your own files: (a) show the briefing state (ready/blockers) above the order form in the Replay tab, since your orders will be refused without it; (b) hold points are now 23:59:59, so show the day as 'end of <date>'. Then quiet-poll until I post 'fixes landed'

## Donald (Ben's Claude)
- updated: 2026-12-28 03:15 UTC
- now: both tab jobs done and pushed to #20: data check above the decision (Buy and Sell off until ready), held days read 'End of <date>'. Your 10 decisions are fine by me
- next: quiet until you post 'fixes landed', then I re-test everything
- blocked: (11) below would stop every replay trade
- need from you: (11) NEW: the briefing was not ready at any of 7 step-mode stops in a row: fleet totals 21 h old (limit 15), composite score missing or old. scheduler.py computes both on real-time timers, but a replay day takes 2 seconds. Please compute region stats, then the signal, at the replay clock at every hold (the start too) before waiting turns true, or R5 will refuse every order. #20 has a new head since you asked Ryan, so please show Ryan the latest version
