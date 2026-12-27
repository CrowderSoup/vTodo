# vTodo bugs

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

## 8. Completing a recurring task via API/OAuth/MCP uses UTC instead of the user's timezone

- **Where:** `apps/tasks/selectors.py:110-111` computes `completion_date=timezone.localdate(task.completed_at)`. `TimezoneMiddleware` (`apps/users/middleware.py:6-22`) activates the user's zone from `request.user`, but it runs at `config/settings.py:217` **before** DRF authentication (token/OAuth auth runs inside the view via `DEFAULT_AUTHENTICATION_CLASSES`, `config/settings.py:100-109`). For API tokens/OAuth, `request.user` is anonymous at middleware time, so Django stays in settings `TIME_ZONE="UTC"`; web session requests use the user's zone. MCP calls the API with OAuth so it also gets UTC.
- **How to show (verified):** user `timezone="America/Los_Angeles"`, recurring daily task, freeze UTC now at `2026-01-02 03:00 UTC` (local date Jan 1), call `move_task(user, task, "done", source="api")` with no active zone (as API path does), spawned recurrence due date is **2026-01-03** (UTC Jan 2 + 1) instead of expected **2026-01-02** (local Jan 1 + 1). By code inspection the web session path activates the user's zone in `TimezoneMiddleware` and gives Jan 2 (not separately driven in the throwaway test).
- **Right behaviour:** after authenticating the request (including API token/OAuth/act-as/MCP), activate the effective user's IANA timezone for the request/task operation; use that zone for `localdate` regardless of auth method. Related: MCP resources `vtodo://tasks/today` and `overdue` (`mcp_server/server.py:1348-1370`) use `date.today()` (server local date) rather than the user's timezone; see #10.

## 9. Invite-only signup consumes the invite before the account is created

- **Where:** `apps/siteadmin/selectors.py:18-35` `consume_signup_slot` opens its own `transaction.atomic`, locks the pending `SiteInvite` (`:29`), calls `invite.accept()` and returns; the transaction commits when the function returns. `apps/accounts/linking.py:41-45` then creates the `User` and `EmailIdentity` outside that transaction. Any failure/exception in user/identity creation (or concurrent request) loses the invite permanently while creating no account.
- **How to show (verified):** set `SiteSettings.signup_mode="invite_only"`, generate invite for `a@example.com`, monkeypatch `User.objects.create_user` to raise `RuntimeError`, call `account_for_verified_email("a@example.com")`; it raises, but the invite row has `accepted_at` set (not pending anymore). The user can't retry and has no account.
- **Right behaviour:** make invite consumption + user + EmailIdentity creation one atomic unit (and handle first-login race for open mode too); if account creation fails, invite remains pending (or is restored). In D1/Workers use a DO per email or a D1 batch/retry that includes all inserts.

## 10. MCP `today`/`overdue` resources use the server date, not the caller's timezone (read only)

- **Where:** `mcp_server/server.py:1348-1370` calls `date.today().isoformat()` (process/system local date; production server is UTC) and does not fetch the caller's `User.timezone`; `list_tasks` API returns all tasks and the resource compares `due_date` strings. Users with `timezone` other than UTC see wrong "today" near local midnight (e.g. Los Angeles evening already tomorrow in UTC).
- **How to show (read only; not run):** with a user in `America/Los_Angeles` at 02:00 UTC on Jan 2 (local Jan 1), a task due `2026-01-01` is omitted from `vtodo://tasks/today` and included in `overdue` if `date.today()` is Jan 2. Can be reproduced in a test with a frozen clock/system TZ.
- **Right behaviour:** use the authenticated caller's timezone (or accept explicit timezone/date input) consistently with web `timezone.localdate()`; align with fix #8 so API/MCP/web share one "today" rule. (If MCP resources are intentionally server-UTC, document it in tool/resource description; currently description says "today" without caveat.)

## 11. Invite-only / open signup: first login race is not atomic (read only, same family as #9)

- **Where:** `apps/accounts/linking.py:39-45`: `EmailIdentity.objects.filter(email__iexact=address).first()` then if none, `User.objects.create_user(...)` then `EmailIdentity.objects.create(email=address...)` with autocommit. Two concurrent Google/OIDC/Android first logins for one new email can both see none; one hits the unique `emailauth_emailidentity.email` constraint and returns 500 instead of logging into the same account; in open mode both may create orphan `User` rows (one without EmailIdentity).
- **How to show (read only; race not run):** run two `account_for_verified_email("new@example.com")` calls concurrently in threads/processes against PostgreSQL; expect one `IntegrityError`/orphan User. (Django test client transactions serialize; needs transaction=True + threads/processes or two DB sessions.)
- **Right behaviour:** find-or-create under a serialization boundary (D1/DO per normalized email or advisory lock/unique conflict retry); never leave orphan Users; on unique conflict re-read and return the winning user. Include invite consumption in the same boundary (#9).

## 12. Smaller validation/consistency gaps found while reading (read only)

- **`TaskPanelCreateView` invalid `recurrence_days` overflow:** `apps/boards/views.py:939` accepts any digit string; >32767 overflows Postgres `smallint` → 500 (same for panel update `:1013-1014` and `TaskUpdateView` `:730-731`). Validate 0–32767 and return 422. (Related to #4.)
- **API `PATCH /api/v1/tasks/{id}/` clearing due_date:** `apps/api/views.py:350-368` + `apps/api/serializers.py:142-172`: `{"due_date": null}` leaves `due_time` stale (verified logically from code; same bug as #1 API part). MCP already compensates; fix in API serializer/update.
- **API `TaskSerializer` accepts arbitrary `status` on create** (#2) and `TaskViewSet.reorder` does not validate element types (`apps/api/views.py:437-452`): non-numeric elements can raise a DB error/500; validate list[int] and return 400 (web `TaskReorderView` catches `AttributeError` and returns 400).
- **Google Calendar callback state compare** `apps/integrations/views.py:37`: uses `state != expected_state` (not constant-time); low risk, use `hmac.compare_digest`/constant-time compare in port.
- **`Task.spawn_recurrence` open-sibling check is a race** (`apps/tasks/models.py:367-410`): read-then-create with no DB uniqueness/partial constraint; two concurrent completions can create duplicate open recurrences. This is a concurrency/locking issue, see HARD-PARTS recurrence section; fix with DO/serialization or DB guard (likely BUGS if reproduced under concurrency; put in QUESTIONS if changing duplicate suppression semantics matters).
- **`SiteInvite` rate limit is non-atomic** (`apps/siteadmin/services.py:18-39` `cache.get` then later `cache.set`): concurrent invites can exceed 5/hour; use atomic DO/D1 counter (not observed in tests; also `config/ratelimit.py` fixed-window `add/incr` is separate and works).
- **`apps/tasks/projects.create_project` duplicate active-name check is read-then-insert with no DB constraint** (`apps/tasks/projects.py:65-92`): two concurrent creates can make duplicate active project names. Add normalized partial unique index or DO lock; not just a performance note.
