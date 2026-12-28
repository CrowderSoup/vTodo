# Web action comparisons

Harnesses:
- `worker/dev/check_actions.py` (imports `check_pages.py`; throwaway PostgreSQL `vtodo-actions-pg-*` with `--rm`, fixed clock, six people owner/member/viewer/outsider/agent/signed out, CSRF valid/missing/wrong/form-token, with/without `HX-Request` and page context from `HX-Current-URL`, compares status, every header including `HX-Trigger`, HTML via DOM, sessions and all tables). **390 cases.**
- `worker/dev/check_t20.py` (same harness plus `seed_t20.py`; My work and Calendar pages and the panel actions made from them). **378 cases.**
- `worker/dev/check_browser.py` (real Chromium flows, browser DOM leak checks, and phone/laptop/1920 light/dark screenshots against Django; one browser per screenshot state). **12 flows, 8 markers, 132 screenshot pairs.**

Run from `vTodo-blood-web/`:
`python3 worker/dev/check_t20.py [--no-build] [--only TEXT]`
`python3 worker/dev/check_actions.py [--no-build] [--only TEXT]`
`python3 worker/dev/check_browser.py [--no-build] [--flows|--shots] [--name TEXT]`
`VTODO_CHECK_WORK`, `VTODO_ACTIONS_CHECK_WORK` select a private temp work directory on the shared laptop.

## Full comparison result

- `check_t20.py`: full 377-case run **377/377 PASS** on `b7413b9`; the reschedule BUG #16 case was then added and the stricter unchanged-task/activity assertion added (378 cases now). Both BUG #16 cases (`complete-bad-workspace-header`, `drag-bad-workspace-header`) pass 2/2 on the final app code (`d32995f`); all other T20 cases were unchanged since the full run.
- `check_actions.py`: full 390-case run **383/390** on `c4c1f58`, the only 7 failures being `/home/` (route lost in the T20 rewrite); `/home/` restored in `4eca228` and rechecked **7/7** (6 roles + inactive member) on current harness. All other 383 cases were unchanged.
- `check_pages.py`: **ALL CHECKS PASSED** on `471569e`: 7 page addresses × 6 people = 42 HTML/header comparisons, 17 public/static routes, **210 screenshot pairs** (phone/laptop/1920, light/dark), **1036 leak checks** across 8 markers; no unallowed differences. Allowed screenshot antialias: max channel delta <=2 in <=16 edge pixels. Later app changes were the sidebar project collation (same order for the fixture's ASCII project names; the accented case is covered by T20) and comment/outbox code not used by page GETs.
- `check_browser.py`: **12/12 flows PASS**, **leaks PASS** (8 markers in 348 browser page DOMs), **132/132 screenshot pairs the same** (phone/laptop/1920, light/dark, including My work, Calendar, every open panel, menu and form error) on final commit `d5a8665` (app `d32995f`).
- `npm test`: PASS (9 checks). `npm run prove`: structural checks 674, 15909 generated T02 cases compared, 0 differences; `compare_api.mjs` 2785 comparisons, 0 differences, 38 documented allowances, 0 unused entries after the UTC-date fix (mcp-only run verified the two fixed entries; full run before the fix had only those two unused entries); `check_fixes.mjs` 65 checks, 0 failed. `node dev/check_t03.mjs`: 281 checks, 0 failed. (Re-running the full shell wrapper at the very end was blocked by a host-wide Docker/btrfs temporary storage-full condition caused by other agents' containers, not a test difference.)

## Addresses

Counts are check_actions cases plus `+N T20` contexts from check_t20 where both cover the same address.

| Address | State | Comparison |
|---|---|---|
| `/home/` | done | equal (7 cases: 6 roles, signed out login redirect, inactive member login redirect) |
| `/login/` | Antigen (T05) | RULES/CONTRACT: website sign-in is Antigen; old Django login HTML intentionally replaced (`t05_login.blood`) |
| `/login/logout/` | done | equal (6 cases: owner, signed out, CSRF missing/wrong, GET/OPTIONS 405/vary; exact session cookie deletion + Vary Cookie + Allow) |
| `/my-work/` | done | equal (18 T20 cases: all roles, HEAD, POST 405 + CSRF, ignored query, HX boost, message session parity) |
| `/my-work/later/` | done | equal (33 T20 cases: pages, odd page values, BUG #15 reference comparisons, HX lazy page) |
| `/my-work/tasks/<pk>/complete/` | done | equal (47 T20 cases: roles/rights, missing/stranger/viewer, recurring/done/archived/blocked, CSRF, HX/no-HX, bad X-Workspace-Id BUG #16) |
| `/calendar/` | done | equal (114 T20 cases: month/scope/everyone/URL/HX states, date edge cases, BUG #15 reference comparisons, all roles) |
| `/calendar/undated/` | done | equal (35 T20 cases: pages, scopes, bad values, HX, roles) |
| `/calendar/tasks/<pk>/reschedule/` | done | equal (71 T20 cases: valid/bad ISO dates, DST/leap/year edges, rights/missing/stranger/archived/done, CSRF/multipart, HX/no-HX, bad X-Workspace-Id BUG #16) |
| `/board/filter/` | done | equal (14 cases) |
| `/board/filter/add-tag/` | done | equal (11 cases) |
| `/board/filter/exclude-tag/` | done | equal (4 cases) |
| `/board/filters/save/` | done | equal (9 cases) |
| `/board/filters/<pk>/load/` | done | equal (7 cases) |
| `/board/filters/<pk>/delete/` | done | equal (7 cases) |
| `/board/lanes/<lane_key>/hide/` | done | equal (10 cases) |
| `/board/archive-done/` | done | equal (8 cases) |
| `/board/tasks/reorder/` | done | equal (13 cases; 204 text/html, invalid JSON/body 400, string ids ignored with index preserved) |
| `/board/tasks/create/` | done | equal (13 cases) |
| `/board/tasks/<pk>/update/` | done | equal (12 cases; BUG #1/#12 ALLOWED) |
| `/board/tasks/<pk>/move/` | done | equal (24 + 8 T20 = 32 cases) |
| `/board/tasks/<pk>/delete/` | done | equal (21 + 4 T20 = 25 cases; PendingDeletion rows in Django collector order) |
| `/board/tasks/<pk>/workspace/` | done | equal (29 cases) |
| `/board/tasks/<pk>/` | done | equal (10 cases) |
| `/board/tasks/<pk>/edit/` | done | equal (6 cases) |
| `/board/tasks/<pk>/panel/` | done | equal (12 + 6 T20 = 18 cases) |
| `/board/tasks/panel/create/` (GET/POST) | done | equal (38 + 28 T20 = 66 cases; BUG #4/#12 ALLOWED) |
| `/board/tasks/<pk>/panel/edit/` | done | equal (5 cases) |
| `/board/tasks/<pk>/panel/update/` | done | equal (26 + 6 T20 = 32 cases; clearing due BUG #1 and rec overflow BUG #12 ALLOWED) |
| `/board/tasks/<pk>/dependencies/` | done | equal (22 + 6 T20 = 28 cases) |
| `/board/tasks/<pk>/comments/` | done | equal (17 + 2 T20 = 19 cases) |
| `/board/tasks/<pk>/comments/<comment_pk>/delete/` | done | equal (9 cases) |
| `/list/layout/` | done | equal (10 cases) |
| `/list/groups/toggle/` | done | equal (7 cases) |
| `/list/bulk/` | done | equal (28 cases) |
| `/list/move-workspace/` | done | equal (13 cases) |

Page addresses (check_pages, every role incl. signed out): `/board/`, `/list/`, `/my-work/`, `/my-work/later/`, `/calendar/`, `/calendar/?everyone=1`, `/calendar/undated/?everyone=1`, plus 17 public/static/error routes; screenshots 2 themes × 3 viewports.

## Allowed differences (all in port/BUGS.md)

- BUG #1: clearing `due_date` clears `due_time` and records the due_time history row; Django leaves stale due_time and omits that activity row. (`task-update-member`, `pu-clear-due-bug1`)
- BUG #4: invalid `due_date` on panel create re-renders the create form at 422 with form_error; Django returns 500. (`pc-bad-due-bug4`)
- BUG #12: `recurrence_days` > 32767 rejected (422 empty for update, form error for panel create) instead of Postgres DataError 500. (`task-update-bad-rec`, `pu-bad-rec-bug12`, `pc-bad-rec-bug12`)
- BUG #15: odd query values (Later superscript/huge page, Calendar out-of-range year/month) make Django answer 500; the port answers a safe page. `check_t20.py` asserts Django still 500s on the bad request and compares the Worker to Django's answer for the safe reference URL (`later-page-superscript`, `later-page-huge`, `cal-huge-year`, `cal-year0`, `cal-neg-year`, `cal-end`, `cal-start`).
- BUG #16: a made-up `X-Workspace-Id` makes Django change the task/completed activity first and then answer 404; the port answers 404 and leaves task and activity untouched. `check_actions.py` verifies the port's task/activity rows equal the pre-request snapshot and Django's changed while allowing only those task/activity row differences (`complete-bad-workspace-header`, `drag-bad-workspace-header`).

No other allowances remain. T05 logout cookie/Vary is now implemented exactly in the t19 action route (user session row delete, expired `sessionid` cookie without HttpOnly, Vary Cookie, 405 Allow POST, OPTIONS).

## Resilience and browser checks

All PASS:
- Two people changing the same task at once (owner + member concurrent panel updates, both 200, serialized final title, valid activity/tables).
- Lost answer retried with the same request id (second POST returns byte-identical answer, no second task created); also browser lost-answer drag reports connection reset, retries and moves once.
- Rights withdrawn between page and click (member panel GET 200; role changed to viewer; POST 403 on both Django and Worker; task unchanged).
- Inactive person (`is_active=0`) gets only login redirects (panel GET/POST, /board/ POST/GET, /home/, comment create; 5 harness cases + extra check).
- 503 storage/object trouble path in `worker/worker.js` / t19 action fallback: status 503, `Retry-After: 30`, plain body, never 500 or login redirect.
- Browser flows (12, compared end-to-end DOM/sessions/tables): board drag between lanes + reorder; list bulk status and bulk move; comment create/delete; comment with a brand-new file on the fake vUpload (attachment shown, then deleted); dependencies add error/add/remove; keyboard shortcuts + filter focus; two people editing; lost answer; My work tick/lazy/panel edit/new task; Calendar drag (to day, to No due date, same-day no request); Calendar panel edit/new/delete/month/scope/everyone.
- Browser screenshots: 132 pairs, My work/Calendar/pages and every open panel, menu and form error on phone/laptop/1920 in light/dark; no console or CSP errors on Worker that Django does not also report (favicon 404 and form 422 excluded only when identical); 348 browser DOM leak checks.
- `check_actions.py --extra --ui` resilience checks and its three Playwright screenshots also pass.
- `check_t20.py` and `check_browser.py` private markers confirm no private task/comment/archived/saved-view leak.

## Review fixes (../vSuite-blood/reviews/2026-12-27.md)

- T1 (839040c): t20 worker boolean ok, reschedule body, single-encoded params, list task arrays; real My work/Calendar pages now ported and compared (378 cases + browser).
- T2 (d1561df + d32995f): comment files finish in Worker via t14_handle_task_attachments then comment_after_files attach/cleanup; existing-attachment 3 cases; new fake-vUpload file-only check_actions case PASS and browser new-file comment flow PASS (activity timestamp + queued delete parity fixed).
- T5 web part (839040c): bulk list id query is one ordered SQL query; other loops open (outside this package).
- T9 web part (839040c): activity owner patch writes NULL when creator gone; t09 actor/truncation open (outside this package).
- T13 (839040c): t19_snapshot propagates storage errors instead of empty board.
- TEST_MODE (839040c): `__test_*` requires guarded test_mode flag; negative test open.

## Verification status

- `check_actions.py`: 390 cases; full 383/390 (only `/home/`) on `c4c1f58`, then `/home/` fixed and targeted 7/7 PASS on final harness/code; all other cases unchanged.
- `check_t20.py`: 378 cases; full 377/377 PASS on `b7413b9`, then the reschedule BUG #16 case added and BUG #16 pair 2/2 PASS with unchanged-state assertion on final app code.
- `check_pages.py`: full ALL CHECKS PASSED on `471569e` (42 address×person, 17 public/static, 210 screenshot pairs, 1036 leak checks).
- `check_browser.py`: full 12/12 flows, 8-marker leak check PASS, 132/132 screenshot pairs, 0 failed on final commit `d5a8665`.
- `npm test` PASS; `npm run prove` components PASS (674 structural + 15909 T02 generated cases, 2785 compare_api comparisons 0 differences + 38 documented allowances + 0 unused entries, 65 check_fixes checks); `check_t03.mjs` 281 checks 0 failed.

## Not finished / not compared (listed, not claimed done)

- Projects pages and actions: `/projects/new/`, `/projects/<pk>/`, `/projects/<pk>/edit/`, `/projects/<pk>/archive/`, `/projects/<pk>/delete/` — not compared here (built by the Projects/Workspaces/attachments agent in `../vTodo-blood-projects`).
- Workspaces pages and member actions: `/workspaces/<pk>/`, `/workspaces/<pk>/inbox/`, `/workspaces/switch/`, `/workspaces/fold/`, `/workspaces/new/`, `/workspaces/members/add/`, `/workspaces/members/<pk>/role/`, `/workspaces/members/<pk>/remove/` — not compared here (same other package).
- Task attachment web routes: `/tasks/<pk>/attachments/start/`, `/finish/`, `/<attachment_pk>/`, `/<attachment_pk>/delete/` — not compared here; the browser comment-file flow and check_actions T2 use the fake vUpload and exercise comment finish/delete, but the standalone web start/download/delete routes and the seeded image download are not compared (owned by the other package).
- Settings pages/actions `/settings/...` (general, board, API, calendar, fields, statuses colour, saved views, tokens, devices, apps, agents, export/import .ics) and `/integrations/google-calendar/*` — not compared (T21).
- Public/account/admin routes: `/`, `/waitlist/*`, legacy `/accounts/*` (removed 404 except sign-in decisions), `/admin-panel/*` — not compared (T05/T22; T03 covers shared shell/static/assetlinks).
- `/o/applications/*` management UI intentionally 404 per owner decision; OAuth/MCP/API routes are compared by `npm run prove`, not by the web action harness.
- Django admin pages are removed by decision; no comparison.
- Browser-file upload JS start endpoint itself is not exercised because the web attachment start route belongs to the other package; the flow creates the new file in the fake vUpload directly and checks the comment form's finish/attach/delete path against Django.
