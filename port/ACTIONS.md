# Web action comparisons

Harness: `worker/dev/check_actions.py` (imports `check_pages.py`; throwaway Postgres `vtodo-actions-pg-*` with `--rm`, fixed clock, six people owner/member/viewer/outsider/agent/signed out, CSRF valid/missing/wrong/form-token, with/without `HX-Request` and page context from `HX-Current-URL`, compares status, every header including `HX-Trigger`, HTML via DOM, sessions and all tables). It holds **386 cases**.

Run from `vTodo-blood-web/`:
`python3 worker/dev/check_actions.py` (builds) or `python3 worker/dev/check_actions.py --no-build`.
Resilience + browser UI checks: `python3 worker/dev/check_actions.py --no-build --extra --ui`.

## Full comparison result

`386 cases, 386 passed, 0 failed` on commit `9ba0b0a` with `--no-build` (08:43 local). The only logged allowances are BUGS.md #1/#4/#12 below. Targeted re-runs after the logout route/cookie fix passed 6/6 logout cases, 26/26 panel-create-get/home/inactive/BUG cases and all 8 resilience/BROWSER UI checks.

## Addresses

| Address | State | Comparison |
|---|---|---|
| `/home/` | done | equal (6 cases: active roles redirect `/my-work/`, signed out login redirect) |
| `/login/` | Antigen (T05) | RULES/CONTRACT: website sign-in is Antigen; old Django login HTML intentionally replaced (`t05_login.blood`) |
| `/login/logout/` | done | equal (6 cases: owner, signed out, CSRF missing/wrong, GET/OPTIONS 405/vary; exact session cookie deletion + Vary Cookie + Allow) |
| `/board/filter/` | done | equal (13 cases) |
| `/board/filter/add-tag/` | done | equal (11 cases) |
| `/board/filter/exclude-tag/` | done | equal (4 cases) |
| `/board/filters/save/` | done | equal (9 cases) |
| `/board/filters/<pk>/load/` | done | equal (7 cases) |
| `/board/filters/<pk>/delete/` | done | equal (7 cases) |
| `/board/lanes/<lane_key>/hide/` | done | equal (10 cases) |
| `/board/archive-done/` | done | equal (8 cases) |
| `/board/tasks/reorder/` | done | equal (13 cases; 204 text/html, invalid JSON/body 400, string ids ignored with index preserved) |
| `/board/tasks/create/` | done | equal (15 cases) |
| `/board/tasks/<pk>/update/` | done | equal except documented BUG #1/#12 differences (15 cases) |
| `/board/tasks/<pk>/move/` | done | equal (24 cases) |
| `/board/tasks/<pk>/delete/` | done | equal (12 cases; PendingDeletion rows in Django collector order) |
| `/board/tasks/<pk>/workspace/` | done | equal (29 cases) |
| `/board/tasks/<pk>/` | done | equal (10 cases) |
| `/board/tasks/<pk>/edit/` | done | equal (6 cases) |
| `/board/tasks/<pk>/panel/` | done | equal (12 cases) |
| `/board/tasks/panel/create/` (GET/POST) | done | equal; GET 9 cases, POST 20 cases; BUG #4/#12 fixes ALLOWED |
| `/board/tasks/<pk>/panel/edit/` | done | equal (5 cases) |
| `/board/tasks/<pk>/panel/update/` | done | equal (25 cases); clearing due BUG #1 and rec overflow BUG #12 ALLOWED |
| `/board/tasks/<pk>/dependencies/` | done | equal (22 cases) |
| `/board/tasks/<pk>/comments/` | done | equal (16 cases) |
| `/board/tasks/<pk>/comments/<comment_pk>/delete/` | done | equal (9 cases) |
| `/list/layout/` | done | equal (9 cases) |
| `/list/groups/toggle/` | done | equal (7 cases) |
| `/list/bulk/` | done | equal (27 cases) |
| `/list/move-workspace/` | done | equal (13 cases) |

## Allowed differences (all in port/BUGS.md)

- BUG #1: clearing `due_date` clears `due_time` and records the due_time history row; Django leaves stale due_time and omits that activity row. (`task-update-member`, `pu-clear-due-bug1`)
- BUG #4: invalid `due_date` on panel create re-renders the create form at 422 with form_error; Django returns 500. (`pc-bad-due-bug4`)
- BUG #12: `recurrence_days` > 32767 rejected (422 empty for update, form error for panel create) instead of Postgres DataError 500. (`task-update-bad-rec`, `pu-bad-rec-bug12`, `pc-bad-rec-bug12`)

No other allowances remain: the earlier T05 logout cookie/Vary difference was fixed by implementing Django-exact logout handling in the t19 action route (user session row delete, expired `sessionid` cookie without HttpOnly, Vary Cookie, 405 Allow POST, OPTIONS).

## Resilience and browser checks (`--extra --ui`)

All PASS:
- Two people changing the same task at once (owner + member concurrent panel updates, both 200, serialized final title, valid activity/tables).
- Lost answer retried with the same request id (second POST returns byte-identical answer, no second task created).
- Rights withdrawn between page and click (member panel GET 200; role changed to viewer; POST 403 on both Django and Worker; task unchanged).
- Inactive person (`is_active=0`) gets only login redirects (panel GET/POST, /board/ POST/GET, /home/, comment create; 5 harness cases + extra check).
- 503 storage/object trouble path in `worker/worker.js` / t19 action fallback: status 503, `Retry-After: 30`, plain body, never 500 or login redirect.
- Playwright browser checks at 1366×768 light: open task panel, filter menu, display menu; no console/page errors; screenshots pixel-equal Django vs Worker for all three (panels/menus open and closed in each run).

## Review fixes (../vSuite-blood/reviews/2026-12-27.md)

- T1 (839040c): t20 worker boolean ok, reschedule body, single-encoded params, list task arrays; extra checks PASS. Real My work/Calendar/Projects/Workspaces templates remain NOT finished.
- T2 (d1561df): comment files finish in Worker via t14_handle_task_attachments then comment_after_files attach/cleanup; existing-attachment 3 cases PASS; fake-vUpload new-file test open.
- T5 web part (839040c): bulk list id query is one ordered SQL query; other loops open.
- T9 web part (839040c): activity owner patch writes NULL when creator gone; t09 actor/truncation open.
- T13 (839040c): t19_snapshot propagates storage errors instead of empty board.
- TEST_MODE (839040c): __test_* requires guarded test_mode flag; negative test open.

## Verification status

- Full `check_actions.py`: 386/386 PASS on `9ba0b0a`; after review fixes, targeted T1/comment-file/extra/UI/logout runs PASS; full 386 rerun still required.
- `check_pages.py`: ALL CHECKS PASSED on `cc2bd4d` (12 address×person, 17 public/static, 60 screenshot pairs, 296 leak checks). Allowed screenshot antialias: max channel delta <=2 in <=16 edge pixels between separate Chromium launches.
- `npm test`: PASS (9 checks); `node dev/check_t03.mjs`: PASS (281 checks, 0 failed) at 09:12. `npm run prove` not run after these slices; full 386-case rerun pending.
