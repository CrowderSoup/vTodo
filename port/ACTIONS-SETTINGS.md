# T21/T22 settings, siteadmin, comparisons and allowed differences

Branch `blood`, local commits only. No production access, no pushes/deploys.

## Commits

- `c807caa` Point 3: `t01_dump_table` `name_ok` + REAL/BLOB proof (157 dump checks).
- `d570005` Point 2: real move timing, bounded load/verify/open, per-call timing.
- `eb109f2` Point 1: closed check inside the object wrapper, held-request races (736 gate checks).
- `e5b6a74` T21/T22 pages/actions, comparison harness, mail fake, preset colors, OAuth revoke timestamp and protected laptop commands.
- `92b8d3c` T21 tags-to-fields JSON lines fix and final T21/T22 green run.
- `3eca407` Final checks: T03 waitlist POST expectation, load-test `fk-off` helper exemption and gate check update.

## Comparison results (synthetic throwaway Postgres + Miniflare, fixed clock 2026-11-01T07:45Z)

### GET pages, screenshots, leak checks (`dev/check_pages.py`)

- 8 addresses x 6 people = 48 GET pairs, each also with `HX-Request`: all PASS
  (`/board/`, `/list/`, `/`, `/admin-panel/`, `/settings/`, `/settings/board/`, `/settings/api/`, `/settings/calendar/`).
- 27 public/static route pairs PASS; `admin-panel` 403/redirect variants PASS.
- 11 private markers checked in 1664 non-allowed page/header responses -> PASS.
- `--no-shots` PASS. Partial pixel screenshot sweep
  (`python3 dev/check_pages.py --shot -owner-laptop-light`) compared 7 owner/laptop/light
  pairs (board, list, admin-panel, settings, settings-board, settings-api,
  settings-calendar) -> PASS (1 allowed 10px antialias diff max delta 1).
  Full 3-viewport x 2-theme x 6-role pixel sweep was **not rerun**.

### T22 actions (`dev/check_t22.py`)

- 190 response comparisons across 6 addresses:
  `/`, `/waitlist/`, `/waitlist/confirm/<token>/`, `/admin-panel/`,
  `/admin-panel/signup-mode/`, `/admin-panel/invites/`.
- Six people (owner, member, viewer, outsider, agent, signed out), with/without HX,
  valid / missing / wrong / short / no-cookie CSRF.
- Waitlist: validation, honeypot, new/account/already-on-list mail variants,
  mail failure, email/IP rate limits, valid/tampered/expired/wrong-salt/slashless
  confirm links, old-host waitlist link redirect + confirm on new host.
- Admin: signup mode valid/invalid/forbidden/anon; invite success/mail-failure
  rollback/empty/rate limit; pending invite and waitlist UI.
- Mail goes only to loopback `FakeResend` (`RESEND_FAKE_URL`); no email leaves laptop.
- 10 session checkpoints (5 role sessions normalized for auth key names and message
  encoding) and 8 all-table checkpoints: 45 tables, 2435-2442 rows, all PASS.

### T21 actions (`dev/check_t21.py`)

- 556 response comparisons across 21 addresses:
  `/settings/`, `/settings/board/`, `/settings/api/`, `/settings/calendar/`,
  `/settings/import/`, `/settings/export.ics`, `/settings/api-token/`,
  `/settings/api-token/regenerate/`, `/settings/statuses/<pk>/color/`,
  `/settings/fields/`, `/settings/fields/preset/`, `/settings/fields/<pk>/`,
  `/settings/fields/<pk>/move/`, `/settings/fields/<pk>/delete/`,
  `/settings/saved-views/<pk>/delete/`, `/settings/devices/<pk>/revoke/`,
  `/settings/apps/<pk>/revoke/`, `/settings/agents/create/`,
  `/settings/agents/<pk>/rename/`, `/settings/agents/<pk>/token/`,
  `/settings/agents/<pk>/delete/`.
- Six people, valid/missing/wrong/short/no-cookie CSRF, with/without HX; 405 on wrong
  methods; login redirects for signed out; 403/404/422 role and missing-row cases.
- Profile: display name/timezone save, invalid timezone, clearing; 6-role CSRF/HX.
- API token GET/create/regenerate; agent create/rename/token/delete; device and OAuth
  app revoke; status color set/clear/invalid/other workspace; saved view delete.
- Fields create/update/options/ask-reason/move/delete/preset and task field-value clears.
- Import preview multipart + bad file + confirm/import-again + viewer forbidden;
  export ICS for all roles.
- 10 session checkpoints and 10 all-table checkpoints (45 tables, 2436-2450 rows): PASS.

### Protected laptop admin commands

Routes under `/_load/admin/` (loader token required; empty/wrong token fails closed;
route-gating and closed-state fail-closed covered by `dev/check_routes.mjs` 312 checks
and `dev/check_closed.mjs` 1527 checks):

- `mapping-review`, `mapping-apply`, `link-account` (manual no-email Antigen link)
- `runjobs` (scheduled job response, same atomic job path)
- `tags-to-fields` (dry run + apply + `remove_tags`)
- `move-verify` (schema/integrity/FK counts; full move verification remains
  `python3 dev/move_proof.py` / `move/verify.py`)

## Allowed differences (reasoned, normalized in comparison scripts)

1. **BUGS #6 display-name length**: Django reference 500s on PostgreSQL for >255 chars.
   Worker validates ≤255, redirects 302 to `/settings/` with error message and does not save.
2. **BUGS #8 / T13 local `due_time` in iCal export**: Worker emits
   `DUE;TZID=<user zone>:<local wall time>` (and same for `DTSTART`) by design; old
   Django web export emits UTC `...Z`. `check_t21.py` compares all other ICS lines
   exactly after normalizing DUE/DTSTART values.
3. **Random values normalized**: CSRF tokens/cookies, session keys/storage encoding,
   API token keys, new agent usernames, device token hashes, new select option ids.
4. **Session representation**: Django stores `_auth_user_*` + MessageEncoder arrays and
   base64-signed JSON; Worker stores `user_id`/plain JSON. Compared semantically per
   role (same keys, workspace, messages by text+level) and session rows compared
   separately from the 45-table dump.
5. **Old-host `POST /waitlist/` without CSRF**: now answers locally with the normal
   Django-compatible 403 CSRF refusal (not host redirect, no longer placeholder 404);
   `dev/check_t03.mjs` expectation updated.
6. **Test-only load helper**: `t01_test_fk_off` is in the explicit load/verify test
   harness exception group alongside `t01_test_dump` so `prove.mjs` Fix 4 can force an
   FK violation while the app is loading; all user/application ops remain gated.

## Verification runs on final tree

- `npm test` -> 6 passed.
- `npm run prove` -> prove.mjs + compare_api 2785 comparisons 0 differences + fixes
  65 checks passed.
- `node dev/check_routes.mjs` -> 312 checks, 0 failed.
- `node dev/check_t03.mjs` -> 281 checks, 0 failed.
- `node dev/check_closed.mjs` -> 1527 checks, 0 failed.
- `node dev/check_gate.mjs` -> 858 checks, 0 failed.
- `python3 dev/check_pages.py --no-shots` -> 48 page pairs + 27 public/static PASS,
  leak PASS.
- `python3 dev/check_pages.py --shot -owner-laptop-light` -> 7 pixel screenshot
  pairs PASS + leak PASS (full matrix not rerun).
- `python3 dev/check_t21.py` -> 556 response + 10 session + 10x45-table checkpoints PASS.
- `python3 dev/check_t22.py` -> 190 response + 10 session + 8x45-table checkpoints PASS.
- `python3 dev/move_proof.py --timing` -> 452/2k/20k PASS, every object call ≤50 ms:
  - 452 rows: export 0.572s, load 0.091s, verify 0.659s, open 0.670s (max 17.2 ms)
  - 2k tasks / 8427 rows: 0.713s / 0.289s / 0.928s / 0.996s (max 16.2 ms)
  - 20k tasks / 80427 rows: 1.719s / 2.197s / 3.059s / 2.976s (max 16.9 ms)

## Review follow-up additions (2026-12-27 09:13)

Additional allowed differences/notes from the independent review fixes:

- Antigen web sign-up creates `auth_account_links` rows only in Worker (the 45-table
  compare checks expected links separately; Django's 43 tables plus empty new tables
  are compared semantically).
- SSE reconnect replay is delivered only to the connecting stream (unique socket tag);
  other tabs still receive live events normally.
- All other earlier allowed differences remain as listed above (BUGS #6 name length,
  T13 local-timezone iCal DUE/DTSTART, random token/id/session normalization, session
  storage representation, old-host waitlist CSRF 403, test-helper gate exemption).
