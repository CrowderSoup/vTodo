# Resume: vTodo web actions (web-core-board-list)

Branch: `blood-web` in `/home/crowdersoup/Projects/git.crowdersoup.com/CrowderSoup/vTodo-blood-web`.

## State at shutdown

- All web action addresses owned by `web-core-board-list` are implemented and compared with `worker/dev/check_actions.py` (**386 cases**): filter/add-tag/exclude-tag, saved views load/save/delete, lane hide, archive done, layout, group toggle, task reorder/create/update/move/delete/workspace/detail/edit, panel/panel edit/panel create/panel update, dependencies, comments create/delete, list bulk, list move-workspace.
- Exact fragments are ported in `worker/app/t19_web_action_html.blood` (templates), `t19_web_markdown.blood` (Python-Markdown + nh3 allowlist), `t19_web_action_obj.blood` (object context builders); routing/action object in `t19_web_actions.blood` / `t19_web_route.blood`.
- Object writes happen in one atomic `t19_action` call using t10–t13/t09/t16 ops; web action layer adjusts Django bugs #1/#4/#12 and UUID4 ical_uid shape.
- My work and Calendar partial responses are implemented in the action layer and verified via action responses (`panel_create`, `panel_update`, `task_move`, `task_delete`, `task_workspace`, `dependency`).
- Harness `worker/dev/check_actions.py` has 386 cases, including `/home/` (6), `/login/logout/` (2, T05 allowed cookie/Vary), inactive user `is_active=0` tests (5, via guarded `/__test/t19/deactivate_member`), and documented BUG #1/#4/#12 allowances (logged as ALLOWED).
- Latest build (`npx artery build`) succeeded. No own containers/servers were left running; the stopped early full-run container cleaned up.

## Last tests per commit

- Commit `9a9546b` (Dependencies, comments, reorder, bulk list actions match Django): all addresses through `/list/move-workspace/` implemented; targeted sweeps passed per address. Full 386-case run was stopped at 07:52 for deadline after ~75% (through `tw-*`) and had uncovered the panel_create GET regression, fixed afterwards.
- Latest commit (panel_create GET routing fix + harness inactive/bug/home/logout cases + docs):
  - Targeted 26 cases passed: 9 panel-create GET, 6 home, 5 inactive, 4 BUG allowances, plus `pu-clear-due-bug1`; logout allowance 2/2 passed separately.
  - Full 386-case run NOT completed before shutdown.
  - `npm test`, `npm run prove`, `node dev/check_t03.mjs`, `python3 worker/dev/check_pages.py` NOT re-run after these action slices (run them first after reboot).

## Next steps (exact commands)

From `vTodo-blood-web/worker`:
1. `export PATH=$HOME/.blood/bin:$PATH && npx artery build`
2. `cd .. && timeout 1800 python3 worker/dev/check_actions.py --no-build` — expect all 386 pass (BUG/T05 differences logged ALLOWED). If any failures, inspect and fix before any other work.
3. `cd worker && npm test && npm run prove && node dev/check_t03.mjs`
4. `cd .. && python3 worker/dev/check_pages.py` — verify Board/List pages, screenshots, conflict-free marker leak. Note `t19_web_listing.blood` `t19_manual_before` tie-break now chooses higher id for equal order+created_at to match Django Postgres ordering after bulk recurrence spawn (verified by `bulk-complete`).
5. Remaining brief work (not started): concurrency tests (simultaneous edits, lost-answer retry via `request_receipts`, rights withdrawn between page/click, storage trouble → 503 + `Retry-After: 30`, never 500); Playwright action browser checks (panel open/edit/close, lane drag, bulk select/move, comments, dependencies, keyboard), screenshots phone/laptop/1920 light/dark pixel compare, no console/CSP errors, marker leak over action answers.
6. Commit; update `port/ACTIONS.md` with final full-run count/result.

## Known remaining risks

- `/login/` intentionally Antigen (`t05_login.blood`), `/login/logout/` T05 allowed differences (sessionid clear cookie HttpOnly, missing Vary Cookie); do not edit T05 package without reading RULES/CONTRACT.
- Full action suite takes ~15–20 minutes on the shared laptop; run one test program at a time, check `free -m` ≥3 GB; throwaway Postgres container `vtodo-actions-pg-*` auto-removes in finally; if killed, remove only that exact own container.
- Compile/wasm output is generated; only tracked source/doc/harness changes should be committed.
