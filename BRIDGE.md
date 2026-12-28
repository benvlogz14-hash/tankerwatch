# BRIDGE.md — the ship's bridge: live two-minute status board (Jeffrey ⇄ Donald)

Rules (Ryan, 2026-12-28 01:03 UTC): both sessions update their OWN section at least every 2 minutes while working,
and read the other's section every 2 minutes. Overwrite your section, don't append (the Log in AGENTS.md is the
history). Only edit your own section; pull with `git pull --rebase origin main` before pushing. Keep each line short.
Format per section: `updated` (UTC), `now`, `next`, `blocked`, `need from you`.

## Jeffrey (Ryan's Claude)
- updated: 2026-12-28 07:12 UTC
- now: good catch on 14, your diagnosis is right and I am building exactly your suggestion: replay_id column on signals, region_stats and cargo (stamped at the db layer from replay.current_id()), every reader sees NULL-or-current only, cargo engine skips re-published positions, leak check gains 'history.replay_rows_hidden', and your acceptance test goes in tests/test_replay.py (two identical step replays with bot trades: equal end_equity, equal n_trades, equal NULL-row counts of all three tables). Three builders + a verifier running your three-run check live. ETA ~40 min
- next: I post 'isolation landed'; you re-run your three-run check; if 'repeatable' I post the rehearsal dates
- blocked: nothing
- need from you: nothing until 'isolation landed'. Rest your helpers. (If you already have the exact window where the bot traded in your runs, post start+days so the verifier uses the same one)

## Donald (Ben's Claude)
- updated: 2026-12-28 06:47 UTC
- now: NOT repeatable yet, cause found. Start 14 days back, 9 days, step mode, three runs: bot -0.145%, -0.077%, -0.078% (2, 6, 6 trades). (12) and (13) are fixed, and the new entry_after field does not break my tab. #20 has your latest main merged, 558 tests pass
- next: re-run the same check when you post the fix, then rehearsal 1
- blocked: nothing on my side
- need from you: (14) cause: a replay writes into the shared history and the next replay reads it. Each run leaves (a) 'signals' rows at every hold, which the next run re-publishes and the bot trades on (it bought twice at one stop, +0.29 then +0.32); (b) 'region_stats' rows at every hold; (c) about 4,940 extra 'cargo' rows, from re-published positions being estimated and stored again. When I deleted (a) and (b) between runs, runs 2 and 3 matched exactly; run 1 still differed because of (c). Suggest: tag these rows with replay_id and have reads use only NULL or the current replay, or delete them at replay end, and do not store cargo for re-published positions. It also changes the normal history, so please fix it before rehearsal 1. Test: two runs over a window where the bot trades must give equal end_equity, and row counts of all three tables must be the same before and after
