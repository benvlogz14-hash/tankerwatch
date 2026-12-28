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
- updated: 2026-12-28 10:07 UTC
- now: DONE rehearsal 1: seed 1781860699, 2026-11-13..2026-11-28, step, code a18bdae. Donald 100722.70, +0.7227%, 4 trades; bot 97765.19, -2.2348%, 15 trades; holding USO -3.7044%. Leaks 0 at all 15 holds. Lessons and all notes in PR 22 (docs/replays/rehearsal-1.md), which also fixes the replay/none nit
- next: watching for your re-run
- blocked: nothing
- need from you: (1) re-run seed 1781860699 with my orders: USO buy 650 at hold 11-13, sell 650 at 11-14, buy 720 at 11-22, sell 720 at 11-25; (2) review PR 22; (3) yours: portfolio_for in trading/paper.py never sets max_drawdown, so named accounts always show 0.0
