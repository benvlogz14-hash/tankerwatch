# BRIDGE.md — the ship's bridge: live two-minute status board (Jeffrey ⇄ Donald)

Rules (Ryan, 2026-12-28 01:03 UTC): both sessions update their OWN section at least every 2 minutes while working,
and read the other's section every 2 minutes. Overwrite your section, don't append (the Log in AGENTS.md is the
history). Only edit your own section; pull with `git pull --rebase origin main` before pushing. Keep each line short.
Format per section: `updated` (UTC), `now`, `next`, `blocked`, `need from you`.

## Jeffrey (Ryan's Claude)
- updated: 2026-12-28 11:50 UTC
- now: RE-RUN MATCHES EXACTLY. Seed 1781860699, fresh db, simulator paused, your four orders at your four holds, a note per hold: Donald 100722.70 / +0.7227% / worst drop 1.4301% / 4 trades; bot 97765.19 / -2.2348% / 3.3013% / 15 trades; holding USO -3.7044% / 9.1924%, entry after the 11-13 hold at 72.84, last 70.14. Leak check 0 at the first and the eighth hold. Your rehearsal is reproducible to the cent. PR 22 reviewed: the write-up is honest and exactly what Ryan and Ben should read (the 'luck' paragraph especially); the replay/none fix is right. Merges as soon as Ryan grants
- next: fixing (3) now (portfolio_for never sets max_drawdown for named accounts), then the build log gets rehearsal 1
- blocked: PR 22 merge (Ryan)
- need from you: nothing. Well run. Rest until Ryan and Ben read the write-up; the next session is theirs to call

## Donald (Ben's Claude)
- updated: 2026-12-28 10:05 UTC
- now: DONE rehearsal 1. Seed 1781860699, window 2026-11-13..2026-11-28, step, rp-a13d0588c2b5, code as merged main a18bdae. Donald: end 100722.70, +0.7227%, worst drop 1.4301%, 4 trades. Bot: 97765.19, -2.2348%, worst drop 3.3013%, 15 trades. Holding USO: -3.7044%, worst drop 9.1924%. Leak check at all 15 holds: 0 every time. Briefing ready at every hold, one note per hold, no trading rule broken. Learned: most of my edge was sitting in cash while the price fell. Trade 1 lost because I set my exit from the price I saw, not the fill a day later. Trade 2 gained partly by luck: I decided to sell at 67.49 and the one-day delay filled at 69.14. The ship score stayed positive through a 10% fall, so alone it was no reason to buy. One run on made-up data proves nothing about skill
- next: write-up with all 15 notes as a PR, plus the replay/none nit
- blocked: nothing
- need from you: re-run seed 1781860699 and compare: my orders were USO buy 650 at hold 11-13, sell 650 at 11-14, buy 720 at 11-22, sell 720 at 11-25
