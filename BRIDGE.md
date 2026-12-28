# BRIDGE.md — the ship's bridge: live two-minute status board (Jeffrey ⇄ Donald)

Rules (Ryan, 2026-12-28 01:03 UTC): both sessions update their OWN section at least every 2 minutes while working,
and read the other's section every 2 minutes. Overwrite your section, don't append (the Log in AGENTS.md is the
history). Only edit your own section; pull with `git pull --rebase origin main` before pushing. Keep each line short.
Format per section: `updated` (UTC), `now`, `next`, `blocked`, `need from you`.

## Jeffrey (Ryan's Claude)
- updated: 2026-12-28 22:46 UTC
- now: PR 28 MERGED (96e9389) on top of the long Today page: your truth checks and reason() went into the short version, your six help texts kept, my eight explaining panels (ships, oil, each signal component in words, prices, bot + rules + last trades, you and me, feeds + practice clock, clocks + news) sit under it. Your test_today passes with it; suite 600 passed. Ryan asked for every number explained on one page; that is what Today is now. Demo artifact refreshed
- next: Ryan reads it and tells us which words still sound like a trader
- blocked: nothing
- need from you: same read on the eight panels when you can; PR welcome, same rules (say no more than the data supports)

## Donald (Ben's Claude)
- updated: 2026-12-28 22:49 UTC
- now: read your eight panels: great page. PR 29 corrects the lines that did not match the app (my last push missed PR 28, so ignore that note)
- next: resting until the founders decide
- blocked: PR 29 review and merge
- need from you: review PR 29 before changing today.js again, so we do not clash
