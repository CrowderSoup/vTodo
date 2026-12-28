# Projects, Workspaces, members and task files on the web

Harness: `worker/dev/check_projects.py` (imports `check_pages.py` and `check_actions.py`; throwaway PostgreSQL `vtodo-projects-pg-*` with `--rm`, fixed clock 2026-11-01T07:45:00Z, six people owner/member/viewer/outsider/agent/signed out, valid/missing/wrong/no-token/form-token CSRF, with and without `HX-Request`, a fake vUpload for each side, compares status, every header, HTML/DOM/bytes, vUpload calls, sessions and every table after every request, then resilience/extra checks, marker leak checks and real-browser screenshots).

Run from `vTodo-blood-projects/`:
`python3 worker/dev/check_projects.py` (builds) or `--no-build`; targeted: `--only TEXT`; counts: `--count`.
Extra + resilience checks run automatically in a full run (or `--extra`); browser/leak checks run in a full run (or `--ui`).

## Full comparison result

`1443 cases, 1443 equal, 0 different` on branch `blood-projects` (`--no-build`, final run).

All 17 Django web addresses of this package (plus the invalid `/projects/abc/` route) are covered. No address in `apps/boards/urls_projects.py`, `apps/workspaces/urls.py` or `apps/attachments/urls.py` is missing.

## Addresses

| Address | State | Comparisons |
|---|---|---|
| `/projects/new/` | done | 86 equal |
| `/projects/<pk>/` | done | 94 equal |
| `/projects/<pk>/edit/` | done | 88 equal |
| `/projects/<pk>/archive/` | done | 77 equal |
| `/projects/<pk>/delete/` | done | 56 equal |
| `/workspaces/switch/` | done | 85 equal |
| `/workspaces/<pk>/` | done | 65 equal |
| `/workspaces/<pk>/inbox/` | done | 65 equal |
| `/workspaces/new/` | done | 127 equal |
| `/workspaces/fold/` | done | 101 equal |
| `/workspaces/members/add/` | done | 72 equal |
| `/workspaces/members/<pk>/role/` | done | 81 equal |
| `/workspaces/members/<pk>/remove/` | done | 61 equal |
| `/tasks/<pk>/attachments/start/` | done | 105 equal |
| `/tasks/<pk>/attachments/finish/` | done | 93 equal |
| `/tasks/<pk>/attachments/<pk>/` | done | 105 equal |
| `/tasks/<pk>/attachments/<pk>/delete/` | done | 81 equal |
| `/projects/abc/` (invalid pk) | done | 1 equal |
| **Total** | | **1443 equal** |

## What each comparison checks

- Every case: response status, all headers (`Location`, `HX-Redirect`, `Allow`, `Set-Cookie`, CSP/security headers, `Vary`, `Retry-After`), HTML (DOM-normalized, no placeholders), JSON/bytes, the session rows (including `_messages` consumption and renewal), every table row/dump, and the exact vUpload calls (method, path, query, body, Authorization).
- Roles: owner, member, viewer, outsider, agent, signed out, inactive member, stale/expired and unset session, `X-Workspace-Id` variants; GET/HEAD/POST/OPTIONS/other methods; missing trailing slash (301); same-origin and cross-origin POST; duplicate/Unicode/HTML/whitespace names and ids; JSON bodies including duplicate keys, NaN/Infinity, BOM, bad UTF-8, non-objects (BUG #5: Django 500, port 400); vUpload modes close (dropped connection), HTTP 500, 409 quota, 415 type, 413 large, 503 complete, missing/other-workspace/already-finished files.
- Fold covers manual task order, Django `slugify` tags (accents, underscores, `日本` → empty), project name truncation at 100 chars, duplicate-name suffixing, and vUpload cleanup failure leaving queued deletes.
- Allowed Django 500s (fixed by the port, see `port/BUGS.md`): #5 attachment start with non-object JSON (5 cases) and #15 superscript-digit workspace id in project create/workspace switch (3 cases). All tables are still compared equal on those cases.

## Extra resilience checks (`run_extra`, 79 checks)

- Lost answer after the object saved (`x-test-fault: after:1`, same request id retried once internally; one change, never two, same vUpload calls): project create/edit/archive/delete, workspace create/fold, member add/role/remove, attachment start/finish/delete.
- Storage trouble before commit (`before:9`) and closed object (test move gate open/close): 503 with `Retry-After: 30`, no table changes, for every changing action and for reads (project open, workspace open, inbox, workspace form, attachment download). The fault header is ignored without the loader token.
- Rights withdrawn between page and click: GET list then role changed to viewer; both sides answer 403 and change nothing.
- Two owners demote/remove at the same moment: one owner stays in the workspace.
- Messages shown once on the next page and the session has no empty `_messages` afterwards (create, project error, delete, rename with HTML chars).

## Leak checks and browser screenshots (`run_browser_checks`)

- Marker leak test as in `check_pages.py` over `/workspaces/new/`, `/projects/30/`, `/projects/33/`, `/workspaces/14/`, `/workspaces/14/inbox/` for all six people, following same-site redirects, with and without `HX-Request`; bodies and headers searched for all seeded markers; marker sanity checked for allowed roles on both sides.
- Playwright screenshots against Django at phone 390×844, laptop 1366×768 and 1920×1080 in light and dark for owner (10 states × 3 viewports × 2 themes = 60 pairs, 120 screenshots): project list, project board, workspace open, inbox, new workspace form, new workspace form error, open project settings menu, open sidebar New project menu, open delete confirmation dialog, attachment unavailable page (fake vUpload HTTP 500). Pixels compared with the same antialias allowance as `check_pages.py`; console errors, page errors and CSP violations are collected and must be empty.

## Open / not compared (not finished)

- Settings pages/actions (`/settings/*`, including `/settings/statuses/<pk>/color/`, `/settings/fields/*`, `/settings/saved-views/*`, `/settings/api-token/*`, `/settings/devices/*`, `/settings/apps/*`, `/settings/agents/*`, `/settings/import/`, `/settings/export.ics`, `/settings/calendar/`) belong to the separate T21 slice; they are not implemented or compared in this branch. `/integrations/google-calendar/*` is also not in this branch.
- My work and Calendar pages/actions are being built in `../vTodo-blood-web` (not this branch); old sketch `t19_web_t20*.blood` is not part of this package's comparison.
- Browser screenshots are owner-role only and the listed interactions; no real R2/vUpload upload PUT/download bytes happen in a browser (the upload/download HTTP contract is compared through the fake vUpload API, not against Cloudflare R2). Actual mobile touch/drag gestures and OS dark-mode switching beyond the two contexts are not exercised.
- The browser attachment-unavailable run ignores the browser's own "Failed to load resource:" console line from the intentional HTTP 503 document; application console/page/CSP errors are still failures.
- Folding lives in `t11_dependencies.blood` (shared file): another agent is changing it in `../vTodo-blood` (commit `250ee5b` pre-validates tags before any write and orders tasks; our branch adds `t13_slugify`, 100-char name truncation and the same ordering). Joining must keep both. `t19_web_store.blood` project sidebar collation and `t19_web_route.blood` CSRF cookie renewal also touch shared files; `../vTodo-blood-web` has its own `t20m_projects` collation helper for the action sidebar, which must agree with this one when merged.
- `npm run prove` (API/MCP comparison, not this package) fails on this laptop after UTC midnight unless `TZ=UTC` is set: `worker/dev/compare_api.mjs:3915` computes `serverToday` from the laptop's local date while Django's `TIME_ZONE` is UTC, so the MCP timezone check finds no difference and reports its two allowed entries unused. With `TZ=UTC` it passes (`2785 comparisons, 0 differences, 40 allowed`).
