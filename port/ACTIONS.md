# Web action comparisons

Harness: `worker/dev/check_actions.py` (imports `check_pages.py`; throwaway Postgres `vtodo-actions-pg-*` with `--rm`, fixed clock, six people owner/member/viewer/outsider/agent/signed out, CSRF valid/missing/wrong/form-token, with/without `HX-Request` and page context from `HX-Current-URL`, compares status, every header including `HX-Trigger`, HTML via DOM, sessions and all tables). It currently holds **386 cases**.

Run from `vTodo-blood-web/`:
`python3 worker/dev/check_actions.py` (builds) or `python3 worker/dev/check_actions.py --no-build`.

## Addresses

| Address | State | Comparison |
|---|---|---|
| `/home/` | done | equal (6 cases: active roles redirect `/my-work/`, signed out redirects login; inactive covered below) |
| `/login/` | Antigen decision (T05) | old Django login HTML intentionally replaced per RULES/CONTRACT; existing `t05_login.blood` |
| `/login/logout/` | Antigen/T05 decision | POST+CSRF clears session and redirects `/login/`; compared (owner + signed out) with ALLOWED T05 cookie HttpOnly / Vary difference; no edits to T05 package |
| `/board/filter/` | done | equal (13 cases) |
| `/board/filter/add-tag/` | done | equal (11 cases) |
| `/board/filter/exclude-tag/` | done | equal (4 cases) |
| `/board/filters/save/` | done | equal (9 cases) |
| `/board/filters/<pk>/load/` | done | equal (7 cases) |
| `/board/filters/<pk>/delete/` | done | equal (7 cases) |
| `/board/lanes/<lane_key>/hide/` | done | equal (10 cases) |
| `/board/archive-done/` | done | equal (8 cases) |
| `/board/tasks/reorder/` | done | equal (13 cases; 204 text/html, invalid JSON/body 400, string ids ignored with index preserved like Django dict lookup) |
| `/board/tasks/create/` | done | equal (15 cases) |
| `/board/tasks/<pk>/update/` | done | equal except documented BUG #1/#12 differences (15 cases, ALLOWED logged) |
| `/board/tasks/<pk>/move/` | done | equal (24 cases: board/list/My work/Calendar, panel target, field lanes, recurrence spawn, invalid status, roles, CSRF) |
| `/board/tasks/<pk>/delete/` | done | equal (12 cases; PendingDeletion rows in Django collector order) |
| `/board/tasks/<pk>/workspace/` | done | equal (29 cases: refile/cross workspace, project/inbox, all responses, access errors) |
| `/board/tasks/<pk>/` | done | equal (10 cases) |
| `/board/tasks/<pk>/edit/` | done | equal (6 cases) |
| `/board/tasks/<pk>/panel/` | done | equal (12 cases) |
| `/board/tasks/panel/create/` (GET/POST) | done | equal; GET 9 cases re-verified after routing fix; POST 20 cases; BUG #4/#12 fixes ALLOWED |
| `/board/tasks/<pk>/panel/edit/` | done | equal (5 cases) |
| `/board/tasks/<pk>/panel/update/` | done | equal (25 cases); clearing due BUG #1 ALLOWED; rec overflow BUG #12 ALLOWED |
| `/board/tasks/<pk>/dependencies/` | done | equal (22 cases) |
| `/board/tasks/<pk>/comments/` | done | equal (16 cases, markdown/sanitizer + file id errors) |
| `/board/tasks/<pk>/comments/<comment_pk>/delete/` | done | equal (9 cases) |
| `/list/layout/` | done | equal (9 cases) |
| `/list/groups/toggle/` | done | equal (7 cases) |
| `/list/bulk/` | done | equal (27 cases: move/due/status/complete, triggers, cross workspace, roles) |
| `/list/move-workspace/` | done | equal (13 cases; zero-task message) |

## Inactive user (`is_active=0`)

Added test-only guarded route `/__test/t19/deactivate_member` (LOADER_TESTING + x-loader-token) and 5 cases in `check_actions.py` (`inactive-panel-get`, `inactive-board-post`, `inactive-board-page`, `inactive-home`, `inactive-comment-create`). All PASS: inactive member gets only login redirects and no data/writes; Django row restored by per-case reset.

## Known intentional differences (ALLOWED in harness and logged)

- BUG #1: clearing `due_date` clears `due_time` and records due_time history (Django leaves stale due_time and omits history row).
- BUG #4: invalid `due_date` on panel create returns 422 create form with form_error (Django 500s).
- BUG #12: `recurrence_days` > 32767 rejected (422 empty for update, create form error for panel create) instead of Postgres DataError 500.
- T05 logout: Worker `clear_session_cookie` sets `httponly` and omits `Vary: Cookie` on signed-out/active logout relative to Django LogoutView; T05 is another package; left as existing Antigen/T05 decision.
- Task create/spawned recurrence rows get UUID4-shaped `ical_uid` in the action layer (Django uuid4; t10 uses random hex).

## Verification status at shutdown

Targeted runs at latest code passed: all 26 inactive/home/panel-create-get/BUG cases (then logout allowance run 2/2). A full `--no-build` run was started at 07:40 and stopped at 07:52 (before deadline) after ~280 lines covering through `tw-*`; early failures in that log were the panel-create GET routing regression (fixed and re-verified) and the intentional BUG #1/#12 cases (now allowed). A complete 386-case rerun is still required (see `port/RESUME-actions.md`).

## Remaining from wider brief

- Complete full 386-case `check_actions.py` rerun and final `npm test`, `npm run prove`, `node dev/check_t03.mjs`, `python3 worker/dev/check_pages.py`.
- Concurrency/receipt retry/rights withdrawal/storage 503 tests.
- Browser interactions and screenshots (panel open/edit/close, drag lanes, bulk select/move, comments, dependencies, keyboard), console/CSP check, marker leak test over action answers.
