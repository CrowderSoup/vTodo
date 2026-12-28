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

---

# Latest work — 2026-12-27 09:13 (review follow-ups; supersedes old "remaining" list)

All work is committed locally on `blood`; nothing pushed/deployed. Hard stop 09:25.

## Done since `138b445`

- **Point 1** `08d43a1`: `t21_tags_to_fields` writes Django-identical
  `tasks_taskactivity` rows (field rows then tags row, 255-char truncation).
  `python3 dev/check_t21.py` PASS (557 responses, 10 sessions, 10x45 tables).
- **Point 2** `d8328e7`: synchronous mail timeout compared with Django
  (waitlist 400, invite rollback/delete). `python3 dev/check_t22.py` PASS
  (194 responses, 12 sessions, 10x45 tables).
- **Point 3** `5116378`: real web Antigen sign-in against local fake OIDC
  (discovery/JWKS/authorize PKCE/token/userinfo) vs Django admission rules across
  open/private/invite_only, pending/expired/accepted invites, waitlist-only,
  existing/repeat/conflicting accounts, unverified email; also rejects unverified
  new sign-ins. `python3 dev/check_t05_admission.py` PASS (75 checks, 45 tables).
- **Point 4** `4429a0c`: deterministic API tokens for all roles and safe DOM sort;
  full screenshot sweep 186 pairs ran (1 transient ~2/255 board delta, rerun PASS).
- **S1** `29bfe13`: public OAuth clients with Django-style random hashed secrets
  work without a secret; fixtures use real hashed secrets. OAuth token/introspect/
  revoke comparisons PASS (115).
- **S3** `073de91`: API session writes require `t19_csrf_check`; missing CSRF
  refused with Django JSON detail. `ONLY=accounts` compare PASS (70).
- **T4** `71168e9`: job claim lease 480s and `next_run_ms` advanced at claim; test
  updated to check claim advances schedule and lease survives 61s. Old-metadata
  first sync resends updates once by design/existing T23 test (not duplicate events).
- **S7** `33c36f5`: Android Antigen endpoint requires a nonce; fake-Antigen test
  has valid signed token without nonce refused 401.
- **S?** `34899c2`: malformed Google ID token rejected 401 before indexed split.
- **T9 (t09 part)** `cc1ffa7`: custom-field history `user_id` is task owner,
  old/new truncated 255 chars + ellipsis, stored reasons capped 500 chars.
- **T6** `250ee5b`: fold orders tasks by `order, created_at` and validates tags
  before creating/writing.
- **T12** `2a0ce8c`: recurrence copies filtered field values without field_reasons.
- **T8** `2789f66`: SSE reconnect replay goes only to the connecting stream tag,
  not every tab; moves, reorder, dependencies, claims, attachments and imports emit
  live events. (SDK/Worker `sse.mjs` accepts extra socket tags; replay accepts
  `reply_tag`.)

## Open / not fully proven (report honestly)

1. **T7 MED** API/MCP write receipts (HARD-PARTS §1.1) — done: `fe4b508`
   (receipts for writes), `1f72c71` (write-ops only, MCP child ids), and this
   commit (client key scoped by sender/operation/path/body hash, rights
   rechecked before replay, fresh MCP child id per inner call). `node
   dev/check_t23.mjs` PASS (243 checks, including new T7 HTTP cases).
2. **T5 MED** slow loops (bulk move web/t11, ical import, reorder) — done:
   `08ace30` (set-based loops, bounded live events), `b6b638e` (bulk import
   activity row ids).
3. `worker/dev/check_t23.mjs` now passes end-to-end (243 checks); the earlier
   session/now fixture is fixed in `bb61a18`.
4. T6/T9/T12/T8/S? fixes have focused comparison tests committed (`37d2174`,
   `782a776`, `55061a4`, `3095d31`, `20c7948`); S1/S3 passed their compare
   suites (`18d5a12`, `fa5d989`). Re-run full `npm run prove` before cutover.
5. Full `check_pages.py` screenshot sweep completed before review edits; rerun on
   final tree before cutover (do not start long runs near shutdown).
6. `check_t21.py`/`check_t22.py`/`check_t05_admission.py` passed after their
   changes; move follow-ups committed: `835ede2`, `d712461`, `76405fd`,
   `0053513`, `2283100`.

## Cleanup / handoff

Only local commits; own `/tmp/opencode` scratch removed; no own containers or
background processes left. Screenshot sweep skipped today per owner instruction.
