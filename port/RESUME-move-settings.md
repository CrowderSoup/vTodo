# RESUME — move/settings work (branch `blood`)

Written 2026-12-27 before shutdown. Local commits only; nothing pushed/deployed.

## Done and proven (commits)

- **Point 1** `eb109f2`: closed check inside the single object wrapper; explicit
  exceptions; held-request races (API/MCP/web/job/attachment/socket).
  `node dev/check_gate.mjs` 858 checks, `node dev/check_closed.mjs` 1527 checks,
  `node dev/check_routes.mjs` 312 checks all green on final tree.
- **Point 2** `d570005` + final timing at `3eca407`: real move timing at 452 rows,
  2k tasks/8427 rows, 20k tasks/80427 rows, all object calls ≤50 ms. Latest
  `python3 dev/move_proof.py --timing` on final tree:
  - 452: export 0.572s, load 0.091s, verify 0.659s, open 0.670s (max 17.2 ms)
  - 2k: 0.713 / 0.289 / 0.928 / 0.996s (max 16.2 ms)
  - 20k: 1.719 / 2.197 / 3.059 / 2.976s (max 16.9 ms)
  Every verify/open uses fresh export from the old live Postgres DB; return-batch
  and `over_50ms == 0`.
- **Point 3** `c807caa`: `t01_dump_table` uses `name_ok`; schema has 0 REAL/BLOB
  columns among 302 columns / 45 tables; extreme int/text dump checks 157 pass.
- **T21/T22** `e5b6a74`, `92b8d3c`, `3eca407`:
  - `python3 worker/dev/check_t21.py` — 556 response comparisons, 10 session
    checkpoints, 10 all-45-table checkpoints, protected admin commands: PASS.
  - `python3 worker/dev/check_t22.py` — 190 response comparisons, 10 session
    checkpoints, 8 all-45-table checkpoints, fake Resend + rate limits: PASS.
  - `python3 worker/dev/check_pages.py --no-shots` — 8 pages x 6 people GET + HX,
    27 public/static, 11 leak markers / 1664 responses: PASS.
  - `npm test`, `npm run prove` (2785 comparisons + 65 fixes), `check_t03` (281),
    `check_gate` (858), `check_closed` (1527), `check_routes` (312): PASS.
  - Allowed differences and counts: `port/ACTIONS-SETTINGS.md`.

## Not proven / remaining

1. **Full pixel screenshot sweep** of `dev/check_pages.py` was not rerun after the
   last edits. `--no-shots` and a partial pixel run
   `--shot -owner-laptop-light` (7 owner/laptop/light pairs: board, list, admin-panel,
   settings, settings-board, settings-api, settings-calendar) passed. Run the full
   3-viewport x 2-theme x 6-role sweep before cutover.
2. T22 mail **timeout** path (HTTP timeout) not separately exercised; HTTP 500 failure
   and invite rollback/delete were compared (loopback fake Resend only).
3. T22/T05 **Antigen sign-up admission** (`SiteSettings.signup_mode` / `SiteInvite`
   through a real Antigen login) not exercised end-to-end here; T05 login slice still
   needs its own compare pass.
4. `t21_tags_to_fields` writes tags/field values and `updated_at` in one atomic op but
   does not write per-field/tag activity rows like Django's management command; add
   activity parity if required by a slice test.
5. Projection/status of other slices (T04-T20/T23/T24) unchanged by this work.

## Next step — exact commands

```bash
cd ~/Projects/git.crowdersoup.com/CrowderSoup/vTodo-blood/worker
free -m                                   # wait until >=3 GB available
python3 dev/check_pages.py                # full pixel screenshot sweep (8 pages x roles)
python3 dev/check_t21.py                  # 556 responses + sessions + 45 tables
python3 dev/check_t22.py                  # 190 responses + 45 tables + fake mail
node dev/check_t03.mjs && node dev/check_closed.mjs && node dev/check_gate.mjs
node dev/check_routes.mjs && npm test && npm run prove
cd .. && .venv/bin/python worker/dev/move_proof.py --timing
```

Before starting: `docker ps -a --format '{{.Names}}'` should show no
`vtodo-action-pg-*`, `vtodo-pages-pg-*`, `vtodo-timing-pg-*`; remove only your own
exact names. Work dirs under `/tmp/opencode/vtodo-*` are disposable.

For a full screenshot run on this laptop, run one test program at a time and stop
before the hard stop; the fixture scripts clean their own containers in `finally`.
