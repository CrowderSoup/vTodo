# vTodo bugs

Reference commit: `0186b6da7a05cf7f87b5701c1e37051036463e31` (moved up from `170e841`; `0186b6d` fixes BUG #8 and adds its tests).

Verification note: "Verified" means a throwaway pytest test was run against the real Django tree with the throwaway PostgreSQL container (`vtodo-port-test-*`, port 55439) and then deleted; the existing suite was not modified. "Read only" means the mismatch is clear from the code but was not turned into a failing test. Do not treat any latent client dependence on a bug as permission to keep it: check QUESTIONS if a client might rely on it.

## 1. Clearing a due date leaves the old due time behind

- **Where:** `apps/boards/views.py:1007` parses `due_date` in `TaskPanelUpdateView`; `update_fields` at `apps/boards/views.py:1020-1072` never clears `due_time`. The simpler `TaskUpdateView` has the same omission at `apps/boards/views.py:723,745`. The API `PATCH /api/v1/tasks/{id}/` (`apps/api/views.py:350-368`, serializer fields `apps/api/serializers.py:142-172`) also only writes the supplied fields, so `{"due_date": null}` leaves a stale `due_time`; MCP `update_task` masks this by explicitly setting `due_time=None` before calling the API (`mcp_server/server.py:638`, update_task defined at `:548`), while `reschedule_task` (`apps/tasks/selectors.py:118-134`) and MCP correctly clear it. Model/comment says a time without a date is meaningless.
- **How to show (verified):** create a task with `due_date=2026-01-02, due_time=09:00`; POST `/board/tasks/<pk>/panel/update/` with `title=T&notes=&due_date=&tags=&recurrence_days=&recurrence_from=completion`; response 200, task has `due_date=None` but `due_time=09:00:00`.
- **Right behaviour:** clearing `due_date` must clear `due_time` in every write path (web panel, `TaskUpdateView`, API PATCH null, any bulk/move path), matching `reschedule_task` and MCP. Also reject/ignore a `due_time` with no `due_date` consistently. (If a client relies on retaining a time while clearing a date, put that in QUESTIONS instead.)

## 2. REST task creation accepts an unknown status

- **Where:** `apps/api/views.py:333-349` `perform_create` only defaults `status` when absent; it passes any supplied string to `serializer.save`. `TaskSerializer` (`apps/api/serializers.py:106-172`) has no `status` validator against `TaskStatus`; `lifecycle.start` (`apps/tasks/lifecycle.py:88-99`) only asks whether the slug is a done status and creates the task either way.
- **How to show (verified):** `POST /api/v1/tasks/` with `{"title":"Bad","status":"nope"}` as a user token returns **201**, and a row exists with `status="nope"` (not in any of the four statuses, so it is orphaned from board lanes/complete transitions).
- **Right behaviour:** validate `status` is one of the active workspace's statuses; return 400 with a field error (as `PATCH`/`move` do via `InvalidStatusError`). Do not silently fall back to To Do unless that is explicitly chosen; if falling back, document it.

## 3. REST status colour accepts any string (and 500s when too long)

- **Where:** `apps/api/serializers.py:17-22` makes `color` writable with no validator while `TaskStatus.color` is `max_length=7` (`apps/tasks/models.py:36`). The web view validates `""` or `#[0-9a-fA-F]{6}` and returns 422 (`apps/users/views.py:387-389`).
- **How to show (verified):** `PATCH /api/v1/statuses/todo/` with `{"color":"red"}` returns **200** and persists `color="red"`; a value over 7 chars raises a Postgres `DataError` → 500 instead of 400.
- **Right behaviour:** validate exactly the web rule: empty string or seven-character hex colour `#RRGGBB`; reject others with DRF 400 `{"color": [...]}`. Preserve empty string for default color.

## 4. Invalid due date on panel/task create returns 500 instead of a form error

- **Where:** `apps/boards/views.py:897-980` `TaskPanelCreateView.post` reads raw `due_date` (`:903`) and passes it to `Task.objects.create` (`:949`) without parsing. `_posted_due_date` (which catches `ValidationError` and returns 422) is used only by update views (`:723`, `:1007`). `TaskCreateView` (`:694-712`) doesn't handle due dates at all; `TaskPanelUpdateView` catches `ValidationError` → 422.
- **How to show (verified):** POST `/board/tasks/panel/create/` with `title=X&due_date=not-a-date&tags=&recurrence_from=completion` as a signed-in user returns **500** (uncaught `ValidationError` from `DateField.to_python` inside `Task.objects.create`). A valid-title task is not created. (Related unvalidated integer overflows: `recurrence_days` > 32767 in panel/update/web forms produce Postgres `DataError` 500; API/serializer catches range. Same class of missing validation.)
- **Right behaviour:** parse/validate `due_date` the same way in create and update; return 422 with the create form re-rendered and an error message (and validate `recurrence_days`/`duration_minutes` ranges before save).

## 5. Attachment start returns 500 for a JSON array/primitive

- **Where:** `apps/attachments/views.py:54-66` `AttachmentStartView.post`: `body = json.loads(...)`; `size = int(body.get("size"))` catches only `ValueError`/`TypeError`, not `AttributeError` when JSON is `[]`, `"x"`, `null`, or a number. `body.get` raises `AttributeError` → 500.
- **How to show (verified):** signed-in `POST /tasks/<pk>/attachments/start/` with body `[]`, `Content-Type: application/json` returns **500** (before vUpload is touched). A valid JSON object with bad fields returns 400 `{"error": ...}`.
- **Right behaviour:** require body is a JSON object; return 400 JSON `{"error": "Send filename, content_type and size."}` for any non-object/malformed body (preserve existing error shape/status).

## 6. Settings accepts a display name over 255 characters and 500s on PostgreSQL

- **Where:** `apps/users/views.py:70-90` `SettingsGeneralView.post` trims `display_name` and saves without a length check; the model field is `max_length=255` (`apps/users/models.py:51`). (The profile form has no `maxlength` attribute either.)
- **How to show (verified):** signed-in POST `/settings/` with `display_name=("x"*300)&timezone=UTC` returns **500** (`psycopg.errors.StringDataRightTruncation: value too long for type character varying(255)`).
- **Right behaviour:** validate length ≤255 (and show an error message / 400/422) or reject at the form; never 500. Add `maxlength=255` in the template as progressive enhancement, but keep server validation.

## 7. iCalendar import does not unescape `UID`, breaking round-trip matching and duplicating tasks

- **Where:** `apps/tasks/ical_import.py:306` uses `first["UID"].value.strip()` raw, while other TEXT properties use `unescape_text` (e.g. DESCRIPTION at `:308`, SUMMARY at `:285`). Export escapes UID as TEXT (`apps/tasks/ical.py:36-45,92`). RFC 5545 UID is a TEXT value and can contain `\,`, `\\`, `\n`, etc.
- **How to show (verified):** import `BEGIN:VCALENDAR...BEGIN:VTODO\r\nUID:a\,b\r\nSUMMARY:X\r\nEND:VTODO...`; task stored with literal `ical_uid="a\\,b"` instead of `"a,b"`. Export escapes again to `a\\\,b`; importing the exported file plans a **CREATE** (duplicate task) instead of matching/skipping/updating. `second.created == 1` in the test.
- **Right behaviour:** apply `unescape_text` to UID before matching/storing (and enforce 255 limit after unescaping); export/import then round-trip existing UIDs (existing vTodo UUIDs unaffected). Also consider `unescape_text` for any other TEXT property currently read raw.

## 8. Completing a recurring task via API/OAuth/MCP uses UTC instead of the user's timezone — **fixed in Django at `0186b6d`; port still needs the same tests**

- **Status:** Fixed in the Django reference (`0186b6da7a05cf7f87b5701c1e37051036463e31`, merged into `blood`; reference commit moved from `170e841` to `0186b6d`). The fix includes parametrized tests for `America/Denver`, `UTC`, and `Not/AZone` via both `PATCH` and `POST …/move/` in `apps/api/tests/test_views.py`. The Blood port must carry the same tests (including the invalid-zone fallback and both endpoints/token auth) and use the effective person's timezone (`user.account.timezone`, so an agent uses its parent's current zone) for completion dates. The previous urgent diff was applied upstream; `port/URGENT-recurrence.patch` is removed.
- **Where:** `apps/tasks/selectors.py:110-111` computes `completion_date=timezone.localdate(task.completed_at)`. `TimezoneMiddleware` (`apps/users/middleware.py:6-22`) activates the user's zone from `request.user`, but it runs at `config/settings.py:214-217` **before** DRF authentication (token/OAuth auth runs inside the view via `DEFAULT_AUTHENTICATION_CLASSES`, `config/settings.py:100-109`, `apps/api/authentication.py:66-94`). For API tokens/OAuth, `request.user` is anonymous at middleware time, so Django stays in settings `TIME_ZONE="UTC"`; web session requests use the user's zone because `AuthenticationMiddleware` runs before `TimezoneMiddleware`.
- **Which callers are affected:** (1) **Android app** — uses its per-device `DeviceToken` (`Authorization: Token vtd_…`) for `POST /api/v1/tasks/{id}/move/` and `PATCH /api/v1/tasks/{id}/`; affected. (2) **vHub** — `apps/sources/live.py` uses `Authorization: Token <VTODO_API_TOKEN>` (Settings API token or agent token) and completes with `PATCH /api/v1/tasks/{id}/ {"status": done_slug}` (`vHub-blood/apps/sources/live.py:146-148`); affected. (3) **MCP** — remote clients use OAuth Bearer forwarded by the MCP host to `PATCH /api/v1/tasks/{id}/` or `POST …/move/`; stdio MCP uses `Authorization: Token <VTODO_API_TOKEN>`; affected. (4) **Agents** — an agent's own `vtd_` DeviceToken, or a person acting as an agent via `X-Vtodo-Act-As` on Token/OAuth, uses the same DRF token/OAuth authentication; affected (agent `timezone` is copied from parent at creation). Also affected: vChat/device-grant OAuth REST clients and any other OAuth/Token REST client. **Not affected:** web pages/HTMX (`/my-work/`, board, list, calendar, panel) because the session user is authenticated before `TimezoneMiddleware`; browser-session requests to the REST API (DRF SessionAuthentication also has `request.user` set by middleware); direct ORM/management commands have no user request. (`POST /api/v1/tasks/claim-next/` etc. do not set a due date.)
- **Both `recurrence_from` modes?** `completion` mode is affected whenever UTC date ≠ user's local date (base is `localdate(completed_at)`); **`due_date` mode with a due date is NOT affected** (base is `task.due_date`, timezone-independent); **`due_date` mode with no due date IS affected** because `spawn_recurrence` falls back to `completion_date` (`apps/tasks/models.py:367-400`, specifically fallback `base_date = completion_date` when `due_date` is falsy). `completed_at` itself is stored correctly as UTC; only the calendar date used to compute the spawned task's `due_date` is wrong.
- **Full HTTP-level reproduction (run against Postgres with a real token; temporary test deleted):** user `timezone="America/Los_Angeles"`, personal workspace, Settings DRF `Token`; freeze `django.utils.timezone.now` to `2026-01-02T03:00:00Z` (Los Angeles local date 2026-01-01), `timezone.deactivate()`; create recurring daily task; call `PATCH /api/v1/tasks/{id}/` with header `Authorization: Token <key>` and JSON `{"status":"done"}`. Result: 200, task `completed_at=2026-01-02T03:00:00Z`, spawned task `due_date=2026-01-03`; right value `2026-01-02` (local Jan 1 + 1). Same test: `recurrence_from="due_date"` with `due_date=2026-01-01` → spawned `2026-01-02` (correct); `recurrence_from="due_date"` with `due_date=None` → `2026-01-03` (wrong, needs `2026-01-02`); `POST /api/v1/tasks/{id}/move/ {"new_status":"done"}` with an agent `vtd_` DeviceToken (`Authorization: Token vtd_…`) → spawned `2026-01-03` (wrong). The throwaway test file was removed after the run.
- **Django fix:** `0186b6d` computes `completed_on` with `timezone.localtime(task.completed_at, ZoneInfo(getattr(user, "timezone", "") or "UTC")).date()` in `move_task`, falling back to `timezone.localdate` on unknown/blank zones. This fixes token/OAuth/MCP/agent/vHub/Android/vChat callers without relying on middleware activation and leaves `due_date` mode unchanged. **Port requirement:** reproduce the same tests in Blood (T10/T16 in SLICES) with HTTP token auth and token/agent paths; do not drop the invalid-zone fallback.
- **Right behaviour:** always use the effective person's IANA timezone for the completion calendar date (and any other user-local date calculation) after authentication, regardless of auth method; for agents use `user.account.timezone` so a changed parent timezone applies. Related: MCP resources `vtodo://tasks/today` and `overdue` (`mcp_server/server.py:1348-1370`) use `date.today()` (server local date) rather than the user's timezone; see #10.

## 9. Invite-only signup consumes the invite before the account is created

- **Where:** `apps/siteadmin/selectors.py:18-35` `consume_signup_slot` opens its own `transaction.atomic`, locks the pending `SiteInvite` (`:29`), calls `invite.accept()` and returns; the transaction commits when the function returns. `apps/accounts/linking.py:41-45` then creates the `User` and `EmailIdentity` outside that transaction. Any failure/exception in user/identity creation (or concurrent request) loses the invite permanently while creating no account.
- **How to show (verified):** set `SiteSettings.signup_mode="invite_only"`, generate invite for `a@example.com`, monkeypatch `User.objects.create_user` to raise `RuntimeError`, call `account_for_verified_email("a@example.com")`; it raises, but the invite row has `accepted_at` set (not pending anymore). The user can't retry and has no account.
- **Right behaviour:** make invite consumption + user + EmailIdentity creation one atomic unit (and handle first-login race for open mode too); if account creation fails, invite remains pending (or is restored). In the port, the one SQLite-backed vTodo Durable Object makes this one `@artery.atomic` operation (no per-email object or D1 batch needed; one object op).

## 10. MCP `today`/`overdue` resources use the server date, not the caller's timezone (read only)

- **Where:** `mcp_server/server.py:1348-1370` calls `date.today().isoformat()` (process/system local date; production server is UTC) and does not fetch the caller's `User.timezone`; `list_tasks` API returns all tasks and the resource compares `due_date` strings. Users with `timezone` other than UTC see wrong "today" near local midnight (e.g. Los Angeles evening already tomorrow in UTC).
- **How to show (read only; not run):** with a user in `America/Los_Angeles` at 02:00 UTC on Jan 2 (local Jan 1), a task due `2026-01-01` is omitted from `vtodo://tasks/today` and included in `overdue` if `date.today()` is Jan 2. Can be reproduced in a test with a frozen clock/system TZ.
- **Right behaviour:** use the authenticated caller's timezone (or accept explicit timezone/date input) consistently with web `timezone.localdate()`; align with fix #8 so API/MCP/web share one "today" rule. (If MCP resources are intentionally server-UTC, document it in tool/resource description; currently description says "today" without caveat.)

## 11. Invite-only / open signup: first login race is not atomic (read only, same family as #9)

- **Where:** `apps/accounts/linking.py:39-45`: `EmailIdentity.objects.filter(email__iexact=address).first()` then if none, `User.objects.create_user(...)` then `EmailIdentity.objects.create(email=address...)` with autocommit. Two concurrent Google/OIDC/Android first logins for one new email can both see none; one hits the unique `emailauth_emailidentity.email` constraint and returns 500 instead of logging into the same account; in open mode both may create orphan `User` rows (one without EmailIdentity).
- **How to show (read only; race not run):** run two `account_for_verified_email("new@example.com")` calls concurrently in threads/processes against PostgreSQL; expect one `IntegrityError`/orphan User. (Django test client transactions serialize; needs transaction=True + threads/processes or two DB sessions.)
- **Right behaviour:** find-or-create inside the one object's atomic operation (single-threaded serializes first logins; handle unique conflict by re-read), never leave orphan Users; include invite consumption in the same operation (#9).

## 12. Smaller validation/consistency gaps found while reading (read only)

- **`TaskPanelCreateView` invalid `recurrence_days` overflow:** `apps/boards/views.py:939` accepts any digit string; >32767 overflows Postgres `smallint` → 500 (same for panel update `:1013-1014` and `TaskUpdateView` `:730-731`). Validate 0–32767 and return 422. (Related to #4.)
- **API `PATCH /api/v1/tasks/{id}/` clearing due_date:** `apps/api/views.py:350-368` + `apps/api/serializers.py:142-172`: `{"due_date": null}` leaves `due_time` stale (verified logically from code; same bug as #1 API part). MCP already compensates; fix in API serializer/update.
- **API `TaskSerializer` accepts arbitrary `status` on create** (#2) and `TaskViewSet.reorder` does not validate element types (`apps/api/views.py:437-452`): non-numeric elements can raise a DB error/500; validate list[int] and return 400 (web `TaskReorderView` catches `AttributeError` and returns 400).
- **Google Calendar callback state compare** `apps/integrations/views.py:37`: uses `state != expected_state` (not constant-time); low risk, use `hmac.compare_digest`/constant-time compare in port.
- **`Task.spawn_recurrence` open-sibling check is a race** (`apps/tasks/models.py:367-410`): read-then-create with no DB uniqueness/partial constraint; two concurrent completions can create duplicate open recurrences. In the port, task completion/recurrence runs inside the one object's `@artery.atomic` operation, so it is serialized and the check is exact; keep a concurrency regression test.
- **`SiteInvite` rate limit is non-atomic** (`apps/siteadmin/services.py:18-39` `cache.get` then later `cache.set`): concurrent invites can exceed 5/hour; use one atomic operation on the single SQLite object (`rate_limits` table) with the invite row; not observed in tests; `config/ratelimit.py` fixed-window `add/incr` is separate and works).
- **`apps/tasks/projects.create_project` duplicate active-name check is read-then-insert with no DB constraint** (`apps/tasks/projects.py:65-92`): two concurrent creates can make duplicate active project names. Add normalized partial unique index or DO lock; not just a performance note.

## 13. OAuth authorize POST with an unknown `client_id` returns 500

- **Where:** `oauth2_provider.views.base.AuthorizationView.form_valid` in the installed django-oauth-toolkit calls `Application.objects.get(client_id=form.cleaned_data["client_id"])` without catching `Application.DoesNotExist`; GET validation catches an unknown client and renders the 400 error page, but an authenticated POST consent form with a made-up `client_id` raises instead.
- **How to show (verified via `worker/dev/compare_api.mjs`):** signed-in POST `/o/authorize/` with `client_id=nope`, valid CSRF, `redirect_uri=https://client.example.test/cb`, `response_type=code`, `scope=tasks`, `code_challenge=...`, `code_challenge_method=S256`, `allow=Authorize` returns **500** (`text/html; charset=utf-8`, Django server error page).
- **Right behaviour:** reject an unknown client on POST the same way as GET: render the 400 authorization error page (or redirect only after client/redirect validation), never 500. The port returns the 400 HTML error page.

## 14. DRF format-suffix routes on custom actions crash with a 500

- **Where:** `apps/api/views.py` custom `@action` methods (`move`, `claim`, `release`, `comments`, `attachments`, `blocked_by`, `blocks`, `activity_log`, `claim_next`, `export`, `import_tasks`, `reorder`, `move_workspace`) accept `(self, request, pk=None)` or `(self, request)` but not `**kwargs`. DRF's `format_suffix_patterns` passes the URL `format` kwarg to those methods, so e.g. `GET /api/v1/tasks/<id>/activity.json` raises `TypeError: ... got an unexpected keyword argument 'format'` and answers 500 (verified locally with the compare harness and a throwaway SQLite database; the standard list/detail/create/update/destroy routes accept `**kwargs` and work).
- **Right behaviour:** accept and ignore the format kwarg on action methods (or strip it in dispatch) so the suffix selects the renderer like other routes. The port copies the 500 behaviour because callers do not rely on it and it leaks or loses no data.

## 15. Finishing the same upload after deleting its attachment resurrects metadata whose bytes are deleted

- **Where:** `apps/attachments/services.py:152-180` `finish_upload` only checks `Attachment` rows; `apps/attachments/services.py:248-262` `process_pending_deletions` later deletes the file bytes queued by `apps/attachments/signals.py:32`.
- **How to show:** attach an upload, delete the attachment (the signal queues `PendingDeletion(kind="file", target=file_id)`), then POST `attachments/finish/` for the same upload before the outbox runs (e.g. vUpload delete fails or is delayed). `complete(file_id)` still succeeds and a new Attachment row is created; the queued job then deletes the bytes, leaving metadata whose download 404s.
- **Right behaviour:** a file queued for deletion is no longer a valid upload to finish. The port checks `attachments_pendingdeletion` in both `t14_finish_precheck` and the atomic `t14_attachment_finish` and answers 404 `upload_not_found` without creating metadata. Covered by `worker/dev/check_attach_race.mjs`.

## 16. A superscript digit in a posted workspace id returns 500 instead of 404

- **Where:** `apps/boards/views_projects.py:107-109` (`ProjectCreateView.post`: `int(raw) if raw.isdigit() else None`), `apps/workspaces/views.py:28-32` (`SwitchWorkspaceView.post`). Python's `str.isdigit()` is true for `²` (and other Unicode digits such as `١٢`), but `int("²")` raises `ValueError`; both views only guard with `isdigit()`. The same pattern is in `apps/tasks/projects.py:128-132` (`project_for_task`) and other `isdigit()` + `int()` call sites found by grep.
- **How to show (verified with `worker/dev/check_projects.py`):** signed-in POST `/projects/new/` with `workspace=%C2%B2` (form field `workspace=²`) or POST `/workspaces/switch/` with `workspace=%C2%B2` returns Django's 500 page. The tables are unchanged.
- **Right behaviour:** accept only ASCII decimal digits (or use `str.isascii() and str.isdigit()`/try `int`) and answer the same 404/400 as any other invalid id. The port answers 404 for `/projects/new/` (missing workspace) and `/workspaces/switch/`.

## 17. My work and Calendar: odd query values answer 500

- **Where:** `apps/boards/views_my_work.py:page_number` (`raw.isdigit()` then `int(raw)`); `apps/boards/views_calendar.py` `_parse_scope` (same pair) and `_normalize_year_month`/`build_calendar_context` (no range check before `monthdatescalendar`).
- **How to show (verified, `worker/dev/check_t20.py`):** `GET /my-work/later/?page=²`, `GET /my-work/later/?page=99999999999999999999`, `GET /calendar/?year=99999&month=1`, `year=0`, `year=-5`, `year=9999&month=12`, `year=1&month=1` each answer 500.
- **Right behaviour:** a page number that isn't one is page 1, a huge one is an empty page, and a month that can't be drawn is today's month. The port does that.

## 18. Ticking off or dragging with a made-up `X-Workspace-Id` changes the task, then answers 404

- **Where:** `MyWorkCompleteView` and `TaskRescheduleView` check the task's own workspace, change the task, and only then draw the page, which resolves the active workspace from the header.
- **How to show (read only):** POST `/my-work/tasks/<pk>/complete/` with `X-Workspace-Id: 999`: the task is done and the answer is 404.
- **Right behaviour:** refuse before changing anything. The port answers 404 and leaves the task.
