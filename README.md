# vTodo

A personal kanban-style task manager, written in [Blood](https://github.com/anomalyco/blood) and running as a Cloudflare Worker. Manage tasks in projects on a board, a list or a calendar, from the website, an Android app, a REST API or an MCP server.

## Features

- **Workspaces and projects** — a workspace is *who* sees the work (Personal is just yours; a shared workspace is the people you invite). A project is *what* the work is part of: Chores, Cars, Christmas 2026. Each has a name and a color, and can be archived. A task with no project is in its workspace's Inbox. A workspace that's really a group of your own tasks can be turned into a project (Settings → Workspace).
- **My work** — what's overdue, due today and coming up, from every workspace and project
- **Kanban board and list** — one lane per status, or one sorted, grouped list. Two buttons do the rest: **Filter** (`F` or `/`) finds a field or value as you type, searches titles on Enter, and takes several values per filter ("Priority is Critical or Normal"); **Display** switches List and Board (`V`), lays the board out in columns by status or by a field (Priority, Size, Waiting on…; dragging a card between them sets it), orders cards and rows, groups the list, and picks what each card shows. Filters and layout are kept per person
- **One set of statuses** — Backlog, To Do, In Progress, Done in every workspace, with colors you pick
- **Dependencies** — a task can block other tasks in its workspace. The task panel lists what it's **Blocked by** and what it **Blocks**, with a picker to add links (by `#number` or title) and an × to remove them. A task waiting on one that isn't done or archived shows **Blocked** on its board card, list row, My work row and calendar entry. A task can't block itself, a pair is linked once, and links can't form a loop. Links are in each change's history, and a task moved to another workspace drops the links that would cross workspaces. Over the API, tasks carry `blocked_by`, `blocks` and `is_blocked`; `POST /api/v1/tasks/{id}/blocked-by/` or `/blocks/` with `{"task": id}` adds a link and `DELETE …/{other id}/` removes it. MCP: `create_task(blocked_by=[…], blocks=[…])` and `update_task(add_blocked_by, remove_blocked_by, add_blocks, remove_blocks)`. The Android app shows them on the task page and marks blocked tasks in its lists
- **Refile tasks** — into another project or Inbox, in this workspace or another, from a task or several at once from the list; comments, files and history come along
- **Task details** — title, notes, tags, due date, completion tracking
- **Fields** — each workspace has its own task fields (Settings → Workspace → Fields): Priority (Critical / Normal / Low), Size (S / M / L) and Waiting on to start, plus presets (Planning, Household, Reading list) and your own choice, person, number, text, date and yes/no fields. A field can ask why when it's set (Waiting on does): the reason shows on the task and is posted as a comment. Filter, sort and group the board and list by them; set them over the API (`custom_fields`, `field_reasons`, `GET /api/v1/fields/`) and MCP.
- **Agents** — sub-accounts that work for you through the API (Settings → API → Agents). Assign them tasks; they poll `POST /api/v1/tasks/claim-next/` and hold each task with a renewable lease (`claim` / `release`), so two workers never pick up the same task. An agent acts in its owner's workspaces as a member at most. Your own token or OAuth sign-in can also act as one of your agents: send its id as `X-Vtodo-Act-As` (`GET /api/v1/agents/` lists them), or pass `act_as` to the MCP tools. Several Claude sessions can then share one connector, each recorded as its own agent.
- **Sign-in** — with [Antigen](https://id.crowder.cloud), an OpenID Connect provider (authorization code with PKCE)
- **Fast pages** — the server draws each page, and small parts written in Blood react in the browser, without a JavaScript framework
- **Landing page and waitlist** — signed out, `/` is the landing page. Joining the waitlist emails a signed link that works for two days, and opening it adds the address to the list. Admins see the list under Admin → Waitlist and invite people from there. Set the signup mode to invite-only for it to mean anything: while signups are open, anyone can just sign in

## How it's put together

- `worker/` — the app: website, REST API, OAuth and MCP server in one Worker, with its data in D1. See [worker/README.md](worker/README.md) for its layout, checks, settings and deploys
- `android/` — the Android app and its widget
- `assets/telemetry/` — the source of `worker/static/telemetry.js`, the browser's error reporting. `npm ci && npm run build` there rebuilds it
- `scripts/vsuite_theme.py` — copies the theme and editor vTodo shares with vJournal, or checks the copy (`--check`)
- `docs/IDEAS.md` — ideas nobody has decided on yet

## Development

You need Node 24 or newer, Python 3, Clang and Blood 0.0.28 (`worker/workspace.blood` names the version).

```bash
cd worker
export PATH="$HOME/.blood/bin:$PATH"
npm ci
npm run build
npm run check     # everything CI runs
```

A pull request that touches `worker/` is built and checked. Merging it to `main` deploys it.

## Authentication

The website signs in through Antigen (`ANTIGEN_ISSUER`, `ANTIGEN_CLIENT_ID` and the secret `ANTIGEN_CLIENT_SECRET`), which returns to `<address>/login/callback`.

The Android app signs in through Antigen too, in the browser, as a client of its own (`ANTIGEN_PHONE_CLIENT_ID`): add it in Antigen as an app on a device, returning to `com.crowdersoup.vtodo://signed-in`. The app gets an ID token from Antigen, then `POST /api/v1/auth/antigen/` checks it and returns a new API token for that phone. Each phone gets its own token, listed under Settings → API → Signed-in devices, where a lost phone can be signed out. Signing out in the app revokes its token through `POST /api/v1/auth/sign-out/`. The Settings → API token is separate and also works when pasted into the app.

### Native apps (OAuth 2.0 Device Authorization Grant)

Native apps such as vChat can sign in with the OAuth 2.0 Device Authorization Grant (RFC 8628) without asking users to paste API tokens. Only allowlisted first-party clients (vChat) may use this grant, and `device_code` is blocked in dynamic client registration. A public OAuth client (`client_id`: `vchat`, no secret, scope `tasks`) is already in the database.

1. **Request a device code** — `POST /o/device-authorization/` (`application/x-www-form-urlencoded`, rate-limited by IP):
   - Form fields: `client_id=vchat&scope=tasks`
   - Response (`200`): `device_code`, `user_code` (formatted `XXXX-XXXX`), `verification_uri` (`<VTODO_PUBLIC_URL>/o/device/`), `verification_uri_complete`, `expires_in` (`600`), and `interval` (seconds).
2. **User approves in the browser** — open `verification_uri_complete` (or visit `/o/device/` and enter `user_code`). The page requires a normal vTodo web login, shows the requesting app name, a verified-app badge, a phishing warning, the verification code, and lets the user **Approve** or **Deny** (rate-limited by user and IP).
3. **Poll for tokens** — `POST /o/token/` (`application/x-www-form-urlencoded`):
   - Form fields: `grant_type=urn:ietf:params:oauth:grant-type:device_code&device_code=<device_code>&client_id=vchat`
   - While waiting, the endpoint returns `400` with `authorization_pending` (or `slow_down` if polled faster than `interval`), `access_denied` if denied, or `expired_token` if expired.
   - Once approved, it returns `200` with `access_token` (1 hour), `refresh_token` (30 days idle expiry, rotated on each refresh), `token_type: "Bearer"`, and `scope: "tasks"`. Each approved `device_code` is single-use.
4. **Call the REST API** — send `Authorization: Bearer <access_token>` to `/api/v1/me/`, `/api/v1/tasks/`, `/api/v1/workspaces/`, `/api/v1/projects/`, and `/api/v1/assignees/` (with optional `X-Workspace-Id` header to target a shared workspace). Device-grant tokens cannot use `X-Vtodo-Act-As` and are not accepted by the MCP server. Refresh expired access tokens at `POST /o/token/` with `grant_type=refresh_token&refresh_token=<refresh_token>&client_id=vchat` and store the newly rotated `refresh_token`.

Connected apps with live refresh tokens are listed under **Settings → General → Connected apps**, where disconnecting an app revokes its access and refresh tokens immediately. Expired device grants are purged by a scheduled job.

## Android

`android/` is the app for Android 9 and newer, with a Today widget and reminders. Sign in with Antigen, or paste an API token from Settings → API. The app keeps its token in the Android Keystore and a copy of your open tasks on the phone. My work lists what is overdue, due today and coming up, and All tasks the rest. You can add, change, move, finish and remove tasks. What you tick off without a connection is sent later. If the server rejects the token, the app signs itself out and removes its copy.

Each push that changes `android/` builds a signed `vtodo.apk`, attached to the run. [android/README.md](android/README.md) has how it is put together, how to build it, and the secrets that the build needs.

## License

MIT — see [LICENSE](LICENSE).
