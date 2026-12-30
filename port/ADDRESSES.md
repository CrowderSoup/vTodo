# vTodo addresses: moving from `vtodo.crowdersoup.com` to `todo.crowder.cloud`

Per `vSuite-blood/RULES.md` ("Addresses, decided 2026-12-26"), this replaces "same hostnames" in earlier port documents.

| Now | New |
|---|---|
| `https://vtodo.crowdersoup.com` (web, API, OAuth issuer, MCP metadata root) | `https://todo.crowder.cloud` |
| `https://mcp.vtodo.crowdersoup.com/mcp` (MCP host) | `https://todo.crowder.cloud/mcp` (MCP path on new host) |

The same Worker answers at **both** hostnames. Old addresses stay for years. Names come from settings (`ALLOWED_HOSTS`, `VTODO_PUBLIC_URL`/`VTODO_API_URL`, new `VTODO_OLD_ORIGIN`/`VTODO_MCP_PUBLIC_URLS` aliases, `CSRF_TRUSTED_ORIGINS` includes both origins), never hardcoded in logic.

- **Redirect** group: pages a person opens (GET/HEAD of full HTML pages) at the old host answer with a **temporary** 302/307 (keep path and query unchanged) to the same path+query on `https://todo.crowder.cloud` until the old server is retired, then permanent. The new host serves the page normally. HTMX/partial GETs (`HX-Request`/XHR, forms, JSON, HTML fragments) are in **answer at both** so an already-open old page does not lose its old-host session/CSRF or get redirected on XHR; a plain browser navigation to a full page redirects.
- **Answer at both**: every program endpoint at the old host (and old MCP host where it existed) answers directly, with **no host redirect**: API, MCP, OAuth/token/device/registration/metadata, calendar/ICS exports, attachment uploads/downloads, `/.well-known/`, health, all non-GET methods, all HTMX/partial/form mutations, static assets/browser JS/CSS/fonts/video. Old and new hosts each have their own cookies, CSRF tokens and Origin checks (`Cookie` host-only, no shared `Domain=.crowder.cloud`; `Origin`/`Referer`/CSRF trusted origins include both; a session on one host is not a session on the other). Signed/emailed links already out keep working: old-host `/waitlist/confirm/<token>/` is GET HTML (redirects to new same path+query; signed token is host-independent and `SECRET_KEY` unchanged), new emails use the new origin.
- Old MCP host `mcp.vtodo.crowdersoup.com` keeps old behavior: `/mcp`, `/mcp/`, `/.well-known/oauth-protected-resource*` and `/up` answer; every other path on that host is 404 plain text with no redirect. New host `todo.crowder.cloud` serves `/mcp`, `/mcp/`, `/.well-known/oauth-protected-resource*`, `/up` (plain), `/.well-known/assetlinks.json`, `/up/` (Django-style OK), static, web and API. Old main host `/mcp` remains 404 (it was not an MCP host before) unless tested otherwise; old/new MCP clients use old MCP host or new main `/mcp`.

## 1. Route sorting (all 180 resolver paths + non-pattern paths)

### 1.1 Redirect at the old host to the new host (GET/HEAD full HTML pages/navigation only; keep path+query)

- `/`
- `/waitlist/`
- `/waitlist/confirm/<str:token>/`
- `/login/`
- `/home/`
- `/board/`
- `/list/`
- `/projects/<int:pk>/`
- `/my-work/`
- `/calendar/`
- `/settings/`
- `/settings/import/`
- `/settings/board/`
- `/settings/api/`
- `/settings/calendar/`
- `/workspaces/<int:pk>/`
- `/workspaces/<int:pk>/inbox/`
- `/workspaces/new/`
- `/admin-panel/`

Notes: `/waitlist/` POST (form) is answer-at-both, GET redirects (old `/waitlist/` 302 new `/waitlist/` 302 `/#waitlist`); `/login/` POST is 405 at both, GET redirects; `/settings/` and `/settings/import/` GET redirect, their POST forms answer at both; `/workspaces/new/` GET redirect, POST answer at both; `/home/`, `/projects/<pk>/`, `/workspaces/<pk>/`, `/workspaces/<pk>/inbox/` are redirecting navigation routes and redirect host first then keep their own 302/204 behavior on new; `GET /o/authorize/`, `/o/device/` and `/api/docs|redoc` are NOT in this group (OAuth/API endpoints answer at both; no redirect, preserving state/cookies and client expectations). `/admin-panel/` is vTodo's own siteadmin page (sign-up mode, invites, waitlist), not Django admin, and stays exactly as today: GET redirects old→new; its POST forms `/admin-panel/signup-mode/` and `/admin-panel/invites/` answer at both. vTodo mounts no Django admin site, so no Django admin route is dropped. Never redirect `HEAD`/`GET` program endpoints, `/.well-known/*`, `/up*`, `/static/*`, API, MCP or anything with Authorization/upload/stream.

### 1.2 Answer at both old and new hosts, no redirect (program/API/OAuth/MCP/partials/forms/static/health)

- `/up/`
- `/.well-known/assetlinks.json`
- `/login/logout/`
- `/board/filter/`
- `/board/filter/add-tag/`
- `/board/filter/exclude-tag/`
- `/board/filters/save/`
- `/board/filters/<int:pk>/load/`
- `/board/filters/<int:pk>/delete/`
- `/board/lanes/<str:lane_key>/hide/`
- `/board/archive-done/`
- `/board/tasks/reorder/`
- `/board/tasks/create/`
- `/board/tasks/<int:pk>/update/`
- `/board/tasks/<int:pk>/move/`
- `/board/tasks/<int:pk>/delete/`
- `/board/tasks/<int:pk>/workspace/`
- `/board/tasks/<int:pk>/`
- `/board/tasks/<int:pk>/edit/`
- `/board/tasks/<int:pk>/panel/`
- `/board/tasks/panel/create/`
- `/board/tasks/<int:pk>/panel/edit/`
- `/board/tasks/<int:pk>/panel/update/`
- `/board/tasks/<int:pk>/dependencies/`
- `/board/tasks/<int:pk>/comments/`
- `/board/tasks/<int:pk>/comments/<int:comment_pk>/delete/`
- `/tasks/<int:pk>/attachments/start/`
- `/tasks/<int:pk>/attachments/finish/`
- `/tasks/<int:pk>/attachments/<int:attachment_pk>/`
- `/tasks/<int:pk>/attachments/<int:attachment_pk>/delete/`
- `/list/layout/`
- `/list/groups/toggle/`
- `/list/bulk/`
- `/list/move-workspace/`
- `/projects/new/`
- `/projects/<int:pk>/edit/`
- `/projects/<int:pk>/archive/`
- `/projects/<int:pk>/delete/`
- `/my-work/later/`
- `/my-work/tasks/<int:pk>/complete/`
- `/calendar/undated/`
- `/calendar/tasks/<int:pk>/reschedule/`
- `/settings/export.ics`
- `/settings/statuses/<int:pk>/color/`
- `/settings/fields/`
- `/settings/fields/preset/`
- `/settings/fields/<int:pk>/`
- `/settings/fields/<int:pk>/move/`
- `/settings/fields/<int:pk>/delete/`
- `/settings/saved-views/<int:pk>/delete/`
- `/settings/api-token/`
- `/settings/api-token/regenerate/`
- `/settings/devices/<int:pk>/revoke/`
- `/settings/apps/<int:pk>/revoke/`
- `/settings/agents/create/`
- `/settings/agents/<int:pk>/rename/`
- `/settings/agents/<int:pk>/token/`
- `/settings/agents/<int:pk>/delete/`
- `/workspaces/switch/`
- `/workspaces/fold/`
- `/workspaces/members/add/`
- `/workspaces/members/<int:pk>/role/`
- `/workspaces/members/<int:pk>/remove/`
- `/integrations/google-calendar/connect/`
- `/integrations/google-calendar/callback/`
- `/integrations/google-calendar/disconnect/`
- `/.well-known/oauth-authorization-server`
- `/.well-known/oauth-authorization-server/<path:issuer_path>`
- `/.well-known/oauth-protected-resource`
- `/.well-known/oauth-protected-resource/<path:resource_path>`
- `/o/device-authorization/`
- `/o/token/`
- `/o/device/`
- `/o/device-confirm/<slug:client_id>/<slug:user_code>`
- `/o/device-grant-status/<slug:client_id>/<slug:user_code>`
- `/o/register/`
- `/o/register/<str:client_id>/`
- `/o/.well-known/oauth-authorization-server`
- `/o/.well-known/oauth-authorization-server/<path:issuer_path>`
- `/o/.well-known/oauth-protected-resource`
- `/o/.well-known/oauth-protected-resource/<path:resource_path>`
- `/o/authorize/`
- `/o/revoke_token/`
- `/o/introspect/`
- `/o/authorized_tokens/`
- `/o/authorized_tokens/<slug:pk>/delete/`
- `/o/\\.well-known/openid-configuration/?`
- `/o/.well-known/jwks.json`
- `/o/userinfo/`
- `/o/logout/`
- `/api/v1/me/`
- `/api/v1/auth/google/`
- `/api/v1/auth/sign-out/`
- `/api/v1/mcp/whoami/`
- `/api/v1/tasks/`
- `/api/v1/tasks/claim-next/`
- `/api/v1/tasks/export/`
- `/api/v1/tasks/import/`
- `/api/v1/tasks/move-workspace/`
- `/api/v1/tasks/reorder/`
- `/api/v1/tasks/(?P<pk>[^/.]+)/`
- `/api/v1/tasks/(?P<pk>[^/.]+)/activity/`
- `/api/v1/tasks/(?P<pk>[^/.]+)/attachments/`
- `/api/v1/tasks/(?P<pk>[^/.]+)/attachments/finish/`
- `/api/v1/tasks/(?P<pk>[^/.]+)/attachments/start/`
- `/api/v1/tasks/(?P<pk>[^/.]+)/blocked-by/`
- `/api/v1/tasks/(?P<pk>[^/.]+)/blocks/`
- `/api/v1/tasks/(?P<pk>[^/.]+)/claim/`
- `/api/v1/tasks/(?P<pk>[^/.]+)/comments/`
- `/api/v1/tasks/(?P<pk>[^/.]+)/move/`
- `/api/v1/tasks/(?P<pk>[^/.]+)/release/`
- `/api/v1/tasks/(?P<pk>[^/.]+)/blocked-by/(?P<other_pk>\\d+)/`
- `/api/v1/tasks/(?P<pk>[^/.]+)/blocks/(?P<other_pk>\\d+)/`
- `/api/v1/statuses/`
- `/api/v1/statuses/(?P<slug>[^/.]+)/`
- `/api/v1/comments/(?P<pk>[^/.]+)/`
- `/api/v1/workspaces/`
- `/api/v1/projects/`
- `/api/v1/projects/(?P<pk>[^/.]+)/`
- `/api/v1/agents/`
- `/api/v1/fields/`
- `/api/v1/assignees/`
- `/api/v1/attachments/(?P<pk>[^/.]+)/`
- `/api/v1/attachments/(?P<pk>[^/.]+)/download/`
- `/api/v1/`
- `/api/schema/`
- `/api/docs/`
- `/api/redoc/`

- `/admin-panel/signup-mode/`
- `/admin-panel/invites/`
Plus paths served outside Django's resolver (same Worker):
- `GET /up/` and new-host `/up` (plain `OK`), old MCP host `/up` & `/up/`, `GET /.well-known/assetlinks.json` on **both** `vtodo.crowdersoup.com` and `todo.crowder.cloud` (no redirect; same JSON/fingerprints, cache 3600).
- `GET /static/**` (all browser JS/CSS/fonts/landing images/video; Range requests for `/static/landing/blocked.mp4`) answer at both old and new origins with no redirect, same URLs/cache headers (cached old HTML/assets/Android/links keep working). `manifest.json` is relative; start_url `/` follows host.
- MCP host paths: old `mcp.vtodo.crowdersoup.com` and new `todo.crowder.cloud`: `/mcp`, `/mcp/`, `/.well-known/oauth-protected-resource` and `/.well-known/oauth-protected-resource/mcp` (and path suffix forms), CORS preflight `OPTIONS`; old MCP host `/up`/`/up/`; all no redirect, stateless JSON-RPC, same tool schemas/names.
- OAuth metadata/root/o paths: all `/.well-known/oauth-authorization-server*`, `/.well-known/oauth-protected-resource*`, `o/.well-known/*`, `/o/authorize/`, `/o/token/`, `/o/device-authorization/`, `/o/device/`, `/o/register/`, `/o/register/<client_id>/`, `/o/revoke_token/`, `/o/introspect/`, `/o/userinfo/`, `/o/logout/`, `/o/authorized_tokens/*`, device-confirm/device-grant-status disabled routes: answer both (see §2 for per-host issuer/resource). `/o/applications/*` is removed: every address and method under it answers 404 at both hosts (RULES.md Decided 2026-12-26: vJournal's `/o/applications/*` goes, applied to vTodo; `/o/register/`, authorize, token, device flow and existing apps/tokens keep working).
- API format suffixes (`.<format>` for all 31 DRF aliases) and `/api/schema/`, `/api/docs/`, `/api/redoc/`: answer both; JSON `download_url` and absolute URLs in responses are built from the host that was asked (old request → old absolute URL; new request → new absolute URL).
- `GET /settings/export.ics`, API/MCP export/import, attachment start/finish/download/delete, `GET/POST /api/v1/auth/google/`, `/api/v1/auth/sign-out/`, `/api/v1/mcp/whoami/`, `/api/v1/me/`, all API: answer both, never redirect.
- Legacy routes removed by owner decisions: only the old web sign-in with Google/Pocket ID — the allauth web sign-in/account pages mounted for those provider flows, replaced by Antigen. `/admin-panel/*` is vTodo's own siteadmin page and stays. Removed routes answer identically at both hosts with 404/removed (never old→new host redirect):
- `/accounts/login/`
- `/accounts/logout/`
- `/accounts/inactive/`
- `/accounts/signup/`
- `/accounts/reauthenticate/`
- `/accounts/email/`
- `/accounts/confirm-email/`
- `/accounts/password/change/`
- `/accounts/password/set/`
- `/accounts/password/reset/`
- `/accounts/login/code/confirm/`
- `/accounts/confirm-email/(?P<key>[-:\\w]+)/`
- `/accounts/password/reset/key/done/`
- `/accounts/password/reset/key/(?P<uidb36>[0-9A-Za-z]+)-(?P<key>.+)/`
- `/accounts/password/reset/done/`
- `/accounts/3rdparty/login/cancelled/`
- `/accounts/3rdparty/login/error/`
- `/accounts/3rdparty/signup/`
- `/accounts/3rdparty/`
- `/accounts/social/login/cancelled/`
- `/accounts/social/login/error/`
- `/accounts/social/signup/`
- `/accounts/social/connections/`
- `/accounts/google/login/`
- `/accounts/google/login/callback/`
- `/accounts/google/login/token/`
  plus conditional OIDC routes `/accounts/oidc/<provider_id>/login/` and `/accounts/oidc/<provider_id>/login/callback/` when OIDC was configured. `/api/v1/auth/google/` (GET/POST) is NOT removed (installed Android until it moves to Antigen; see ADDRESSES.md §4/§5 and HARD-PARTS §10); the Google Calendar routes stay and answer both.

## 2. OAuth issuer, resource and metadata per host; tests for old tokens at both

`issuer` and `resource` are per **request host**, not one global env:

| Request host/path | Issuer (`issuer` in metadata / `iss`) | Resource (`resource` in metadata) |
|---|---|---|
| `https://vtodo.crowdersoup.com/...` | `https://vtodo.crowdersoup.com/o` | MCP metadata on old host/old MCP host: `https://mcp.vtodo.crowdersoup.com/mcp`; API resource/audience prefix: `https://vtodo.crowdersoup.com/api/v1/` |
| `https://todo.crowder.cloud/...` | `https://todo.crowder.cloud/o` | MCP: `https://todo.crowder.cloud/mcp`; API resource/audience prefix: `https://todo.crowder.cloud/api/v1/` |
| `https://mcp.vtodo.crowdersoup.com/...` | Protected-resource metadata `authorization_servers`: `["https://vtodo.crowdersoup.com/o"]` (asked host's metadata; old tokens also work with new issuer) | Resource: `https://mcp.vtodo.crowdersoup.com/mcp` |

- Metadata routes per host: `GET https://<host>/.well-known/oauth-authorization-server` (and `/o/.well-known/...`) returns that host's issuer and endpoints rooted at that host (`authorization_endpoint`, `token_endpoint`, `registration_endpoint`, `revocation_endpoint`, etc., all `https://<host>/o/...`; old host endpoints old, new host endpoints new). Protected-resource metadata on old MCP host returns old resource + old authorization server; on new main host `/mcp` returns new resource + new authorization server. Root and `/o` metadata copies both answered at both hosts (old host all say old issuer, new host all say new issuer).
- **Existing tokens, grants and registered clients survive both hosts:** issuer validation on access/refresh/authorize/token accepts both issuer origins for vTodo's own tokens; old tokens with `resource` old MCP resource are valid for new MCP resource of the same app (`https://todo.crowder.cloud/mcp`) and only that (and vice versa); old API tokens (DRF `authtoken_token`, `api_devicetoken` `vtd_`, agents) never depended on host. A token for the old resource counts for the new one **of the same app** and nothing else. Refresh tokens keep old resource/application; refresh works at old `/o/token/` and new `/o/token/`; newly minted access token may carry old/new resource but validators accept both for the same vTodo app. `vchat`/DCR clients registered before work at both authorize/token/device; client redirect URIs/rows are not rewritten; new DCR registrations use whichever host they called and metadata advertises that host.
- Validators: `is_valid_mcp_token` / `validate_api_resource_token` / token `audience` check accept {old MCP resource, new MCP resource} as equivalent for vTodo MCP app; token carrying `https://other.example/mcp` rejected at both; old API resource `https://vtodo.crowdersoup.com/api/v1/` and new `https://todo.crowder.cloud/api/v1/` tokens accepted for `/api/v1/*` at both hosts; token restricted to a third-party/other resource rejected everywhere. `WhoAmI`/MCP host accepts both resources for same app.
- **Tests (must pass at both old and new hosts):**
  1. `GET /.well-known/oauth-authorization-server` and `/o/.well-known/oauth-authorization-server` on old host returns issuer `https://vtodo.crowdersoup.com/o` and endpoints on old host; on new host returns issuer `https://todo.crowder.cloud/o` and endpoints on new host.
  2. `GET /.well-known/oauth-protected-resource[/mcp]` on old MCP host returns resource `https://mcp.vtodo.crowdersoup.com/mcp`, `authorization_servers:["https://vtodo.crowdersoup.com/o"]`; on new host returns resource `https://todo.crowder.cloud/mcp`, `authorization_servers:["https://todo.crowder.cloud/o"]`.
  3. Pre-existing access token with `resource=["https://mcp.vtodo.crowdersoup.com/mcp"]` (old) is accepted on old MCP host `/mcp` and on new host `todo.crowder.cloud/mcp` (same tools/list or tools/call 200), accepted at old/new `/api/v1/mcp/whoami/` and `/api/v1/me/`; a newly minted token with `resource=["https://todo.crowder.cloud/mcp"]` is accepted at both too.
  4. Old token for old resource is rejected for another app/resource (e.g. `resource=["https://other.example/mcp"]` or a different application id), `resource=["https://mcp.vtodo.crowdersoup.com/mcp-other"]` rejected (existing tests updated); old API resource token works at both `/api/v1/` prefixes and not at `/o/...`; new API resource token works at both.
  5. Old refresh token (from pre-move grant/app) refreshes successfully at old `/o/token/` and new `/o/token/`; refreshed access token works at both MCP paths/hosts; old `authorization_code` grant/device grant/registered Application/client secret works at both.
  6. Old `vchat` device flow: `/o/device-authorization/` metadata/verification URIs use the requested host's origin (`verification_uri` old host when asked old, new host when asked new; both paths answer at both); `verification_uri_complete` opens and approves at either origin; tokens returned work at both API hosts; existing DeviceGrants survive.
  7. Browser login cookies/CSRF/Origin are host-scoped: signing in on new host does not set a cookie valid on old host; old host POST with old Origin accepted for old CSRF token; cross-host Origin rejected for session POST; OAuth authorize/device POST responds per requested host.
  8. Old signed/emailed links: waitlist confirm old URL redirects temporarily to new URL preserving token+path and confirms; old API redirect never happens.
  9. Old host pages redirect 302/307 (not 301/308) preserving path+query; program endpoints return 200/JSON/redirect-to-third-party (Google etc.) not a host redirect; old MCP host non-MCP paths still 404.

## 3. Registered redirect URIs and hosts to add (Google Calendar and others)

- **Google Cloud OAuth web client (Google Calendar connection):** add `https://todo.crowder.cloud/integrations/google-calendar/callback/` to Authorized redirect URIs; **keep** `https://vtodo.crowdersoup.com/integrations/google-calendar/callback/` (old host answers the callback directly, preserving sessions/state/in-flight consents and old links; both callback URIs must be registered). The connect flow starts on whichever host the browser is on; state is stored in that host's session; callback on same host works. Old Google sign-in web redirect `/accounts/google/login/callback/` is no longer part of sign-in (Google/Pocket ID buttons go); keep/deprecate its Google console entry only for the installed Android Google sign-in? Android Google sign-in uses ID token, no redirect URI, needs Android OAuth client package/SHA unchanged; no new redirect URI required for Android Google.
- **Antigen app (new website sign-in):** register exact return URI `https://todo.crowder.cloud/login/callback` in Antigen (common package callback; old `/login/` GET redirects to new host before starting Antigen, so only new host needed; if common package also serves on old path add `https://vtodo.crowdersoup.com/login/callback` too; exact strings, no wildcards; Antigen has no dynamic registration). Add vTodo website as Antigen `server` app (client id/secret in Worker secrets; secret optional with PKCE S256). Old Google/Pocket ID providers/redirect URIs/apps in Antigen? Pocket ID/Google no longer used for vTodo sign-in; legacy allauth/SocialApp rows survive but no new redirects needed.
- **New Android Antigen app:** register exact return URI in Antigen for vTodo Android (`kind=device`, public no secret; e.g. `com.crowdersoup.vtodo:/oauth/callback` custom scheme, or exact HTTPS App Link `https://todo.crowder.cloud/auth/android/callback` if adding a Worker/Android route; choose one exact string and put in manifest/Antigen). Old Android Google sign-in has no redirect URI (Credential Manager ID token + `GET/POST /api/v1/auth/google/`).
- **vTodo's own OAuth provider Applications:** existing DCR clients (`oauth2_provider_application`) registered external redirect URIs (Claude, Cursor, etc.) stay unchanged; `vchat` has no redirect (device flow). Audit rows with old vTodo origins:
  `SELECT id, client_id, redirect_uris, post_logout_redirect_uris, allowed_origins FROM oauth2_provider_application WHERE redirect_uris LIKE '%crowdersoup.com%' OR post_logout_redirect_uris LIKE '%crowdersoup.com%' OR allowed_origins LIKE '%crowdersoup.com%';`
  If any first-party app callbacks point at vTodo's old host, add the equivalent new-host URI/origin in that Application row (keep old; clients may use either); do not rewrite external client callbacks. `mcp_server` OAuth redirect is external (Claude) — none to add on vTodo.
- **vUpload bucket CORS / CSP:** browser direct PUT goes to `VUPLOAD_UPLOAD_ORIGIN` bucket; bucket CORS allowed origins must include both `https://todo.crowder.cloud` and `https://vtodo.crowdersoup.com` (new pages upload from new origin; old cached pages may still upload from old). `VUPLOAD_APP_KEY`/URL unchanged; vUpload shared Worker service binding unaffected. CSP `connect-src` includes bucket + errors.crowder.cloud only (no own-host constant); CSP `img-src` https allows old/new avatars; CSP header itself same value per host.
- **Other configured origins/URLs:** `ALLOWED_HOSTS` add `todo.crowder.cloud` and keep `vtodo.crowdersoup.com`, `mcp.vtodo.crowdersoup.com`; `CSRF_TRUSTED_ORIGINS` both `https://todo.crowder.cloud` and `https://vtodo.crowdersoup.com` (do not add old MCP host for browser forms); `VJOURNAL_URL` becomes `https://journal.crowder.cloud/` (landing/app switcher link new, old vjournal link still old external if cached); landing footer `https://vpages.site/` link becomes `https://pages.crowder.cloud/` (vPages new dashboard; personal pages `<handle>.vpages.site` stay per RULES); source links `https://git.crowdersoup.com/CrowderSoup/vTodo` are repository URLs not app addresses — stay (code hosting not moved by this table); Sentry `https://errors.crowder.cloud` stays; Google/Google APIs/Apple/uvUpload external URLs stay; `Origin` lists in CORS (MCP `Access-Control-Allow-Origin: *`, OAuth DCR allowed_origins external) unchanged except app-origin allowlists add new.
- **App Links / assetlinks:** serve `/.well-known/assetlinks.json` on both `vtodo.crowdersoup.com` and `todo.crowder.cloud` (no redirect; fingerprint list `ANDROID_APP_LINK_FINGERPRINTS` same release key; never debug key). New domain cannot be verified in installed old app (manifest only old host), so new links (`https://todo.crowder.cloud/...`) stay in browser for old app; old links (`https://vtodo.crowdersoup.com/...`) keep opening old app and its saved base URL/endpoints keep working.

## 4. What the installed Android app does, and what a new version changes

- **Installed Android app today (no update required):** user entered/stored base URL, typically `https://vtodo.crowdersoup.com` (validated by `ServerUrl.kt`; `/api/v1` suffix trimmed; HTTPS required for internet names; local HTTP private LAN allowed). All API calls go to `<base>/api/v1/...` with `Authorization: Token vtd_...`; old host API endpoints answer at both with no redirect. Google sign-in: `GET /api/v1/auth/google/` and `POST /api/v1/auth/google/` on old base answer both unchanged (server keeps Google ID-token verification/DeviceToken issuance until old app retires), so sign-in/re-sign-in works. Android manifest claims `https://vtodo.crowdersoup.com` App Links paths `/`, `/home/`, `/my-work/`, `/board/`, `/list/`, `/calendar/`, `/projects/`, `/workspaces/`; `assetlinks.json` is served at old host (no redirect); old links open the app. `AppLink.parseAppLink` checks link host/port equals saved base host; links for old host vs old saved base match; links to new host open browser (old app doesn't claim new host). Telemetry trace target is only `https://vtodo\.crowdersoup\.com/.*` (old calls traced; new calls not traced until updated). Token pasted/device token works at old base; sync/notifications/widget unchanged; sign-out calls old base both.
- **New Android version needs (address part):** default/prompt base URL `https://todo.crowder.cloud` (still accepts a user-entered server URL, including old host, private local hosts as before); manifest adds `<data android:host="todo.crowder.cloud" />` with same path prefixes, **keeps old host entries** so old links still open app; `assetlinks.json` at new host serves same fingerprint; `parseAppLink` must treat `vtodo.crowdersoup.com` and `todo.crowder.cloud` as the same vTodo server pair (and match either to a saved base of either, normalizing API base to new or saved host) so both old and new links open the right task, while other hosts still return Home; update `AppLinkTest`/ServerUrl/Telemetry (`TRACE_TARGETS` include both regexes) and docs/sign-in placeholder; **also change sign-in to Antigen** (HARD-PARTS §10): replace Google Credential Manager/GCP `serverClientId` and `/api/v1/auth/google/` call with Chrome Custom Tabs OIDC authorization-code+PKCE against Antigen and `POST /api/v1/auth/antigen/ {id_token,device_name}` returning `vtd_` DeviceToken; remove Google dependency; keep token-paste fallback, `auth/sign-out`, all REST calls/`X-Workspace-Id`/sync/reminders/widget/app links; old app still works via old endpoints/host until retired. Configure Antigen return URI exact as in §3.

## 5. Absolute URLs kept in the database, notes, emails, manifests, CSP, CORS, OAuth clients and app code

| Where | What / action |
|---|---|
| `auth_account_links.issuer` (new table) | `https://id.crowder.cloud` (Antigen issuer) — this is an external identity issuer, **stays**; not rewritten with app host changes. |
| `users_user.avatar_url`, `socialaccount_socialaccount.extra_data` | Google/OIDC profile picture/name claims URLs; external provider URLs — preserve as rows; no rewrite. (Avatar images load from https allowed by CSP img-src.) |
| `emailauth_emailidentity.email`, `account_emailaddress`, `waitlist`, `siteinvite` | Emails, no host; signed waitlist tokens embed email only, paths built from current `VTODO_PUBLIC_URL`; old emailed links old host redirect/answer as §1 and verify with same `SECRET_KEY`. New emails (`VTODO_PUBLIC_URL=https://todo.crowder.cloud`) use new links. |
| `integrations_externallink.external_id/external_url/metadata`, `GoogleCalendarConnection.calendar_id` | Google Calendar IDs/event metadata; event URLs external Google Calendar if any, not vTodo host; unchanged. `refresh_token_encrypted` decrypts with same `INTEGRATIONS_ENCRYPTION_KEY`. |
| `oauth2_provider_application` (`redirect_uris`, `post_logout_redirect_uris`, `allowed_origins`, `client_id`), `oauth2_provider_*` tokens `resource`/claims | Registered client URLs/JSON kept exactly; external callbacks stay; old/new resource strings in tokens/grants are not rewritten—validators accept both old/new vTodo MCP/API resource for same app and nothing else (§2). Audit query in §3 for any old-vTodo-host first-party callback; add new equivalent if found. `vchat` Application (no redirect) stays. |
| `oauth2_provider_accesstoken.token`, `refreshtoken.token`, `token_checksum`, `authtoken_token.key`, `api_devicetoken.key_hash`, `Application.client_secret` | Tokens/hashes have no host; all must survive unchanged at both hosts (§2 tests). |
| `users_user.password`, `EmailIdentity`, `SocialAccount`/`SocialApp`/`django_site` | All rows survive; old allauth rows/provider settings may contain old provider URLs/external hosts—preserve; new Antigen uses `auth_account_links`; `django_site.domain` old value survives but new sign-in does not depend on it. |
| `tasks_task.notes`, `taskcomment.body`, `taskfield` text values, `tags` | User-written text may contain absolute old vTodo URLs; it is content, not configuration—leave as written. Old links still work (pages redirect to new; program links answer both); do not rewrite user text. |
| `siteadmin_siteinvite`, `siteadmin_sitesettings`, `waitlist_waitlistentry`, `admin-panel/*` | vTodo's own siteadmin page and waitlist/invites stay exactly as today (not Django admin); invite emails already sent contain old login URLs, old `/login/` redirects to new; invite matching by email; `SiteSettings` signup mode still gates genuinely new accounts; session rows survive but websites re-login via Antigen per RULES. |
| `attachments_attachment` / `pendingdeletion` | `file_id`/`vupload_owner` have no host; vUpload URLs/signed links external bucket stay; `VUPLOAD_URL` service binding unchanged. |
| App code/env constants | Update defaults/config for app hosts to new: `VTODO_PUBLIC_URL`/`VTODO_API_URL=https://todo.crowder.cloud`; `VTODO_MCP_PUBLIC_URL=https://todo.crowder.cloud/mcp`; authority/metadata computed per request host (old+new); `VJOURNAL_URL=https://journal.crowder.cloud/`; `ALLOWED_HOSTS` add new; `CSRF_TRUSTED_ORIGINS` both web origins; `VTODO_OLD_ORIGIN`/legacy MCP host accepted. External constants stay: Google auth/token/certs/Calendar API, `https://errors.crowder.cloud`, `https://git.crowdersoup.com/...` source links, `https://pages.crowder.cloud` (updated vPages dashboard link; personal `vpages.site` stays), `VUPLOAD_UPLOAD_ORIGIN`, Antigen `https://id.crowder.cloud`. `VTODO_MCP_PUBLIC_URL`/resource validator accepts old MCP resource as alias for new same app; `VTODO_API_URL` old issuer accepted alongside new. |
| Templates/CSP/CORS/manifests/Android | Landing canonical/OG URLs use `VTODO_PUBLIC_URL` → new; source links ribbon stay git.crowdersoup.com; vJournal/vPages links new addresses; `static/manifest.json` relative/start_url `/` works on both hosts, icons relative; CSP `connect-src` bucket + errors.crowder.cloud unchanged, same header both hosts; MCP CORS `*` unchanged; OAuth CORS `allowed_origins` external unchanged; Android manifest app links add new host keep old; `assetlinks.json` served at both; Android telemetry trace targets both; Android new base URL new, accepts old; HARD-PARTS sign-in flow Antigen. |

## 6. What not to do

- Do not serve 301/308 redirects for old host pages until the old server is retired (browsers cache them); use temporary 302/307 now.
- Do not redirect old program/OAuth/MCP/API/upload/well-known/health endpoints: clients drop `Authorization` or reject cross-host redirects.
- Do not share cookies across hosts or omit either host from CSRF/Origin checks; do not rewrite tokens/clients/rows' resource strings; do not delete old host DNS or stop serving old address for years.
- Do not add debug Android fingerprint to either assetlinks; do not remove old Android manifest host/Google endpoint before an Antigen Android release is out.
