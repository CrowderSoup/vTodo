# vTodo improvement ideas

Do not build any of these until Aaron has approved them. They are separate from BUGS.md (things the old app does clearly wrong, which the port fixes) and QUESTIONS.md (where the right answer is unclear).

1. **Add optimistic concurrency to task/project/workspace edits.** Today the web and API read→modify→write without a version, so two editors or an agent plus a person overwrite each other last-writer-wins (`apps/api/views.py:350-368`, `apps/boards/views.py:1001-1075`). Add an `ETag`/`version`/`updated_at` precondition (409 on stale write) while keeping no-header requests working as today. Helps agents and phones, and makes D1 batch replacements simpler to reason about.

2. **Make bulk and multi-step operations single atomic jobs with progress.** Row-by-row loops in list bulk actions (`apps/boards/views_move.py:131-190`), reorder (`apps/boards/views.py:669-684`, `apps/api/views.py:437-452`), workspace fold (`apps/tasks/projects.py:176-207`) and iCal import (`apps/tasks/ical_import.py:574-587`) can partially apply or time out on large data. A Durable Object/Queue job with idempotency keys and a status endpoint would give all-or-nothing or resumable results without holding HTTP requests open.

3. **Push notifications/push sync instead of every-30-minute polling for Android.** The phone polls `GET /api/v1/tasks/?open=true` (README) and sets local alarms; a small Durable Object/web push or FCM channel for task/reminder changes could shorten reminder edits while keeping the REST API unchanged. Large scope and client release needed; useful after port.

4. **Scheduled/timed tasks for agents with notification.** Claims/leases and `claim-next` work, but there is no server-side "wake agent when task becomes claimable/due" (agents poll). A Durable Object alarm or Queue message per due/lease expiry could deliver webhooks to MCP/agent owners; purely additive.

5. **ETag/HTTP caching for read-heavy board/list/calendar JSON.** Pages recompute full lanes/lists in Python per request and are a few hundred KB (gzip helps). Add conditional GET/ETag or per-workspace revision counters so clients can skip unchanged work; verify HTML byte output when cached.

6. **Better attachment pipeline without synchronous server round-trips.** API multipart reads the whole file into memory and relays to vUpload; MCP inline base64 is capped at 1 MiB and `add_attachment` decodes in process (`apps/api/views.py:632-700`, `apps/attachments/services.py:193-204`). A direct-to-bucket upload flow for API/MCP (signed start/finish already exists) plus streaming would remove memory limits; also replace `PendingDeletion` transaction-with-HTTP with a Queue (planned in HARD-PARTS) and surface retry status to admins.

7. **Expose workspace/project/field administration over the REST API and MCP.** Create/rename/delete workspaces, manage members/roles, create/edit/delete custom fields and saved views, and configure Google Calendar are web-only today (CONTRACT §3.6/3.7); agents and native apps must drop to the browser. Add endpoints with the same permission rules and MCP tools, versioned so old clients ignore them.

8. **Explicit time-zone handling for due times and iCal/Google sync.** Once QUESTIONS.md #1 decides the semantics, store a timezone or UTC instant unambiguously (e.g. `due_at` UTC plus display zone, or local wall time + user zone), and make iCal/Google/Android/web agree. This also removes the DST edge cases in recurring due dates and `date.today()` differences across processes.

9. **Richer, safer rate limiting and DCR management.** Rate limits are per-endpoint fixed-window cache counters and DCR is open to anyone (`config/settings.py:145-193`, `config/ratelimit.py`). Add a shared Cloudflare Rate Limiting/DO limiter, client registration quotas/cleanup for unused DCR apps, and an admin view of connected OAuth clients. Helps prevent MCP registration abuse without changing existing clients.

10. **Accessibility/UX polish without changing routes:** keyboard shortcuts/focus management, phone layout, clearer upload errors, and a visible "Connected apps" device/session list with last-used times (`DeviceToken.last_used_at` only hourly today). Keep markup/ids stable for existing scripts.

11. **Operational niceties:** structured job status/health page (last run, next run, failures) replacing GlitchTip heartbeat-only visibility; admin bulk invite/waitlist export (CSV) and resend; a real `/api/v1/schema` contract test in CI that fails when route/field names drift from the frozen Appendix B/C/MCP schemas.

12. **Data lifecycle tools:** account deletion flow that preserves shared workspace ownership (HARD-PARTS hand-off) and lets a person export all workspaces (today export is one workspace `.ics` only); retention policy for expired OAuth tokens/grants and revoked refresh-token families beyond reuse-protection window; cleanup of orphaned vUpload files if an outbox row is permanently failing.
