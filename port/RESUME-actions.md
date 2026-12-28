# Resume: vTodo web actions (web-core-board-list)

Branch: `blood-web` in `/home/crowdersoup/Projects/git.crowdersoup.com/CrowderSoup/vTodo-blood-web`.

## State at shutdown (09:10+)

- **Board/List web action addresses are ported and compared** (`check_actions.py`, 386 cases): filter/add-tag/exclude-tag, saved views load/save/delete, lane hide, archive done, layout, group toggle, task reorder/create/update/move/delete/workspace/detail/edit, panel/panel edit/panel create/panel update, dependencies, comments create/delete, list bulk, list move-workspace, plus `/home/` and exact `/login/logout/`.
- **Full run:** `386 cases, 386 passed, 0 failed` on commit `9ba0b0a` (before review fixes). Allowed differences only BUGS.md #1/#4/#12 (logged ALLOWED); T05 logout allowance removed after exact logout route fix (commit `35c654e`, 6/6 targeted).
- **After review fixes (T1/T2/T5/T9/T13/TEST_MODE):** targeted runs passed — extra suite 8/8 PASS after T2 (concurrent edits, receipt retry, rights withdrawn, inactive, 503 path, T1 reschedule/complete/project), 3 existing-attachment comment-file cases after T2; `npm test` PASS (9 checks), `node dev/check_t03.mjs` PASS (281 checks, 0 failed). **Full 386-case rerun is still required after these fixes; `npm run prove` not run after these slices.**
- **Browser checks:** `check_actions.py --extra --ui` passed all resilience checks and 3 Playwright screenshots (open task panel, filter menu, display menu) pixel-equal Django vs Worker with no console/page errors (before review T1/T2 changes).
- **Page suite:** `check_pages.py` full PASS (`ALL CHECKS PASSED`, 60 screenshot pairs, 296 leak checks) on `cc2bd4d`; after review T1/T2 changes not rerun. Added `VTODO_CHECK_WORK` env override to avoid tmp-work collision with other branch sessions; screenshot antialias allowance widened to max delta 2 in at most 16 edge pixels (documented in ALLOWED_DIFFS).
- **NOT finished (do not describe as done):** the real templates for My work (`/my-work/`, later), Calendar (`/calendar/`, undated, reschedule response), Projects, Workspaces and T3 missing routes (`/tasks/<pk>/attachments/*`, `/workspaces/fold/`, `/workspaces/members/*`, project new/edit/archive/delete). `t19_web_t20_worker.blood` is only a minimal fixed coding-path placeholder (T1 faults fixed; not real templates).

## Review findings (../vSuite-blood/reviews/2026-12-27.md)

- **T2 (commit d1561df):** comment uploads now finish in Worker via public `t14_handle_task_attachments` finish after comment create; existing attachment prechecks match Django ordering; file-only comments deleted only when errors and no attachments; `comment_after_files` cleans up and refreshes panel context. Tested existing-attachment/error cases (3/3); **open:** no test harness with a configured fake vUpload that uploads a brand-new file-only comment.
- **T1 (commit 839040c):** fixed four coding faults: boolean `ok` read with `t00_value_bool`; reschedule reads POST body so dropping a card on a day updates (never erases) the due date; request params encoded once (kind/pk plain values) so `/projects/<pk>/` opens project scope; task arrays iterated as lists (not nested `"tasks"`). Extra checks added and pass. **Open:** port the real Django templates for My work/Calendar/Projects/Workspaces with comparisons.
- **T5 web part (commit 839040c):** bulk task id ordering replaced O(n²) per-id SQL with one ordered query. **Open:** `t11_dependencies.blood` loops, `t13_ical_import.blood`, `t12_queries.blood` reorder loops (other files/owners).
- **T9 web part (commit 839040c):** field-history owner patch writes SQL NULL (not integer 0) when task creator is gone. **Open:** `t09_fields.blood` history actor/truncation and field reason limits.
- **T13 (commit 839040c):** `t19_snapshot` no longer swallows storage BindingError into empty board; errors propagate to 503 path.
- **TEST_MODE (commit 839040c):** `__test_*` operations in `t19_action` require `test_mode` JSON flag; only guarded `/__test/t19/*` route passes it. **Open:** negative test directly invoking Data.t19_action with `__test_*` and no flag.
- **T3, T6–T12, S1/S3/S7 etc.:** not addressed here (other owners/packages or later slices).

## Exact next commands

From `vTodo-blood-web/`:
1. `export PATH=$HOME/.blood/bin:$PATH && (cd worker && npx artery build)`
2. `timeout 1800 python3 worker/dev/check_actions.py --no-build` — expect 386/386 pass except documented BUG #1/#4/#12 ALLOWED.
3. `timeout 300 python3 worker/dev/check_actions.py --no-build --extra --ui` — expect resilience + open panel/menu screenshot checks PASS.
4. `VTODO_CHECK_WORK=/tmp/opencode/vtodo-pages-check-actions python3 worker/dev/check_pages.py --no-build`
5. `cd worker && npm test && npm run prove && node dev/check_t03.mjs` (not run after action/review changes; last full action run was before review fixes).
6. Add fake-vUpload test for T2, negative TEST_MODE test, then port real T20/T21 page templates (My work/Calendar/Projects/Workspaces) and T3 routes; update ACTIONS/RESUME.
7. Cleanup: no owned containers/servers remain; own processes check `docker ps --filter name=vtodo-actions-pg` and `ps | grep vtodo-actions-check`.
