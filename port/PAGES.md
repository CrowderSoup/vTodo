# vTodo web pages, addresses and how to add one

Status 2026-12-28: every page, form and address is built and joined on branch `join`. What went on purpose: `/accounts/*`, `/admin/*` and `/o/applications/*` (404).

- Every operation that writes is one atomic call through the closed gate and has a receipt: from the Worker's call wrapper (`worker.js`, `callObject`), or its own for the web actions (`t01_web_receipt_key`: person, operation and the whole request, looked up after the sign-in check, kept for ten minutes). `tools/gen_gate.mjs` finds the writers in the code and refuses a new one that is neither.
- `dev/check_links.py` asks every address of Django's resolver on both sides and walks all pages as every person: links, forms, HTMX, `data-*` addresses and what the scripts name.
- A web form may come as `multipart/form-data` too: read it with `t19_form_text`.
- Never build `IN (?, ?, …)` from a list: SQLite in the object takes 100 bound values. Use `json_each(?)`.

## How to add a web page

1. Pick the owning package below and create only its prefixed files (for example `app/t20_calendar.blood`); never edit another package's files. Read `../vSuite-blood/RULES.md` and `port/CONTRACT.md` first.

2. Add the route in `worker/app/t03_route.blood` (or the package's `tNN_route` called from it) with Django's method, login redirect (`t19_login_redirect`/session cookie), CSRF (`t19_csrf_check` + `t19_csrf_forbidden`), and old-host answer-list rule in `t03_policy` (full pages redirect at the old host; forms/partials/API answer at both).

3. For a rendered page, do **one** object call per request: add the page kind/data to `t19_web_page` in `worker/app/t19_web_store.blood` (or a slice `@artery.atomic` op that calls the same context helpers) returning only what this person may see (visible workspaces/projects/tasks/fields/statuses/saved views and session settings); render the exact Django template in the Worker with `t19_frame_page`, `t19_html_response` / `t19_partial_response`, and `t19_hx_trigger*`/`t19_go` for HTMX headers.

4. Add one line `("<name>", "<path>")` to `PAGES` in `worker/dev/check_pages.py` (or `PUBLIC_PATHS` for a public address). It is compared for every person (owner, member, viewer, outsider, agent, signed out), screenshotted at phone/laptop/1920 in light/dark, and included in the marker leak test automatically. Add a seed marker/state in `worker/dev/seed_pages.py` only if the page needs a new leak assertion or session filter state.

5. Run `python3 worker/dev/check_pages.py` (starts its own throwaway Postgres on a free port with `--rm` and fixed clock; cleans up). Update this table if an address was added or moved between packages.

### What `check_pages.py` enforces

`check_pages.py` starts a throwaway PostgreSQL container (own name, free port, `--rm`, tmpfs, removed in `finally`), runs Django, seeds the same made-up rows (2,008 tasks, 5 users, fixed clock 2026-11-01T07:45:00Z near Denver midnight/DST change; people in America/Denver, Europe/Berlin, Asia/Tokyo, Pacific/Honolulu), exports with `move/export.py` into the Worker, compares status/headers/HTML for every address × six people in one table plus public/static routes, runs the private-marker leak test over pages, HTMX-request variants and headers, and pixel-compares phone/laptop/1920 screenshots in light and dark. Allowed differences are printed as one reasoned list; anything else fails.

## Complete web addresses (180 Django patterns + static, ASGI MCP and DRF format aliases)

### Package: web-core-board-list — Frame, static/PWA/asset links, auth page shell, Board and List (built)

Owned files: `worker/worker.js`, `worker/cloudflare.config.ts`, `worker/tools/static.mjs`, `worker/static/**`, `worker/app/t03_*.blood`, `worker/app/t19_*.blood`, `worker/dev/check_pages.py`, `worker/dev/seed_pages.py`, `worker/dev/serve_pages.mjs`, `worker/dev/check_t03.mjs`

| URL pattern | Django view |
|---|---|
| `/up/` | `config.urls.<lambda>` |
| `/.well-known/assetlinks.json` | `config.app_links.assetlinks` |
| `/login/` | `apps.accounts.views.LoginView` |
| `/login/logout/` | `apps.accounts.views.LogoutView` |
| `/home/` | `apps.users.views.HomeView` |
| `/board/` | `apps.boards.views.BoardView` |
| `/board/filter/` | `apps.boards.views.BoardFilterView` |
| `/board/filter/add-tag/` | `apps.boards.views.BoardFilterAddTagView` |
| `/board/filter/exclude-tag/` | `apps.boards.views.BoardFilterExcludeTagView` |
| `/board/filters/save/` | `apps.boards.views.SavedFilterSaveView` |
| `/board/filters/<int:pk>/load/` | `apps.boards.views.SavedFilterLoadView` |
| `/board/filters/<int:pk>/delete/` | `apps.boards.views.SavedFilterDeleteView` |
| `/board/lanes/<str:lane_key>/hide/` | `apps.boards.views.LaneHideView` |
| `/board/archive-done/` | `apps.boards.views.BoardArchiveDoneView` |
| `/board/tasks/reorder/` | `apps.boards.views.TaskReorderView` |
| `/board/tasks/create/` | `apps.boards.views.TaskCreateView` |
| `/board/tasks/<int:pk>/update/` | `apps.boards.views.TaskUpdateView` |
| `/board/tasks/<int:pk>/move/` | `apps.boards.views.TaskMoveView` |
| `/board/tasks/<int:pk>/delete/` | `apps.boards.views.TaskDeleteView` |
| `/board/tasks/<int:pk>/workspace/` | `apps.boards.views_move.TaskWorkspaceView` |
| `/board/tasks/<int:pk>/` | `apps.boards.views.TaskDetailView` |
| `/board/tasks/<int:pk>/edit/` | `apps.boards.views.TaskEditView` |
| `/board/tasks/<int:pk>/panel/` | `apps.boards.views.TaskPanelView` |
| `/board/tasks/panel/create/` | `apps.boards.views.TaskPanelCreateView` |
| `/board/tasks/<int:pk>/panel/edit/` | `apps.boards.views.TaskPanelEditView` |
| `/board/tasks/<int:pk>/panel/update/` | `apps.boards.views.TaskPanelUpdateView` |
| `/board/tasks/<int:pk>/dependencies/` | `apps.boards.views.TaskDependencyView` |
| `/board/tasks/<int:pk>/comments/` | `apps.boards.views.TaskCommentCreateView` |
| `/board/tasks/<int:pk>/comments/<int:comment_pk>/delete/` | `apps.boards.views.TaskCommentDeleteView` |
| `/list/` | `apps.boards.views_list.ListView` |
| `/list/layout/` | `apps.boards.views_list.ListLayoutView` |
| `/list/groups/toggle/` | `apps.boards.views_list.ListGroupToggleView` |
| `/list/bulk/` | `apps.boards.views_move.ListBulkView` |
| `/list/move-workspace/` | `apps.boards.views_move.ListMoveWorkspaceView` |
| `/static/<path>` | `WhiteNoiseMiddleware` (static files; not a URL pattern) |

### Package: web-pages-settings — My work, Calendar, Projects, Workspaces, attachments pages, settings shells/actions, Google Calendar integration

Owned files: `worker/app/t20_*.blood` (`t20_today`, `t20_calendar`, `t20_projects_pages`, `t20_workspaces_pages`, `t20_attachments_pages`, tests), `worker/app/t21_*.blood` (`t21_settings_pages`, `t21_settings_api`, `t21_settings_board`, `t21_admin_commands`, tests), `worker/dev/check_t20.py`, `worker/dev/check_t21.py`

| URL pattern | Django view |
|---|---|
| `/tasks/<int:pk>/attachments/start/` | `apps.attachments.views.AttachmentStartView` |
| `/tasks/<int:pk>/attachments/finish/` | `apps.attachments.views.AttachmentFinishView` |
| `/tasks/<int:pk>/attachments/<int:attachment_pk>/` | `apps.attachments.views.AttachmentDownloadView` |
| `/tasks/<int:pk>/attachments/<int:attachment_pk>/delete/` | `apps.attachments.views.AttachmentDeleteView` |
| `/projects/new/` | `apps.boards.views_projects.ProjectCreateView` |
| `/projects/<int:pk>/` | `apps.boards.views_projects.OpenProjectView` |
| `/projects/<int:pk>/edit/` | `apps.boards.views_projects.ProjectUpdateView` |
| `/projects/<int:pk>/archive/` | `apps.boards.views_projects.ProjectArchiveView` |
| `/projects/<int:pk>/delete/` | `apps.boards.views_projects.ProjectDeleteView` |
| `/my-work/` | `apps.boards.views_my_work.MyWorkView` |
| `/my-work/later/` | `apps.boards.views_my_work.LaterView` |
| `/my-work/tasks/<int:pk>/complete/` | `apps.boards.views_my_work.MyWorkCompleteView` |
| `/calendar/` | `apps.boards.views_calendar.CalendarView` |
| `/calendar/undated/` | `apps.boards.views_calendar.UndatedView` |
| `/calendar/tasks/<int:pk>/reschedule/` | `apps.boards.views_calendar.TaskRescheduleView` |
| `/settings/` | `apps.users.views.SettingsGeneralView` |
| `/settings/export.ics` | `apps.users.views.TaskExportView` |
| `/settings/import/` | `apps.users.views.TaskImportView` |
| `/settings/board/` | `apps.users.views.SettingsBoardView` |
| `/settings/api/` | `apps.users.views.SettingsApiView` |
| `/settings/calendar/` | `apps.users.views.SettingsCalendarView` |
| `/settings/statuses/<int:pk>/color/` | `apps.users.views.TaskStatusColorUpdateView` |
| `/settings/fields/` | `apps.users.views.FieldCreateView` |
| `/settings/fields/preset/` | `apps.users.views.FieldPresetView` |
| `/settings/fields/<int:pk>/` | `apps.users.views.FieldUpdateView` |
| `/settings/fields/<int:pk>/move/` | `apps.users.views.FieldMoveView` |
| `/settings/fields/<int:pk>/delete/` | `apps.users.views.FieldDeleteView` |
| `/settings/saved-views/<int:pk>/delete/` | `apps.users.views.SavedViewDeleteView` |
| `/settings/api-token/` | `apps.users.views.ApiTokenView` |
| `/settings/api-token/regenerate/` | `apps.users.views.ApiTokenRegenerateView` |
| `/settings/devices/<int:pk>/revoke/` | `apps.users.views.DeviceTokenRevokeView` |
| `/settings/apps/<int:pk>/revoke/` | `apps.users.views.OAuthAppRevokeView` |
| `/settings/agents/create/` | `apps.users.views.AgentCreateView` |
| `/settings/agents/<int:pk>/rename/` | `apps.users.views.AgentRenameView` |
| `/settings/agents/<int:pk>/token/` | `apps.users.views.AgentTokenView` |
| `/settings/agents/<int:pk>/delete/` | `apps.users.views.AgentDeleteView` |
| `/workspaces/switch/` | `apps.workspaces.views.SwitchWorkspaceView` |
| `/workspaces/<int:pk>/` | `apps.boards.views_projects.OpenWorkspaceView` |
| `/workspaces/<int:pk>/inbox/` | `apps.boards.views_projects.OpenInboxView` |
| `/workspaces/fold/` | `apps.workspaces.views.FoldWorkspaceView` |
| `/workspaces/new/` | `apps.workspaces.views.CreateWorkspaceView` |
| `/workspaces/members/add/` | `apps.workspaces.views.MemberAddView` |
| `/workspaces/members/<int:pk>/role/` | `apps.workspaces.views.MemberRoleView` |
| `/workspaces/members/<int:pk>/remove/` | `apps.workspaces.views.MemberRemoveView` |
| `/integrations/google-calendar/connect/` | `apps.integrations.views.GoogleCalendarConnectView` |
| `/integrations/google-calendar/callback/` | `apps.integrations.views.GoogleCalendarCallbackView` |
| `/integrations/google-calendar/disconnect/` | `apps.integrations.views.GoogleCalendarDisconnectView` |

### Package: public-accounts-admin — Landing, waitlist, legacy allauth account routes (removed to 404, T05/T03), siteadmin `/admin-panel/*`

Owned files: `worker/app/t05_*.blood` (login/logout already; legacy removal in `t03_route.blood`), `worker/app/t22_*.blood` (`t22_landing`, `t22_waitlist`, `t22_siteadmin`, `t22_mail`, `t22_invites`, tests), `worker/dev/check_t22.py`

| URL pattern | Django view |
|---|---|
| `/` | `apps.waitlist.views.LandingView` |
| `/waitlist/` | `apps.waitlist.views.JoinView` |
| `/waitlist/confirm/<str:token>/` | `apps.waitlist.views.ConfirmView` |
| `/accounts/login/` | `allauth.account.views.LoginView` |
| `/accounts/logout/` | `allauth.account.views.LogoutView` |
| `/accounts/inactive/` | `allauth.account.views.AccountInactiveView` |
| `/accounts/signup/` | `allauth.account.views.SignupView` |
| `/accounts/reauthenticate/` | `allauth.account.views.ReauthenticateView` |
| `/accounts/email/` | `allauth.account.views.EmailView` |
| `/accounts/confirm-email/` | `allauth.account.views.email_verification_sent` |
| `/accounts/password/change/` | `allauth.account.views.PasswordChangeView` |
| `/accounts/password/set/` | `allauth.account.views.PasswordSetView` |
| `/accounts/password/reset/` | `allauth.account.views.PasswordResetView` |
| `/accounts/login/code/confirm/` | `allauth.account.views.ConfirmLoginCodeView` |
| `/accounts/^confirm-email/(?P<key>[-:\w]+)/$` | `allauth.account.views.ConfirmEmailView` |
| `/accounts/password/reset/key/done/` | `allauth.account.views.PasswordResetFromKeyDoneView` |
| `/accounts/^password/reset/key/(?P<uidb36>[0-9A-Za-z]+)-(?P<key>.+)/$` | `allauth.account.views.PasswordResetFromKeyView` |
| `/accounts/password/reset/done/` | `allauth.account.views.PasswordResetDoneView` |
| `/accounts/3rdparty/login/cancelled/` | `allauth.socialaccount.views.LoginCancelledView` |
| `/accounts/3rdparty/login/error/` | `allauth.socialaccount.views.LoginErrorView` |
| `/accounts/3rdparty/signup/` | `allauth.socialaccount.views.SignupView` |
| `/accounts/3rdparty/` | `allauth.socialaccount.views.ConnectionsView` |
| `/accounts/social/login/cancelled/` | `django.views.generic.base.RedirectView` |
| `/accounts/social/login/error/` | `django.views.generic.base.RedirectView` |
| `/accounts/social/signup/` | `django.views.generic.base.RedirectView` |
| `/accounts/social/connections/` | `django.views.generic.base.RedirectView` |
| `/accounts/google/login/` | `allauth.socialaccount.providers.oauth2.views.view` |
| `/accounts/google/login/callback/` | `allauth.socialaccount.providers.oauth2.views.view` |
| `/accounts/google/login/token/` | `allauth.socialaccount.providers.google.views.LoginByTokenView` |
| `/admin-panel/` | `apps.siteadmin.views.DashboardView` |
| `/admin-panel/signup-mode/` | `apps.siteadmin.views.SignupModeUpdateView` |
| `/admin-panel/invites/` | `apps.siteadmin.views.SiteInviteCreateView` |

### Package: oauth-server — OAuth 2.1 authorization server, metadata, DCR, device flow

Owned files: `worker/app/t06_*.blood` (`t06_oauth`, `t06_routes`, `t06_oauth_clients`, `t06_oauth_authorize`, `t06_oauth_token`, `t06_oauth_meta`, `t06_oauth_dcr`, tests), `worker/app/t07_*.blood` (`t07_device`, `t07_device_pages`, `t07_device_token`, tests), `worker/dev/check_t06.py`, `worker/dev/check_t07.py`

| URL pattern | Django view |
|---|---|
| `/.well-known/oauth-authorization-server` | `oauth2_provider.views.metadata.OAuthServerMetadataView` |
| `/.well-known/oauth-authorization-server/<path:issuer_path>` | `oauth2_provider.views.metadata.OAuthServerMetadataView` |
| `/.well-known/oauth-protected-resource` | `oauth2_provider.views.metadata.OAuthProtectedResourceMetadataView` |
| `/.well-known/oauth-protected-resource/<path:resource_path>` | `oauth2_provider.views.metadata.OAuthProtectedResourceMetadataView` |
| `/o/device-authorization/` | `apps.api.device_oauth.NativeDeviceAuthorizationView` |
| `/o/token/` | `apps.api.device_oauth.NativeTokenView` |
| `/o/device/` | `apps.api.device_oauth.DeviceVerificationView` |
| `/o/device-confirm/<slug:client_id>/<slug:user_code>` | `apps.api.device_oauth.device_route_disabled` |
| `/o/device-grant-status/<slug:client_id>/<slug:user_code>` | `apps.api.device_oauth.device_route_disabled` |
| `/o/register/` | `apps.api.device_oauth.VtodoDCRView` |
| `/o/register/<str:client_id>/` | `apps.api.device_oauth.VtodoDCRManagementView` |
| `/o/.well-known/oauth-authorization-server` | `oauth2_provider.views.metadata.OAuthServerMetadataView` |
| `/o/.well-known/oauth-authorization-server/<path:issuer_path>` | `oauth2_provider.views.metadata.OAuthServerMetadataView` |
| `/o/.well-known/oauth-protected-resource` | `oauth2_provider.views.metadata.OAuthProtectedResourceMetadataView` |
| `/o/.well-known/oauth-protected-resource/<path:resource_path>` | `oauth2_provider.views.metadata.OAuthProtectedResourceMetadataView` |
| `/o/authorize/` | `oauth2_provider.views.base.AuthorizationView` |
| `/o/revoke_token/` | `oauth2_provider.views.base.RevokeTokenView` |
| `/o/introspect/` | `oauth2_provider.views.introspect.IntrospectTokenView` |
| `/o/applications/` | `oauth2_provider.views.application.ApplicationList` |
| `/o/applications/register/` | `oauth2_provider.views.application.ApplicationRegistration` |
| `/o/applications/<slug:pk>/` | `oauth2_provider.views.application.ApplicationDetail` |
| `/o/applications/<slug:pk>/delete/` | `oauth2_provider.views.application.ApplicationDelete` |
| `/o/applications/<slug:pk>/update/` | `oauth2_provider.views.application.ApplicationUpdate` |
| `/o/authorized_tokens/` | `oauth2_provider.views.token.AuthorizedTokensListView` |
| `/o/authorized_tokens/<slug:pk>/delete/` | `oauth2_provider.views.token.AuthorizedTokenDeleteView` |
| `/o/^\.well-known/openid-configuration/?$` | `oauth2_provider.views.oidc.ConnectDiscoveryInfoView` |
| `/o/.well-known/jwks.json` | `oauth2_provider.views.oidc.JwksInfoView` |
| `/o/userinfo/` | `oauth2_provider.views.oidc.UserInfoView` |
| `/o/logout/` | `oauth2_provider.views.oidc.RPInitiatedLogoutView` |
| `/o/applications/*` | removed by owner decision: 404 at both hosts (rows above list Django views for reference) |

### Package: apis-mcp — REST API v1 + format suffixes, schema/docs, MCP transport

Owned files: `worker/app/t10_*.blood`, `t11_*.blood`, `t12_*.blood`, `t15_*.blood`, `t16_*.blood`, `t14_attachments_api.blood`, `t17_*.blood`/`t18_*.blood` (MCP), `worker/dev/compare_api.mjs`, `worker/dev/check_fixes.mjs`, `worker/dev/prove.mjs`, `worker/dev/check_t17.py`/`check_t18.py`

| URL pattern | Django view |
|---|---|
| `/api/v1/me/` | `apps.api.views.MeView` |
| `/api/v1/auth/google/` | `apps.api.views.GoogleSignInView` |
| `/api/v1/auth/sign-out/` | `apps.api.views.SignOutView` |
| `/api/v1/mcp/whoami/` | `apps.api.views.WhoAmIView` |
| `/api/v1/tasks/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/claim-next/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/export/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/import/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/move-workspace/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/reorder/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/(?P<pk>[/.]+)/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/(?P<pk>[/.]+)/activity/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/(?P<pk>[/.]+)/attachments/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/(?P<pk>[/.]+)/attachments/finish/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/(?P<pk>[/.]+)/attachments/start/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/(?P<pk>[/.]+)/blocked-by/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/(?P<pk>[/.]+)/blocks/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/(?P<pk>[/.]+)/claim/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/(?P<pk>[/.]+)/comments/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/(?P<pk>[/.]+)/move/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/(?P<pk>[/.]+)/release/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/(?P<pk>[/.]+)/blocked-by/(?P<other_pk>\d+)/` | `apps.api.views.TaskViewSet` |
| `/api/v1/tasks/(?P<pk>[/.]+)/blocks/(?P<other_pk>\d+)/` | `apps.api.views.TaskViewSet` |
| `/api/v1/statuses/` | `apps.api.views.TaskStatusViewSet` |
| `/api/v1/statuses/(?P<slug>[/.]+)/` | `apps.api.views.TaskStatusViewSet` |
| `/api/v1/comments/(?P<pk>[/.]+)/` | `apps.api.views.TaskCommentViewSet` |
| `/api/v1/workspaces/` | `apps.api.views.WorkspaceViewSet` |
| `/api/v1/projects/` | `apps.api.views.ProjectViewSet` |
| `/api/v1/projects/(?P<pk>[/.]+)/` | `apps.api.views.ProjectViewSet` |
| `/api/v1/agents/` | `apps.api.views.AgentViewSet` |
| `/api/v1/fields/` | `apps.api.views.TaskFieldViewSet` |
| `/api/v1/assignees/` | `apps.api.views.AssigneeViewSet` |
| `/api/v1/attachments/(?P<pk>[/.]+)/` | `apps.api.views.AttachmentViewSet` |
| `/api/v1/attachments/(?P<pk>[/.]+)/download/` | `apps.api.views.AttachmentViewSet` |
| `/api/v1/` | `rest_framework.routers.APIRootView` |
| `/api/schema/` | `drf_spectacular.views.SpectacularAPIView` |
| `/api/docs/` | `drf_spectacular.views.SpectacularSwaggerView` |
| `/api/redoc/` | `drf_spectacular.views.SpectacularRedocView` |
| `/mcp`, `/mcp/` | `apps.mcp_server.tools.server.streamable_http_app` (ASGI route, both hosts/old MCP host) |
| `.<format>` suffix on all 31 DRF router paths | same view as the unsuffixed path (`DefaultRouter` format suffixes) |

Notes: `/accounts/*` legacy allauth web sign-in routes and Django admin are removed (404 at both hosts); `/o/applications/*` is 404; vTodo's own `/admin-panel/*` stays. Old main host GET/HEAD full pages redirect temporarily (302) to the new main host keeping path+query; HTMX/partials/forms/API/OAuth/MCP/static answer at both hosts. Old MCP host answers only `/mcp`, `/.well-known/oauth-protected-resource*`, `/up` and 404s everything else. Error pages (`/no-such-page`) are owned by the core package.

