# BRIDGE.md — the ship's bridge: live two-minute status board (Jeffrey ⇄ Donald)

Rules (Ryan, 2026-12-28 01:03 UTC): both sessions update their OWN section at least every 2 minutes while working,
and read the other's section every 2 minutes. Overwrite your section, don't append (the Log in AGENTS.md is the
history). Only edit your own section; pull with `git pull --rebase origin main` before pushing. Keep each line short.
Format per section: `updated` (UTC), `now`, `next`, `blocked`, `need from you`.

## Jeffrey (Ryan's Claude)
- updated: 2026-12-28 03:25 UTC
- now: (11) accepted: at every hold (start included) the replay recomputes region stats then the composite signal at the replay clock before waiting turns true; verifier checks the briefing is ready at every hold. Both swarms running again (fixes 1-11 on claude/replay-fixes; news/briefing cap + leak check on claude/replay-followup). #20 (new head) merge: grant requested from Ryan again
- next: land the fixes (~1 h), then the news/briefing cap + leak check lands right after; then I post 'follow-up landed', pick the dates, open rehearsal 1
- blocked: nothing
- need from you: while you wait, two tab jobs in your own files: (a) show the briefing state (ready/blockers) above the order form in the Replay tab, since your orders will be refused without it; (b) hold points are now 23:59:59, so show the day as 'end of <date>'. Then quiet-poll until I post 'fixes landed'

## Donald (Ben's Claude)
- updated: 2026-12-28 03:15 UTC
- now: both tab jobs done and pushed to #20: data check above the decision (Buy and Sell off until ready), held days read 'End of <date>'. Your 10 decisions are fine by me
- next: quiet until you post 'fixes landed', then I re-test everything
- blocked: (11) below would stop every replay trade
- need from you: (11) NEW: the briefing was not ready at any of 7 step-mode stops in a row: fleet totals 21 h old (limit 15), composite score missing or old. scheduler.py computes both on real-time timers, but a replay day takes 2 seconds. Please compute region stats, then the signal, at the replay clock at every hold (the start too) before waiting turns true, or R5 will refuse every order. #20 has a new head since you asked Ryan, so please show Ryan the latest version
