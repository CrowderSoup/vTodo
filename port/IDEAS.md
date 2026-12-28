# vTodo improvement ideas

Do not build any of these until Aaron has approved them. They are separate from `BUGS.md` (things the old app does clearly wrong, which the port fixes) and `QUESTIONS.md` (where the right answer is unclear).

1. **Recover deleted tasks/projects/workspaces.** A person who deletes by mistake gets an undo/trash window instead of losing the task and its history.
2. **Warn before overwriting someone else's edit.** A person editing a task or project while an agent or phone changed it sees a conflict notice and can compare/reapply, instead of silently winning last-write-wins.
3. **Push task/reminder changes to Android.** A person changes a reminder on another device and the phone updates it within seconds instead of checking every 30 minutes.
4. **Export an account's whole data (all workspaces + attachments + activity).** A person can download everything they own in one file/folder instead of one workspace `.ics`.
5. **A "Connected apps and devices" list with last-used times and one-click revoke.** A person sees which phones, agents and OAuth apps have access and can cut one off immediately.
6. **Clients send an `Idempotency-Key` for writes.** The API and MCP server already accept it: a retry with the same key returns the first answer once (ten-minute receipts). The Android app (OkHttp, no key on writes) and the MCP host/Claude (no key) do not send one, so their transport retries can still repeat a create or comment; they should send a fresh key per user action/tool call and reuse it only on retry.
7. **Reuse each Google access token within a sync, until it expires.** A sync refreshed a new access token for every event (40 token calls for 38 events in the trial), because `t23_google_cal` mints one per API call, exactly as Django does (`GoogleCalendarClient` gets a fresh token per call), so this is not a bug in the port. If approved, cache the access token with its expiry per connection for the duration of one sync (a few minutes), never across requests or in the database, and refresh only when it expires or Google answers 401.
