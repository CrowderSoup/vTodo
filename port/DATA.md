# vTodo data model, migration inventory, and proposed SQLite schema for the one Durable Object

Sources: Django model metadata (`django.setup(); apps.get_models()`), all migrations under `apps/*/migrations/`, and the SQLite DDL produced by `manage.py migrate` into a throwaway database (`/tmp/opencode/schema.sqlite3`; 43 tables, 82 explicit indexes, 39 Django model classes including the `authtoken.TokenProxy` proxy and excluding the 4 auto-created through tables). Production was not accessed and no production rows were inspected. PostgreSQL is the production reference (`config/settings.py:252-297`); SQLite in-memory is the CI/local second target (`.forgejo/workflows/tests.yml:58-65`).

**Counts.** 43 existing tables plus 2 new internal tables (`auth_account_links`, `request_receipts`) = **45 tables** in the single SQLite-backed Durable Object (84 explicit indexes: 82 existing + `auth_account_links_user_id` + `request_receipts_created_at`): 20 vTodo app tables (`users_user`, `workspaces_workspace`, `workspaces_membership`, `emailauth_emailidentity`, `boards_board`, `boards_savedfilter`, `tasks_taskstatus`, `tasks_project`, `tasks_taskfield`, `tasks_task`, `tasks_taskdependency`, `tasks_taskcomment`, `tasks_taskactivity`, `attachments_attachment`, `attachments_pendingdeletion`, `integrations_externallink`, `integrations_googlecalendarconnection`, `siteadmin_sitesettings`, `siteadmin_siteinvite`, `waitlist_waitlistentry`), 1 DRF token table (`authtoken_token`), 1 allauth account table pair (`account_emailaddress`, `account_emailconfirmation`), 3 allauth social tables plus join (`socialaccount_socialaccount`, `socialaccount_socialapp`, `socialaccount_socialapp_sites`, `socialaccount_socialtoken`), 6 django-oauth-toolkit tables (`oauth2_provider_application`, `oauth2_provider_grant`, `oauth2_provider_accesstoken`, `oauth2_provider_refreshtoken`, `oauth2_provider_idtoken`, `oauth2_provider_devicegrant`), and Django framework tables (`django_migrations`, `django_content_type`, `django_session`, `django_site`, `auth_group`, `auth_permission`, `auth_group_permissions`, `users_user_groups`, `users_user_user_permissions`).

The complete column list, types, nullability, defaults, PK/unique/check constraints, foreign keys (with proposed `ON DELETE` matching Django's `on_delete`), and indexes for all 43 existing tables plus the new `auth_account_links` and `request_receipts` tables are in the SQLite object schema appendix below. Summary of tables that carry cross-cutting meaning:

| Table | Key columns / constraints / indexes | Purpose and migration notes |
|---|---|---|
| `users_user` | `id` bigint PK; `username` varchar(64) unique; `password` varchar(128); `kind` (`human`/`agent`), `parent_id` self FK CASCADE, CHECK `(kind='human' AND parent_id IS NULL) OR (kind='agent' AND parent_id IS NOT NULL)`; `display_name` varchar(255), `avatar_url` varchar(2000), `timezone` varchar(64) default UTC, `is_active`, `is_staff`, `is_superuser`, `date_joined`, `last_login`; index parent_id | Human and agent accounts share one table; agents are subaccounts with `parent_id`. Preserve IDs, `username`, password hashes, `kind/parent`, timezone, active/staff flags. `is_staff/superuser/groups/permissions` are unused by the HTTP app (Django admin URLs are not mounted) but preserve if any superuser exists or confirm none. Index: parent_id. |
| `auth_account_links` (new, Antigen only) | `id` INTEGER PK AUTOINCREMENT; `issuer` TEXT NOT NULL; `sub` TEXT NOT NULL; `user_id` INTEGER NOT NULL FK `users_user(id)` ON DELETE CASCADE; `created_at` TEXT NOT NULL; UNIQUE `(issuer, sub)` and UNIQUE `(issuer, user_id)`; index `user_id` | Links Antigen identity `(https://id.crowder.cloud, Antigen sub)` to the existing vTodo account id. One link per account per issuer; filled from the reviewed mapping file during load, or once on first Antigen sign-in by unique verified email only when the email matches exactly one account with no Antigen link yet. Existing allauth `SocialAccount`/`EmailIdentity` rows remain for history/Google-Android endpoint but do not replace this table. |
| `request_receipts` (new, internal) | `id` TEXT PK (random Worker-generated request id); `answer` TEXT NOT NULL (encoded operation answer); `created_at` TEXT NOT NULL; index `created_at` | New per RULES Storage: every write request id comes from the Worker, the atomic operation stores `(id, answer)` with its writes and returns that same answer if the id is seen again (retry after failure post-commit); expired after 1 day (cleanup by alarm/job). No rows from Django; empty at load. |
| `workspaces_workspace` | `id` bigint PK; `name` varchar(255), `kind` (`personal`/`shared`), `owner_id` FK `users_user` CASCADE nullable; CHECK `(kind='personal' AND owner_id IS NOT NULL) OR (kind='shared' AND owner_id IS NULL)`; partial unique index `one_personal_workspace_per_user` on `(owner_id) WHERE kind='personal'`; index owner_id | Exactly one personal workspace per human; shared has no owner column. Preserve IDs/owner/kind/name; partial unique index is load-bearing against duplicate bootstrap (`ensure_personal_workspace`). |
| `workspaces_membership` | `id` bigint PK; `role` varchar(16) owner/member/viewer; `workspace_id` FK CASCADE, `user_id` FK CASCADE; unique `(workspace_id,user_id)` `one_membership_per_user`; `joined_at`; indexes workspace_id/user_id | Shared workspace access; personal workspace has owner membership row created by signal/service. Preserve rows; owner ordering by `joined_at,pk` matters for hand-off. |
| `emailauth_emailidentity` | `id` bigint PK; `user_id` FK CASCADE; `email` varchar(254) unique; `verified` bool; `created_at`; index user_id | Canonical email→user link for Google/OIDC/Android; stored lowercased by app. Case-insensitive lookups (`email__iexact`). Use a `lower(email)` index/equality and keep the normalized lowercase invariant (existing `UNIQUE(email)` is case-sensitive in both PG/SQLite). Preserve rows and verified flags. |
| `boards_board` | `id` bigint PK; `user_id` FK SET NULL; `workspace_id` FK CASCADE one-to-one unique; `name` varchar(255); `created_at`; indexes workspace/user | One board per workspace (auto-created on user bootstrap and shared workspace creation). Preserve IDs/workspace map. `SavedFilter.board` points here. |
| `boards_savedfilter` | `id` bigint PK; `board_id` FK CASCADE; `name` varchar(255); `filter_config` JSON; `created_at`; unique `(board_id,name)`; ordering name | Shared saved views; JSON is filter config (tags/exclude/due/q/show_done/sort/group/collapsed/hidden/columns/fields). Preserve exact JSON. Duplicate race exists at app level (`update_or_create` is not protected beyond unique). |
| `tasks_taskstatus` | `id` bigint PK; `user_id` FK SET NULL; `workspace_id` FK CASCADE; `name` varchar(100); `slug` varchar(50); `order` int ≥0; `color` varchar(7); `is_done` bool; unique `(workspace_id,slug)`; indexes workspace_id, slug, user_id; ordering order | Every workspace normally has the fixed four slugs `backlog,todo,in_progress,done` (migration `0018_fixed_statuses`; `DEFAULT_STATUS_DEFS` in `apps/tasks/models.py:12-17`); only color changes via UI/API. Keep workspace+slug and IDs; tasks.status stores slug, not FK. |
| `tasks_project` | `id` bigint PK; `workspace_id` FK CASCADE; `name` varchar(100); `color` varchar(16) choices; `is_archived`; `created_by_id` FK SET NULL; `created_at`; indexes workspace, created_by; ordering `Lower(name)` | Project names are case-insensitive unique among active projects only in application code (`_name_taken`) with no DB constraint; The SQLite object schema should add explicit normalized-name partial uniqueness (`(workspace_id, lower(name)) WHERE is_archived=0`) or check inside the named atomic operation (see HARD-PARTS). Preserve IDs, archived flag, color. |
| `tasks_taskfield` | `id` bigint PK; `workspace_id` FK CASCADE; `name` varchar(60); `kind` select/person/number/text/date/checkbox; `options` JSON list of `{id,label,color}`; `ask_reason` bool; `order` int; `created_at`; unique expression index `taskfield_unique_workspace_name` on `(Lower(name), workspace_id)`; ordering order,pk; index workspace | Option IDs live inside JSON and are referenced by `tasks_task.field_values` keys/values (`f<field id>` → option id/person user id/number/bool/date string); renaming keeps option ids by position; deleting/removing option clears task values. Preserve IDs, option ids, JSON exactly. |
| `tasks_task` | `id` bigint PK; `user_id` FK SET NULL; `workspace_id` FK CASCADE; `project_id` FK SET NULL; `title` varchar(500); `notes` text; `status` varchar(50) default `todo`; `previous_status` varchar(50); `order` int ≥0; `due_date` date null; `due_time` time null; `duration_minutes` smallint ≥0 null; `tags` JSON list; `field_values` JSON dict; `field_reasons` JSON dict; `ical_uid` varchar(255) default uuid4; `is_archived` bool; `assignee_id` FK SET NULL; `claimed_by_id` FK SET NULL; `claim_expires_at` timestamptz null; `recurrence_days` smallint ≥0 null; `recurrence_from` varchar(10) completion/due_date; `created_at`,`updated_at`,`completed_at`; unique `(workspace_id,ical_uid)` `task_unique_workspace_ical_uid`; indexes workspace,user,project,assignee,claimed_by; ordering order,created_at | Core entity. Preserve all IDs, exact JSON, `ical_uid`, timestamps, status (including any invalid status rows from existing API bug), order and completed_at. `completed_at` and `previous_status` lifecycle invariants are enforced in Python, not DB. No FK from `status` to TaskStatus; deleted status slugs impossible after migration 0018. The SQLite object schema must enforce unique workspace+ical_uid. |
| `tasks_taskdependency` | `id` bigint PK; `blocker_id` FK `tasks_task` CASCADE; `blocked_id` FK `tasks_task` CASCADE; `created_by_id` FK SET NULL; `created_at`; unique `(blocker_id,blocked_id)` `taskdependency_unique_pair`; CHECK `blocker_id <> blocked_id` `taskdependency_not_self`; indexes blocker, blocked, created_by; ordering created_at,pk | Acyclic and same-workspace invariants enforced in Python under lock on Workspace (`apps/tasks/dependencies.py`). Preserve links/ids. |
| `tasks_taskcomment` | `id` bigint PK; `task_id` FK CASCADE; `author_id` FK SET NULL; `body` text; `created_at`; indexes task_id, author_id; ordering created_at | Preserve IDs, author (nullable historical comments), body, created_at. Attachments can FK comment. |
| `tasks_taskactivity` | `id` bigint PK; `user_id` FK SET NULL; `workspace_id` FK CASCADE; `task_id` FK SET NULL nullable; `task_pk` bigint unsigned ≥0; `actor_id` FK SET NULL; `source` varchar(8) web/api/mcp/system; `action` varchar(20); `field` varchar(32); `old_value` varchar(255); `new_value` varchar(255); `created_at`; index `(user_id,task_pk,created_at)` and FKs workspace/task/actor; ordering created_at,pk | Append-only by Python (QuerySet overrides raise except `update(task=None)` and `follow_task_to(workspace)`; model save refuses pk update). `task_id` nulled on task delete; `task_pk` preserves original id and endpoint reads deleted history by task_pk + workspace. Preserve all rows, `task_pk`, workspace history after moves (workspace_id rewritten by move), old/new truncation, source. The object exposes only append/follow-task-null deletion operations (no triggers); user/workspace cascade still deletes activity via FK CASCADE as before. |
| `attachments_attachment` | `id` bigint PK; `workspace_id` FK CASCADE; `task_id` FK CASCADE; `comment_id` FK CASCADE nullable; `uploaded_by_id` FK SET NULL; `file_id` UUID unique; `vupload_owner` varchar(64); `original_name` varchar(255); `content_type` varchar(127); `size` bigint ≥0; `created_at`; index `(task_id,created_at)` plus FK indexes | Links vTodo task to vUpload object. `file_id` UUID string (SQLite char32 in Django; use canonical lower UUID text) must match vUpload; `vupload_owner` is `workspace:<id>` at upload time and intentionally stays when task moves; delete rules depend on it (`apps/attachments/signals.py`). Preserve all rows/IDs/file_ids. |
| `attachments_pendingdeletion` | `id` bigint PK; `kind` file/owner; `target` varchar(200) (file UUID or owner); `attempts` int ≥0; `last_error` varchar(255); `created_at`; ordering created_at,pk | Outbox for vUpload deletes, retried by alarm/cron job through one atomic claim operation (no `SKIP LOCKED` needed: one object serializes). Preserve pending rows (important if cutover during retries) or flush before cutover. |
| `integrations_externallink` | `id` bigint PK; `task_id` FK CASCADE; `provider` varchar(50) choices github/trello/linear/google_calendar; `external_id` varchar(255); `external_url` varchar(2000); `synced_at` timestamptz null; `metadata` JSON; unique `(task_id,provider,external_id)`; index task_id | Google Calendar event link + metadata snapshot driving incremental updates (title/notes/due/date/time/duration). Preserve rows and metadata JSON exactly or sync will rewrite events. |
| `integrations_googlecalendarconnection` | `id` bigint PK; `user_id` FK CASCADE unique (one-to-one); `calendar_id` varchar(255); `refresh_token_encrypted` text; `is_active` bool; `created_at`, `last_synced_at`, `last_sync_error` text; index user unique | Fernet ciphertext from `INTEGRATIONS_ENCRYPTION_KEY`; key must survive the move unchanged or ciphertexts must be translated. Preserve state (`calendar_id`, active, errors) and encrypted refresh tokens; calendar_id is the dedicated remote calendar id. |
| `siteadmin_sitesettings` | `id` int PK; `signup_mode` varchar(20) default open | Singleton pk=1 (`SiteSettings.load()` get_or_create); preserve exact mode. All other rows ignored if any. |
| `siteadmin_siteinvite` | `id` bigint PK; `email` varchar(254); `invited_by_id` FK SET NULL; `created_at`; `expires_at`; `accepted_at` null; ordering -created_at; index invited_by | Single-use expiring invite matched by email__iexact; pending = accepted_at null & expires_at > now. Preserve invites/expiry/accepted_at. No token column (removed migration 0002). |
| `waitlist_waitlistentry` | `id` bigint PK; `email` varchar(254) unique; `joined_at`; ordering joined_at | Confirmed waitlist addresses (lowercased by app). Preserve rows/timestamps. |
| `authtoken_token` | `key` varchar(40) PK (raw DRF token, default 40 hex chars); `user_id` FK CASCADE unique (one token per user); `created` | Settings → API token; plaintext key must survive (Android/API/MCP stdio clients may hold it). The user has at most one; mobile Google sign-in uses DeviceToken instead. |
| `api_devicetoken` | `id` bigint PK; `user_id` FK CASCADE; `name` varchar(100); `key_hash` varchar(64) unique (SHA-256 hex of raw `vtd_` token); `created_at`, `last_used_at` null; index user; ordering -created_at | Per-device and agent tokens. Raw token never stored; preserve `key_hash` so existing phones/agents keep authenticating; prefix `vtd_` is part of raw only. `last_used_at` updated hourly. |
| `oauth2_provider_application` (django-oauth-toolkit) | `id` bigint PK; `client_id` varchar(255) unique; `name` varchar(255); `client_type` public/confidential; `authorization_grant_type` authorization-code/device-code/etc; `client_secret` varchar(255) hashed (typically `client_secret_pbkdf2_sha256$1$salt$digest` or empty public); `hash_client_secret` bool; `redirect_uris` text; `post_logout_redirect_uris` text; `allowed_origins` text; `algorithm` varchar(5); `skip_authorization` bool; `user_id` FK CASCADE null (DCR creates user? owner null for dynamic); `created`, `updated`, `registration_source` varchar(32), `cimd_expires_at`; indexes client_secret, user_id | Includes migration-inserted `vchat` public device-code client (`client_id='vchat'`, empty secret, hash false) and all DCR-registered MCP clients; preserve `client_id`, secret hash, redirect URIs, grant type, `registration_source`/`cimd_expires_at`/`allowed_origins`. RFC 7592 registration access tokens are **not** on this table: DOT stores them as `oauth2_provider_accesstoken` rows with scope `oauth2_provider:registration` (default), expiry year 9999 when `DCR_REGISTRATION_TOKEN_EXPIRE_SECONDS` is none, and rotates on management update (`DCR_ROTATE_REGISTRATION_TOKEN_ON_UPDATE=True`). Preserve those rows too. Existing connector registrations and secrets must work; PBKDF2 hash format/iterations=1 must be verifiable. Application `user_id` on_delete CASCADE (DOT default). |
| `oauth2_provider_grant` | `id` bigint PK; `code` varchar(255) unique; `expires`; `redirect_uri` text; `scope` text; `application_id` FK CASCADE; `user_id` FK CASCADE; `created`,`updated`; `code_challenge` varchar(128); `code_challenge_method` varchar(10); `nonce` varchar(255); `claims` text; `resource` JSON list; indexes application/user | Short-lived auth codes (60 s); all existing rows survive, including expired ones; in-flight codes keep working after cutover. |
| `oauth2_provider_accesstoken` | `id` bigint PK; `token` text (plaintext raw bearer token, `COMPLIANT_BCP_RFC9700_TOKEN_STORAGE=False` default); `token_checksum` varchar(64) unique (SHA-256 hex of raw token); `expires`; `scope` text; `application_id` FK CASCADE; `user_id` FK CASCADE nullable; `source_refresh_token_id` FK `refreshtoken` SET NULL unique; `id_token_id` FK `idtoken` CASCADE unique nullable; `resource` JSON list; `created`,`updated`; indexes application,user | Existing MCP/vChat access tokens must survive if unexpired: preserve raw `token`, checksum, expiry, scope, resource list (must retain audience), application/user. Raw token must be kept (or hash lookups adapted; easiest preserve plaintext and checksum). |
| `oauth2_provider_refreshtoken` | `id` bigint PK; `token` text plaintext; `token_checksum` varchar(64) (not unique alone; unique index `(token_checksum, revoked)`); `access_token_id` FK `accesstoken` SET NULL unique nullable; `application_id` FK CASCADE; `user_id` FK CASCADE; `created`,`updated`; `revoked` timestamptz null; `token_family` UUID null (index `oauth2_prov_token_f_...`); `resource` JSON list; indexes application,user,token_family; unique `(token_checksum, revoked)` | Existing refresh tokens (MCP non-rotating, device-rotating) must survive: preserve raw token, checksum, family UUID, revoked timestamp, access_token link, resource audience. Reuse protection relies on `(token_checksum, revoked)` uniqueness (SQLite/PG NULL semantics: multiple null revoked allowed). Idle expiry is computed from linked access token expiry + 30 days. |
| `oauth2_provider_devicegrant` | `id` bigint PK; `device_code` varchar(100) unique constraint `oauth2_provider_devicegrant_unique_device_code`; `user_code` varchar(100); `interval` int; `expires`; `status` varchar(64); `client_id` varchar(100); `last_checked`; `user_id` FK CASCADE nullable; `scope` text; index user_code `oauth2_provider_devicegrant_user_code_idx` (raw SQL migration 0003), index client_id,user_id | In-flight RFC 8628 vChat sign-in approvals (10 min expiry, purged hourly). Preserve unexpired rows if cutover during a flow (device_code/user_code/status/user/interval/last_checked/scope) or flush before; ensure `user_code` non-unique index retained (lookup order expires desc then raw fallback). |
| `oauth2_provider_idtoken` | `id` bigint PK; `jti` UUID unique; `expires`; `scope`; `created`,`updated`; `application_id` FK CASCADE null; `user_id` FK CASCADE null; indexes application,user | Unused unless DOT OIDC enabled (`OIDC_ENABLED` default false), but include for schema parity. |
| `account_emailaddress` (allauth) | `id` int PK; `user_id` FK `users_user` CASCADE; `email` varchar(254); `verified` bool; `primary` bool; unique `(user_id,email)`; partial unique `unique_primary_email` on `(user_id) WHERE primary`; partial unique `unique_verified_email` on `(email) WHERE verified`; indexes email,user_id | Stock allauth account email table; vTodo's real login email mapping is `emailauth_emailidentity`, but allauth may read/write `EmailAddress` for login/social flows. Preserve rows that exist; partial unique indexes are recreated natively in SQLite. |
| `account_emailconfirmation` | `id` int PK; `created`; `sent` null; `key` varchar(64) unique; `email_address_id` FK CASCADE; index email_address_id | Short-lived allauth email confirmation keys; all existing rows survive, including expired ones; links keep working if still in date. |
| `socialaccount_socialaccount` | `id` int PK; `provider` varchar(200); `uid` varchar(191); `last_login`; `date_joined`; `user_id` FK CASCADE; `extra_data` JSON; unique `(provider,uid)`; indexes user_id | Links Google/OIDC provider identities to the single vTodo user (provider id `google`, or configured `OIDC_PROVIDER_ID`, default `oidc`). Preserve rows and `extra_data`; provider+uid uniqueness is load-bearing for connect/login refusal (`_identity_owned_by_someone_else`). |
| `socialaccount_socialapp` / `socialaccount_socialapp_sites` / `django_site` | `SocialApp`: id, provider, name, client_id, secret, key, provider_id, settings JSON; `SocialApp.sites` M2M through table `socialapp_id`,`site_id` unique; `django_site`: id, domain unique, name | Google and OIDC providers are configured from environment settings (`SOCIALACCOUNT_PROVIDERS`), tests create an OIDC SocialApp row for allauth connect tests. Production may have zero rows; because production cannot be inspected, keep schema/rows unless a dump shows empty and provider settings remain. `django_site` pk=1 used by allauth. |
| `socialaccount_socialtoken` | id, account_id FK CASCADE, app_id FK SET NULL null, token text, token_secret text, expires_at null; unique (app,account) | Allauth provider token store; vTodo does not set `SOCIALACCOUNT_STORE_TOKENS` and login uses provider profile only + Google Calendar has its own encrypted table. Any existing rows survive unchanged (no drop). |
| `django_session` | `session_key` varchar(40) PK; `session_data` text (signed/encoded session dict via cached_db); `expire_date` index | Session storage; all existing rows survive for records, but signed-in websites sign in once more after the move (Antigen/common sessions per RULES), so old Django cookies are not required to keep login. |
| `django_migrations`, `django_content_type`, `auth_permission`, `auth_group`, `auth_group_permissions`, `users_user_groups`, `users_user_user_permissions` | Standard Django auth/contenttypes tables; no admin URL is mounted and no code checks Django permissions | **All existing rows survive** (owner decision). Keep all seven tables in the object schema and migrate every row; only `django_migrations` is Django-specific bookkeeping (still migrated for completeness; Blood keeps its own migration tracking separately). No rows are dropped. |

## What must survive byte-for-byte / semantically

- **All primary keys** on every table that clients, foreign keys, history, or bookmark/links refer to. `TaskActivity.task_pk` refers to deleted `tasks_task.id` values; `TaskActivity.workspace_id` is rewritten on moves; `Attachment.task_id`/`comment_id`, `TaskDependency` both task ids, `Project.id`, `Workspace.id`, `User.id` (agent parent, actor, assignee, claim, uploaded_by), `TaskField.id` (encoded in `field_values` keys `f<id>` and activity field strings `field:<id>`), `TaskStatus.id`, `SavedFilter.id`, `SiteInvite.id`, application/token/grant/devicegrant ids, allauth ids. Use `INTEGER PRIMARY KEY AUTOINCREMENT` in the object and seed `sqlite_sequence` to the max imported id before accepting writes so deleted ids are not reused (Postgres sequences never reuse).
- **Opaque strings and hashes**: `users_user.password` (Django password hash; mostly unusable `!…`, but preserve any real hashes); `api_devicetoken.key_hash` (SHA-256 hex of raw `vtd_…` token; app computes `hashlib.sha256(raw.encode()).hexdigest()`, `apps/api/models.py:10-12`); `authtoken_token.key` raw 40-char key; `oauth2_provider_application.client_secret` hashed formats (Django PBKDF2 format; custom hasher algorithm `client_secret_pbkdf2_sha256`, iterations 1, `apps/api/hashers.py`; public clients have empty secret/`hash_client_secret=False`); DCR registration access tokens (stored as `oauth2_provider_accesstoken` rows with scope `oauth2_provider:registration`); `oauth2_provider_accesstoken.token` and `token_checksum`; `oauth2_provider_refreshtoken.token`/`token_checksum`/`token_family`/`revoked`/`resource`; `oauth2_provider_grant.code`; `oauth2_provider_devicegrant.device_code`/`user_code`; `integrations_googlecalendarconnection.refresh_token_encrypted` (Fernet ciphertext; needs same `INTEGRATIONS_ENCRYPTION_KEY` or re-encryption) and `calendar_id`; `integrations_externallink.external_id` and `metadata` snapshot; `attachments_attachment.file_id` (UUID text) and `vupload_owner`; `attachments_pendingdeletion.target`; `tasks_task.ical_uid`; `tasks_taskfield.options` option `id`s and `field_values` values (select option ids, person user ids, booleans/numbers/dates); `tasks_task.tags`; `tasks_taskactivity` old/new/field/source/action/task_pk/created_at; `workspaces_workspace.owner_id`; `socialaccount_socialaccount.provider/uid`; `EmailIdentity.email` (lowercase), `WaitlistEntry.email`, `SiteInvite.email`.
- **Signed links**: waitlist confirmation links are Django `signing.dumps(email, salt="waitlist-confirm")`, max age 2 days (`apps/waitlist/services.py:49-51,73-78`). Format is Django `TimestampSigner` with JSON serializer, base64url, salt `waitlist-confirm` + `"signer"`, HMAC-SHA256 over salted key derived from `SECRET_KEY` (`django.core.signing`); fallback `SECRET_KEY_FALLBACKS` applies. Preserve `SECRET_KEY` (and any fallback keys) and implement compatible signing/verification in Workers so links sent before cutover keep working. All rows survive; `state` tokens for Google Calendar OAuth (`secrets.token_urlsafe(32)`) live in session rows (rows preserved, but signed-in browsers re-login via Antigen after cutover, so a connect flow started before cutover should be restarted on the same host); OAuth grant codes/device codes are rows above and survive migration.
- **Timestamps and dates**: Postgres `timestamptz` values converted to UTC; Django `USE_TZ=True`, `TIME_ZONE="UTC"` (`config/settings.py:311-314`), DB stores UTC instants. Store as ISO-8601 UTC text (`YYYY-MM-DDTHH:MM:SS.ffffffZ` or fixed width without Z) or integer epoch microseconds consistently; preserve microsecond precision for `created_at`/`updated_at`/`completed_at`/`expires`/`token` timestamps and `TaskActivity` ordering; `date` as `YYYY-MM-DD`; `time` as `HH:MM:SS`; `TaskField` date values are ISO strings; JSON preserves numbers vs strings (e.g. `field_values` number can be int or float; `field_reasons` strings).
- **Enums/strings**: source/action/status kinds/grant types/scopes/resource JSON arrays (`[]` default, not null); `TaskActivity` trimming at 255/ellipsis; attachment `vupload_owner`; `TaskStatus.color` exactly 0–7 chars (existing invalid rows possible).

## What survives (owner decision: all existing rows survive)

**Every existing row in all 43 tables must move and survive; there is no drop list.** That includes: `django_migrations`, `django_content_type`, `auth_permission`, `auth_group`, `auth_group_permissions`, `users_user_groups`, `users_user_user_permissions`; `socialaccount_socialtoken`, `socialaccount_socialapp`, `socialaccount_socialapp_sites`, `django_site`; `account_emailaddress`, `account_emailconfirmation`; `oauth2_provider_application`, `grant`, `accesstoken`, `refreshtoken`, `idtoken`, `devicegrant` (including expired/revoked rows as they stand at export); `django_session`; `attachments_pendingdeletion`; `Integrations` `ExternalLink` and `GoogleCalendarConnection`; `TaskActivity` rows for both live and deleted tasks; `WaitlistEntry`; `SiteInvite`; `SiteSettings`; users/agents/workspaces/etc. The object schema below includes all 43 existing tables plus `auth_account_links`, and all rows are copied; only after cutover do the existing scheduled cleanup behaviors (e.g. `purge_expired_device_grants`, vUpload outbox processing) run as before. If an old row is logically expired, it still migrates; do not silently drop it during export/import. `django_session` rows survive for records, but per RULES signed-in websites sign in once more after the move (Antigen/common-package sessions); old cookies do not need to stay signed in. Old waitlist links keep working with `SECRET_KEY`; OAuth clients, grants, agent tokens and device tokens all survive unchanged. `auth_account_links` is filled by the reviewed mapping during load (or first-sign-in fallback).

## PostgreSQL behaviors the SQLite object schema/port must account for

1. **Transactions and locks**: every old `transaction.atomic`, `select_for_update` (including `of=("self",)` and `skip_locked=True`), and `on_commit` becomes one `@artery.atomic` operation on the single object; the object serializes all writes. No D1, no D1 batches, no triggers, no per-workspace/per-device/per-token-family/per-email objects. See HARD-PARTS §1–§2 for the named operation mapping.
2. **Case-insensitive matching**: `email__iexact`, `name__iexact`, `Lower("name")` uniqueness, project lookups; normalize emails lowercase on write with `lower(email)` index/equality; project/field names use `lower()` expression/partial unique indexes or a normalized column; check Unicode casefold differences in tests. SQLite `LIKE` patterns must stay ≤50 bytes; prefer exact lower()/normalized comparisons over LIKE.
3. **Unique with NULL / partial / expression indexes**: `RefreshToken` unique `(token_checksum, revoked)` allows multiple NULL revoked rows (same in SQLite); recreate partial uniques `one_personal_workspace_per_user`, `unique_primary_email`, `unique_verified_email`, active project normalized-name partial unique (new), `auth_account_links` `(issuer,sub)` and `(issuer,user_id)`; expression unique `taskfield_unique_workspace_name`; `tasks_task` `(workspace_id,ical_uid)`; `tasks_taskdependency` pair + self check; `boards_savedfilter` `(board_id,name)`; `workspaces_membership` `(workspace_id,user_id)`; `emailauth_emailidentity.email` (case-sensitive current unique; app lowercases; check legacy mixed-case/duplicates during load); `WaitlistEntry.email`; `SiteInvite` no unique (multiple invites per email allowed).
4. **JSON**: all JSON fields are SQLite TEXT validated with `json_valid`: `taskfield.options`, `tasks_task.tags/field_values/field_reasons`, `boards_savedfilter.filter_config`, `integrations_externallink.metadata`, `socialaccount.extra_data`, `oauth2_provider` `resource`/`claims` JSON lists; preserve exact key order/types/values (strings, numbers int/float, booleans, null) and defaults `[]`/`{}`; dynamic field queries use `json_extract(field_values,'$.fN')` and existence via `json_type(...,'$.fN') IS NOT NULL`; test `1` vs `1.0` vs `true`.
5. **Booleans, strings, limits, ordering**: booleans INTEGER 0/1; `varchar(n)` limits enforced in validated atomic ops/SQL CHECK (preserve 4xx, not 500s; see BUGS); UUIDs stored canonical lowercase text (existing SQLite char32 vs PG uuid: pick canonical and convert/verify all rows; attachment file_id must match vUpload); SQLite BINARY vs PG collation — preserve render/serializer order with explicit `COLLATE NOCASE`/`lower()` or sort/group in Worker from one read; keep CHECK >=0 on positive integer fields; named CHECKs `user_agent_has_parent`, `workspace_kind_matches_owner`, `taskdependency_not_self`; SQLite doesn't enforce varchar length, so validate; `SiteSettings` default open.
6. **Sequences/AUTOINCREMENT**: `INTEGER PRIMARY KEY AUTOINCREMENT` every id; seed `sqlite_sequence` to max imported id so deleted ids (`TaskActivity.task_pk` references) never reuse; explicit ids preserved; no sequence autoincrement wrap assumptions.
7. **FK actions / cascades**: Django's `on_delete` is in ORM, not PG DDL; SQLite schema adds `ON DELETE` matching fields (CASCADE/SET_NULL). Explicit atomic operations handle what FK cascades cannot: workspace deletion emits vUpload PendingDeletion rows (moved-away owner logic) before deleting rows; user deletion hands off shared workspaces then cascades; attachment deletion inserts PendingDeletion; TaskActivity.task SET NULL retains row; task delete/comment delete cascade attachments/outbox; `TaskActivity` append-only is enforced by the small exported operation set, not triggers. No triggers at all.
8. **Single SQLite object shape**: one `@artery.atomic` op per old transaction, one object read per page/partial/tool (HARD-PARTS §0.1), reads/HTML/Markdown/images rendered in Worker (not object); no D1 batches/triggers/per-workspace objects; limits 100 bound params per statement (chunk IN lists/loops inside op), 50-byte LIKE, 100 KB SQL, 8 MB row/string, 100 columns, 10 GB object, 30 s CPU default (long import/fold staged/chunked), ~1,000 req/s soft limit; enable `PRAGMA foreign_keys=ON`; no server-side cursors/PgBouncer settings; 30-day in-place PITR + nightly logical export (separate R2 bytes backup).

## Loading the rows in repeatable steps, and verifying them

No production database is touched by these docs or tests. The real load is run by someone else from a dump, not by a script inside the Worker reading production. Cloudflare DO has no import; loading goes through the app's own **protected load route/CLI** on the single object (authenticated with an admin/loader secret, disabled in normal operation, one atomic step per call, never inside a normal web request):

1. **Export the Django Postgres database** read-only (after making it read-only/stopping writes and periodic jobs): all 43 tables in dependency order, all columns, IDs/timestamps/JSON/token/hashes/signed-link values; plus `sqlite_sequence` maxima and the reviewed mapping file for Antigen links. Encrypt/keep the dump off shared disks; do not copy `.env`/secrets.
2. **Schema first:** deploy Worker with empty object and run its SQLite schema migration (`init` creates all 45 tables/indexes/CHECK/FKs with `PRAGMA foreign_keys=ON`). Verify `PRAGMA integrity_check`, schema/table/index counts, and `PRAGMA foreign_key_check` empty.
3. **Load in repeatable batches:** for each table (parents before children), send rows in batches bounded by rows/bytes so each SQL has ≤100 bound parameters (one row per `INSERT` statement inside the step's atomic operation, or multi-row chunks ≤100 params and ≤100 KB SQL; large rows split within 8 MB limit). Each request carries a stable `load_run` id, a step/cursor (`table`, `last_pk`/offset), and a checksum/chunk id; the object atomically inserts rows and advances `load_progress` only if the step matches the current cursor, so **repeating the same step after a timeout/duplicate retry is idempotent** (skip already-loaded pk/chunk, never duplicate). A step with mismatched cursor/checksum is refused; restart resumes at last committed step. `PRAGMA foreign_keys=ON` catches ordering bugs immediately. `sqlite_sequence` set to max ids in the final step.
4. **Finalize mapping/links:** after `users_user`, `EmailIdentity`, and auth rows load, apply the reviewed Antigen mapping file in repeatable steps (upsert `auth_account_links` by `(issuer,sub)`/`(issuer,user_id)` with unique conflict rejection). Loading stops with a list and does not enable reads if any expected person is unmapped or mapping conflicts; accounts with no email are allowed unlinked per RULES (mapping can explicitly list them as `unlinked`). Same-file repeats are idempotent.
5. **Verify before enabling:** run verification inside the object (protected `verify_load` step, returns/records a report; no writes unless an explicit repair flag is set): per-table row counts and SHA-256 over ordered canonical rows (compare to export manifest); primary-key min/max and `sqlite_sequence` maxima; `PRAGMA foreign_key_check` empty; `PRAGMA integrity_check=ok`; `request_receipts` is empty at load and expires after a day; every `TaskActivity.task_pk` retained (including orphans for deleted tasks); `TaskField.options` option ids referenced by `field_values` exist or report; every `Attachment.file_id` matches vUpload list; OAuth tokens: `sha256(token)==token_checksum` for access/refresh, client `client_secret` hashes format/algorithm and `vchat` app row; `api_devicetoken.key_hash` 64-hex; `users_user.password` formats; `EmailIdentity` lower-case/duplicates; JSON round-trip canonical equality; Google `refresh_token_encrypted` decrypts with `INTEGRATIONS_ENCRYPTION_KEY` (count/ok only); waitlist signed-link vectors verify with `SECRET_KEY`; `auth_account_links` unique and every human with email mapped or explicitly unlinked; all 43 existing tables + 2 new table counts match export. Failure leaves loader mode on and lists discrepancies; repeat load/verify after fixing.
6. **Then enable reads/switch DNS** (new `todo.crowder.cloud`/`todo.crowder.cloud/mcp`; old hosts redirect pages and answer program endpoints per `ADDRESSES.md`). Take a nightly logical export of the object (JSON/SQL + checksums) to backup; the dump includes all tables; R2/vUpload bytes copied separately. Keep Postgres read-only snapshot for rollback window; old signed-in websites sign in again via Antigen; OAuth/agent/device tokens stay valid.

---

# Appendix — Proposed SQLite schema for the one Durable Object (45 tables, 84 explicit indexes)

Generated from the migrated SQLite schema, converted to the object SQLite schema: booleans and integers → `INTEGER` (stored 0/1 for booleans), varchar/char/text → `TEXT`, datetime/date/time → `TEXT` (ISO-8601 UTC as above), JSON text with `json_valid` checks retained, UUID as `TEXT`, `AUTOINCREMENT` on `id` to match Postgres non-reusing ids, and `ON DELETE` added from each Django `ForeignKey`/`OneToOneField`'s `on_delete` (`CASCADE` or `SET NULL`; none were `DO_NOTHING`/`PROTECT`). `auth_group_permissions`, `users_user_groups`, `users_user_user_permissions` and `socialaccount_socialapp_sites` are auto-created through tables. All column order matches the Django-generated schema. All 43 existing tables and every existing row are kept, plus new internal tables `auth_account_links` and `request_receipts` at the end of the table definitions. No triggers, no D1 batches, no per-workspace objects. Add app-level validation for `varchar(n)` maxima; the loading/verification steps are above.

```sql
-- account_emailaddress
CREATE TABLE "account_emailaddress" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "verified" INTEGER NOT NULL, "primary" INTEGER NOT NULL, "user_id" INTEGER NOT NULL REFERENCES "users_user" ("id") ON DELETE CASCADE, "email" TEXT NOT NULL);

-- account_emailconfirmation
CREATE TABLE "account_emailconfirmation" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "created" TEXT NOT NULL, "sent" TEXT NULL, "key" TEXT NOT NULL UNIQUE, "email_address_id" INTEGER NOT NULL REFERENCES "account_emailaddress" ("id") ON DELETE CASCADE);

-- api_devicetoken
CREATE TABLE "api_devicetoken" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "name" TEXT NOT NULL, "key_hash" TEXT NOT NULL UNIQUE, "created_at" TEXT NOT NULL, "last_used_at" TEXT NULL, "user_id" INTEGER NOT NULL REFERENCES "users_user" ("id") ON DELETE CASCADE);

-- attachments_attachment
CREATE TABLE "attachments_attachment" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "file_id" TEXT NOT NULL UNIQUE, "original_name" TEXT NOT NULL, "content_type" TEXT NOT NULL, "size" INTEGER NOT NULL CHECK ("size" >= 0), "created_at" TEXT NOT NULL, "comment_id" INTEGER NULL REFERENCES "tasks_taskcomment" ("id") ON DELETE CASCADE, "task_id" INTEGER NOT NULL REFERENCES "tasks_task" ("id") ON DELETE CASCADE, "uploaded_by_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE SET NULL, "workspace_id" INTEGER NOT NULL REFERENCES "workspaces_workspace" ("id") ON DELETE CASCADE, "vupload_owner" TEXT NOT NULL);

-- attachments_pendingdeletion
CREATE TABLE "attachments_pendingdeletion" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "kind" TEXT NOT NULL, "target" TEXT NOT NULL, "attempts" INTEGER NOT NULL CHECK ("attempts" >= 0), "last_error" TEXT NOT NULL, "created_at" TEXT NOT NULL);

-- auth_group
CREATE TABLE "auth_group" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "name" TEXT NOT NULL UNIQUE);

-- auth_group_permissions
CREATE TABLE "auth_group_permissions" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "group_id" INTEGER NOT NULL REFERENCES "auth_group" ("id") ON DELETE CASCADE, "permission_id" INTEGER NOT NULL REFERENCES "auth_permission" ("id") ON DELETE CASCADE);

-- auth_permission
CREATE TABLE "auth_permission" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "content_type_id" INTEGER NOT NULL REFERENCES "django_content_type" ("id") ON DELETE CASCADE, "codename" TEXT NOT NULL, "name" TEXT NOT NULL);

-- authtoken_token
CREATE TABLE "authtoken_token" ("key" TEXT NOT NULL PRIMARY KEY, "created" TEXT NOT NULL, "user_id" INTEGER NOT NULL UNIQUE REFERENCES "users_user" ("id") ON DELETE CASCADE);

-- boards_board
CREATE TABLE "boards_board" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "name" TEXT NOT NULL, "created_at" TEXT NOT NULL, "workspace_id" INTEGER NOT NULL UNIQUE REFERENCES "workspaces_workspace" ("id") ON DELETE CASCADE, "user_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE SET NULL);

-- boards_savedfilter
CREATE TABLE "boards_savedfilter" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "name" TEXT NOT NULL, "filter_config" TEXT NOT NULL CHECK ((json_valid("filter_config") OR "filter_config" IS NULL)), "created_at" TEXT NOT NULL, "board_id" INTEGER NOT NULL REFERENCES "boards_board" ("id") ON DELETE CASCADE);

-- django_content_type
CREATE TABLE "django_content_type" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "app_label" TEXT NOT NULL, "model" TEXT NOT NULL);

-- django_migrations
CREATE TABLE "django_migrations" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "app" TEXT NOT NULL, "name" TEXT NOT NULL, "applied" TEXT NOT NULL);

-- django_session
CREATE TABLE "django_session" ("session_key" TEXT NOT NULL PRIMARY KEY, "session_data" TEXT NOT NULL, "expire_date" TEXT NOT NULL);

-- django_site
CREATE TABLE "django_site" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "name" TEXT NOT NULL, "domain" TEXT NOT NULL UNIQUE);

-- emailauth_emailidentity
CREATE TABLE "emailauth_emailidentity" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "email" TEXT NOT NULL UNIQUE, "verified" INTEGER NOT NULL, "created_at" TEXT NOT NULL, "user_id" INTEGER NOT NULL REFERENCES "users_user" ("id") ON DELETE CASCADE);

-- integrations_externallink
CREATE TABLE "integrations_externallink" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "provider" TEXT NOT NULL, "external_id" TEXT NOT NULL, "external_url" TEXT NOT NULL, "synced_at" TEXT NULL, "metadata" TEXT NOT NULL CHECK ((json_valid("metadata") OR "metadata" IS NULL)), "task_id" INTEGER NOT NULL REFERENCES "tasks_task" ("id") ON DELETE CASCADE);

-- integrations_googlecalendarconnection
CREATE TABLE "integrations_googlecalendarconnection" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "calendar_id" TEXT NOT NULL, "refresh_token_encrypted" TEXT NOT NULL, "is_active" INTEGER NOT NULL, "created_at" TEXT NOT NULL, "last_synced_at" TEXT NULL, "last_sync_error" TEXT NOT NULL, "user_id" INTEGER NOT NULL UNIQUE REFERENCES "users_user" ("id") ON DELETE CASCADE);

-- oauth2_provider_accesstoken
CREATE TABLE "oauth2_provider_accesstoken" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "token" TEXT NOT NULL, "expires" TEXT NOT NULL, "scope" TEXT NOT NULL, "application_id" INTEGER NULL REFERENCES "oauth2_provider_application" ("id") ON DELETE CASCADE, "user_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE CASCADE, "created" TEXT NOT NULL, "updated" TEXT NOT NULL, "source_refresh_token_id" INTEGER NULL UNIQUE REFERENCES "oauth2_provider_refreshtoken" ("id") ON DELETE SET NULL, "id_token_id" INTEGER NULL UNIQUE REFERENCES "oauth2_provider_idtoken" ("id") ON DELETE CASCADE, "token_checksum" TEXT NOT NULL UNIQUE, "resource" TEXT NOT NULL CHECK ((json_valid("resource") OR "resource" IS NULL)));

-- oauth2_provider_application
CREATE TABLE "oauth2_provider_application" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "redirect_uris" TEXT NOT NULL, "client_type" TEXT NOT NULL, "authorization_grant_type" TEXT NOT NULL, "client_secret" TEXT NOT NULL, "name" TEXT NOT NULL, "user_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE CASCADE, "skip_authorization" INTEGER NOT NULL, "created" TEXT NOT NULL, "updated" TEXT NOT NULL, "algorithm" TEXT NOT NULL, "post_logout_redirect_uris" TEXT NOT NULL, "hash_client_secret" INTEGER NOT NULL, "allowed_origins" TEXT NOT NULL, "registration_source" TEXT NOT NULL, "cimd_expires_at" TEXT NULL, "client_id" TEXT NOT NULL UNIQUE);

-- oauth2_provider_devicegrant
CREATE TABLE "oauth2_provider_devicegrant" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "device_code" TEXT NOT NULL, "user_code" TEXT NOT NULL, "interval" INTEGER NOT NULL, "expires" TEXT NOT NULL, "status" TEXT NOT NULL, "client_id" TEXT NOT NULL, "last_checked" TEXT NOT NULL, "user_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE CASCADE, "scope" TEXT NOT NULL, CONSTRAINT "oauth2_provider_devicegrant_unique_device_code" UNIQUE ("device_code"));

-- oauth2_provider_grant
CREATE TABLE "oauth2_provider_grant" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "code" TEXT NOT NULL UNIQUE, "expires" TEXT NOT NULL, "redirect_uri" TEXT NOT NULL, "scope" TEXT NOT NULL, "application_id" INTEGER NOT NULL REFERENCES "oauth2_provider_application" ("id") ON DELETE CASCADE, "user_id" INTEGER NOT NULL REFERENCES "users_user" ("id") ON DELETE CASCADE, "created" TEXT NOT NULL, "updated" TEXT NOT NULL, "code_challenge" TEXT NOT NULL, "code_challenge_method" TEXT NOT NULL, "nonce" TEXT NOT NULL, "claims" TEXT NOT NULL, "resource" TEXT NOT NULL CHECK ((json_valid("resource") OR "resource" IS NULL)));

-- oauth2_provider_idtoken
CREATE TABLE "oauth2_provider_idtoken" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "jti" TEXT NOT NULL UNIQUE, "expires" TEXT NOT NULL, "scope" TEXT NOT NULL, "created" TEXT NOT NULL, "updated" TEXT NOT NULL, "application_id" INTEGER NULL REFERENCES "oauth2_provider_application" ("id") ON DELETE CASCADE, "user_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE CASCADE);

-- oauth2_provider_refreshtoken
CREATE TABLE "oauth2_provider_refreshtoken" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "token" TEXT NOT NULL, "access_token_id" INTEGER NULL UNIQUE REFERENCES "oauth2_provider_accesstoken" ("id") ON DELETE SET NULL, "application_id" INTEGER NOT NULL REFERENCES "oauth2_provider_application" ("id") ON DELETE CASCADE, "user_id" INTEGER NOT NULL REFERENCES "users_user" ("id") ON DELETE CASCADE, "created" TEXT NOT NULL, "updated" TEXT NOT NULL, "revoked" TEXT NULL, "token_family" TEXT NULL, "token_checksum" TEXT NOT NULL, "resource" TEXT NOT NULL CHECK ((json_valid("resource") OR "resource" IS NULL)));

-- siteadmin_siteinvite
CREATE TABLE "siteadmin_siteinvite" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "email" TEXT NOT NULL, "created_at" TEXT NOT NULL, "expires_at" TEXT NOT NULL, "accepted_at" TEXT NULL, "invited_by_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE SET NULL);

-- siteadmin_sitesettings
CREATE TABLE "siteadmin_sitesettings" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "signup_mode" TEXT NOT NULL);

-- socialaccount_socialaccount
CREATE TABLE "socialaccount_socialaccount" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "provider" TEXT NOT NULL, "uid" TEXT NOT NULL, "last_login" TEXT NOT NULL, "date_joined" TEXT NOT NULL, "user_id" INTEGER NOT NULL REFERENCES "users_user" ("id") ON DELETE CASCADE, "extra_data" TEXT NOT NULL CHECK ((json_valid("extra_data") OR "extra_data" IS NULL)));

-- socialaccount_socialapp
CREATE TABLE "socialaccount_socialapp" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "provider" TEXT NOT NULL, "name" TEXT NOT NULL, "client_id" TEXT NOT NULL, "secret" TEXT NOT NULL, "key" TEXT NOT NULL, "provider_id" TEXT NOT NULL, "settings" TEXT NOT NULL CHECK ((json_valid("settings") OR "settings" IS NULL)));

-- socialaccount_socialapp_sites
CREATE TABLE "socialaccount_socialapp_sites" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "socialapp_id" INTEGER NOT NULL REFERENCES "socialaccount_socialapp" ("id") ON DELETE CASCADE, "site_id" INTEGER NOT NULL REFERENCES "django_site" ("id") ON DELETE CASCADE);

-- socialaccount_socialtoken
CREATE TABLE "socialaccount_socialtoken" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "token" TEXT NOT NULL, "token_secret" TEXT NOT NULL, "expires_at" TEXT NULL, "account_id" INTEGER NOT NULL REFERENCES "socialaccount_socialaccount" ("id") ON DELETE CASCADE, "app_id" INTEGER NULL REFERENCES "socialaccount_socialapp" ("id") ON DELETE SET NULL);

-- tasks_project
CREATE TABLE "tasks_project" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "name" TEXT NOT NULL, "color" TEXT NOT NULL, "is_archived" INTEGER NOT NULL, "created_at" TEXT NOT NULL, "created_by_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE SET NULL, "workspace_id" INTEGER NOT NULL REFERENCES "workspaces_workspace" ("id") ON DELETE CASCADE);

-- tasks_task
CREATE TABLE "tasks_task" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "title" TEXT NOT NULL, "notes" TEXT NOT NULL, "status" TEXT NOT NULL, "order" INTEGER NOT NULL CHECK ("order" >= 0), "due_date" TEXT NULL, "tags" TEXT NOT NULL CHECK ((json_valid("tags") OR "tags" IS NULL)), "created_at" TEXT NOT NULL, "updated_at" TEXT NOT NULL, "completed_at" TEXT NULL, "user_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE SET NULL, "is_archived" INTEGER NOT NULL, "recurrence_days" INTEGER NULL CHECK ("recurrence_days" >= 0), "recurrence_from" TEXT NOT NULL, "previous_status" TEXT NOT NULL, "due_time" TEXT NULL, "duration_minutes" INTEGER NULL CHECK ("duration_minutes" >= 0), "workspace_id" INTEGER NOT NULL REFERENCES "workspaces_workspace" ("id") ON DELETE CASCADE, "assignee_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE SET NULL, "claim_expires_at" TEXT NULL, "claimed_by_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE SET NULL, "ical_uid" TEXT NOT NULL, "project_id" INTEGER NULL REFERENCES "tasks_project" ("id") ON DELETE SET NULL, "field_reasons" TEXT NOT NULL CHECK ((json_valid("field_reasons") OR "field_reasons" IS NULL)), "field_values" TEXT NOT NULL CHECK ((json_valid("field_values") OR "field_values" IS NULL)), CONSTRAINT "task_unique_workspace_ical_uid" UNIQUE ("workspace_id", "ical_uid"));

-- tasks_taskactivity
CREATE TABLE "tasks_taskactivity" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "task_pk" INTEGER NOT NULL CHECK ("task_pk" >= 0), "source" TEXT NOT NULL, "action" TEXT NOT NULL, "field" TEXT NOT NULL, "old_value" TEXT NOT NULL, "new_value" TEXT NOT NULL, "created_at" TEXT NOT NULL, "actor_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE SET NULL, "task_id" INTEGER NULL REFERENCES "tasks_task" ("id") ON DELETE SET NULL, "workspace_id" INTEGER NOT NULL REFERENCES "workspaces_workspace" ("id") ON DELETE CASCADE, "user_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE SET NULL);

-- tasks_taskcomment
CREATE TABLE "tasks_taskcomment" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "body" TEXT NOT NULL, "created_at" TEXT NOT NULL, "task_id" INTEGER NOT NULL REFERENCES "tasks_task" ("id") ON DELETE CASCADE, "author_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE SET NULL);

-- tasks_taskdependency
CREATE TABLE "tasks_taskdependency" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "created_at" TEXT NOT NULL, "blocked_id" INTEGER NOT NULL REFERENCES "tasks_task" ("id") ON DELETE CASCADE, "blocker_id" INTEGER NOT NULL REFERENCES "tasks_task" ("id") ON DELETE CASCADE, "created_by_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE SET NULL, CONSTRAINT "taskdependency_unique_pair" UNIQUE ("blocker_id", "blocked_id"), CONSTRAINT "taskdependency_not_self" CHECK (NOT ("blocker_id" = ("blocked_id"))));

-- tasks_taskfield
CREATE TABLE "tasks_taskfield" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "name" TEXT NOT NULL, "kind" TEXT NOT NULL, "options" TEXT NOT NULL CHECK ((json_valid("options") OR "options" IS NULL)), "ask_reason" INTEGER NOT NULL, "order" INTEGER NOT NULL CHECK ("order" >= 0), "created_at" TEXT NOT NULL, "workspace_id" INTEGER NOT NULL REFERENCES "workspaces_workspace" ("id") ON DELETE CASCADE);

-- tasks_taskstatus
CREATE TABLE "tasks_taskstatus" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "name" TEXT NOT NULL, "slug" TEXT NOT NULL, "order" INTEGER NOT NULL CHECK ("order" >= 0), "color" TEXT NOT NULL, "is_done" INTEGER NOT NULL, "workspace_id" INTEGER NOT NULL REFERENCES "workspaces_workspace" ("id") ON DELETE CASCADE, "user_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE SET NULL, CONSTRAINT "taskstatus_unique_workspace_slug" UNIQUE ("workspace_id", "slug"));

-- users_user
CREATE TABLE "users_user" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "password" TEXT NOT NULL, "last_login" TEXT NULL, "is_superuser" INTEGER NOT NULL, "username" TEXT NOT NULL UNIQUE, "display_name" TEXT NOT NULL, "avatar_url" TEXT NOT NULL, "is_active" INTEGER NOT NULL, "is_staff" INTEGER NOT NULL, "date_joined" TEXT NOT NULL, "timezone" TEXT NOT NULL, "kind" TEXT NOT NULL, "parent_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE CASCADE, CONSTRAINT "user_agent_has_parent" CHECK ((("kind" = 'human' AND "parent_id" IS NULL) OR ("kind" = 'agent' AND "parent_id" IS NOT NULL))));

-- users_user_groups
CREATE TABLE "users_user_groups" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "user_id" INTEGER NOT NULL REFERENCES "users_user" ("id") ON DELETE CASCADE, "group_id" INTEGER NOT NULL REFERENCES "auth_group" ("id") ON DELETE CASCADE);

-- users_user_user_permissions
CREATE TABLE "users_user_user_permissions" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "user_id" INTEGER NOT NULL REFERENCES "users_user" ("id") ON DELETE CASCADE, "permission_id" INTEGER NOT NULL REFERENCES "auth_permission" ("id") ON DELETE CASCADE);

-- waitlist_waitlistentry
CREATE TABLE "waitlist_waitlistentry" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "email" TEXT NOT NULL UNIQUE, "joined_at" TEXT NOT NULL);

-- workspaces_membership
CREATE TABLE "workspaces_membership" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "role" TEXT NOT NULL, "joined_at" TEXT NOT NULL, "user_id" INTEGER NOT NULL REFERENCES "users_user" ("id") ON DELETE CASCADE, "workspace_id" INTEGER NOT NULL REFERENCES "workspaces_workspace" ("id") ON DELETE CASCADE, CONSTRAINT "one_membership_per_user" UNIQUE ("workspace_id", "user_id"));

-- workspaces_workspace
CREATE TABLE "workspaces_workspace" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "name" TEXT NOT NULL, "kind" TEXT NOT NULL, "created_at" TEXT NOT NULL, "owner_id" INTEGER NULL REFERENCES "users_user" ("id") ON DELETE CASCADE, CONSTRAINT "workspace_kind_matches_owner" CHECK ((("kind" = 'personal' AND "owner_id" IS NOT NULL) OR ("kind" = 'shared' AND "owner_id" IS NULL))));

-- request_receipts (new internal table for Worker write request ids/receipts; RULES Storage)
CREATE TABLE "request_receipts" ("id" TEXT PRIMARY KEY, "answer" TEXT NOT NULL, "created_at" TEXT NOT NULL);
CREATE INDEX "request_receipts_created_at" ON "request_receipts" ("created_at");

-- auth_account_links (new for Antigen sign-in; links (issuer, sub) to existing account)
CREATE TABLE "auth_account_links" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "issuer" TEXT NOT NULL, "sub" TEXT NOT NULL, "user_id" INTEGER NOT NULL REFERENCES "users_user" ("id") ON DELETE CASCADE, "created_at" TEXT NOT NULL, CONSTRAINT "auth_account_links_unique_issuer_sub" UNIQUE ("issuer", "sub"), CONSTRAINT "auth_account_links_unique_issuer_user" UNIQUE ("issuer", "user_id"));
CREATE INDEX "auth_account_links_user_id" ON "auth_account_links" ("user_id");

CREATE INDEX "account_emailaddress_email_03be32b2" ON "account_emailaddress" ("email");

CREATE INDEX "account_emailaddress_user_id_2c513194" ON "account_emailaddress" ("user_id");

CREATE UNIQUE INDEX "account_emailaddress_user_id_email_987c8728_uniq" ON "account_emailaddress" ("user_id", "email");

CREATE INDEX "account_emailconfirmation_email_address_id_5b7f8c58" ON "account_emailconfirmation" ("email_address_id");

CREATE INDEX "api_devicetoken_user_id_01d93e62" ON "api_devicetoken" ("user_id");

CREATE INDEX "attachments_attachment_comment_id_8d75c8d0" ON "attachments_attachment" ("comment_id");

CREATE INDEX "attachments_attachment_task_id_59703957" ON "attachments_attachment" ("task_id");

CREATE INDEX "attachments_attachment_uploaded_by_id_17a1c093" ON "attachments_attachment" ("uploaded_by_id");

CREATE INDEX "attachments_attachment_workspace_id_94d0e195" ON "attachments_attachment" ("workspace_id");

CREATE INDEX "attachments_task_id_95b6b0_idx" ON "attachments_attachment" ("task_id", "created_at");

CREATE INDEX "auth_group_permissions_group_id_b120cbf9" ON "auth_group_permissions" ("group_id");

CREATE UNIQUE INDEX "auth_group_permissions_group_id_permission_id_0cd325b0_uniq" ON "auth_group_permissions" ("group_id", "permission_id");

CREATE INDEX "auth_group_permissions_permission_id_84c5c92e" ON "auth_group_permissions" ("permission_id");

CREATE INDEX "auth_permission_content_type_id_2f476e4b" ON "auth_permission" ("content_type_id");

CREATE UNIQUE INDEX "auth_permission_content_type_id_codename_01ab375a_uniq" ON "auth_permission" ("content_type_id", "codename");

CREATE INDEX "boards_board_user_id_f4eecbbe" ON "boards_board" ("user_id");

CREATE INDEX "boards_savedfilter_board_id_72c94312" ON "boards_savedfilter" ("board_id");

CREATE UNIQUE INDEX "boards_savedfilter_board_id_name_eb2c73e2_uniq" ON "boards_savedfilter" ("board_id", "name");

CREATE UNIQUE INDEX "django_content_type_app_label_model_76bd3d3b_uniq" ON "django_content_type" ("app_label", "model");

CREATE INDEX "django_session_expire_date_a5c62663" ON "django_session" ("expire_date");

CREATE INDEX "emailauth_emailidentity_user_id_a60154fd" ON "emailauth_emailidentity" ("user_id");

CREATE INDEX "integrations_externallink_task_id_eb979d87" ON "integrations_externallink" ("task_id");

CREATE UNIQUE INDEX "integrations_externallink_task_id_provider_external_id_e264643e_uniq" ON "integrations_externallink" ("task_id", "provider", "external_id");

CREATE INDEX "oauth2_prov_token_f_996e8a_idx" ON "oauth2_provider_refreshtoken" ("token_family");

CREATE INDEX "oauth2_provider_accesstoken_application_id_b22886e1" ON "oauth2_provider_accesstoken" ("application_id");

CREATE INDEX "oauth2_provider_accesstoken_user_id_6e4c9a65" ON "oauth2_provider_accesstoken" ("user_id");

CREATE INDEX "oauth2_provider_application_client_secret_53133678" ON "oauth2_provider_application" ("client_secret");

CREATE INDEX "oauth2_provider_application_user_id_79829054" ON "oauth2_provider_application" ("user_id");

CREATE INDEX "oauth2_provider_devicegrant_client_id_229dd06d" ON "oauth2_provider_devicegrant" ("client_id");

CREATE INDEX oauth2_provider_devicegrant_user_code_idx ON oauth2_provider_devicegrant (user_code);

CREATE INDEX "oauth2_provider_devicegrant_user_id_1cec5156" ON "oauth2_provider_devicegrant" ("user_id");

CREATE INDEX "oauth2_provider_grant_application_id_81923564" ON "oauth2_provider_grant" ("application_id");

CREATE INDEX "oauth2_provider_grant_user_id_e8f62af8" ON "oauth2_provider_grant" ("user_id");

CREATE INDEX "oauth2_provider_idtoken_application_id_08c5ff4f" ON "oauth2_provider_idtoken" ("application_id");

CREATE INDEX "oauth2_provider_idtoken_user_id_dd512b59" ON "oauth2_provider_idtoken" ("user_id");

CREATE INDEX "oauth2_provider_refreshtoken_application_id_2d1c311b" ON "oauth2_provider_refreshtoken" ("application_id");

CREATE UNIQUE INDEX "oauth2_provider_refreshtoken_token_checksum_revoked_46c81d1d_uniq" ON "oauth2_provider_refreshtoken" ("token_checksum", "revoked");

CREATE INDEX "oauth2_provider_refreshtoken_user_id_da837fce" ON "oauth2_provider_refreshtoken" ("user_id");

CREATE UNIQUE INDEX "one_personal_workspace_per_user" ON "workspaces_workspace" ("owner_id") WHERE "kind" = 'personal';

CREATE INDEX "siteadmin_siteinvite_invited_by_id_e86b19e4" ON "siteadmin_siteinvite" ("invited_by_id");

CREATE UNIQUE INDEX "socialaccount_socialaccount_provider_uid_fc810c6e_uniq" ON "socialaccount_socialaccount" ("provider", "uid");

CREATE INDEX "socialaccount_socialaccount_user_id_8146e70c" ON "socialaccount_socialaccount" ("user_id");

CREATE INDEX "socialaccount_socialapp_sites_site_id_2579dee5" ON "socialaccount_socialapp_sites" ("site_id");

CREATE INDEX "socialaccount_socialapp_sites_socialapp_id_97fb6e7d" ON "socialaccount_socialapp_sites" ("socialapp_id");

CREATE UNIQUE INDEX "socialaccount_socialapp_sites_socialapp_id_site_id_71a9a768_uniq" ON "socialaccount_socialapp_sites" ("socialapp_id", "site_id");

CREATE INDEX "socialaccount_socialtoken_account_id_951f210e" ON "socialaccount_socialtoken" ("account_id");

CREATE INDEX "socialaccount_socialtoken_app_id_636a42d7" ON "socialaccount_socialtoken" ("app_id");

CREATE UNIQUE INDEX "socialaccount_socialtoken_app_id_account_id_fca4e0ac_uniq" ON "socialaccount_socialtoken" ("app_id", "account_id");

CREATE UNIQUE INDEX "taskfield_unique_workspace_name" ON "tasks_taskfield" ((LOWER("name")), "workspace_id");

CREATE INDEX "tasks_project_created_by_id_91543690" ON "tasks_project" ("created_by_id");

CREATE INDEX "tasks_project_workspace_id_f1e3328e" ON "tasks_project" ("workspace_id");

CREATE INDEX "tasks_task_assignee_id_2c3ca866" ON "tasks_task" ("assignee_id");

CREATE INDEX "tasks_task_claimed_by_id_b03eb291" ON "tasks_task" ("claimed_by_id");

CREATE INDEX "tasks_task_project_id_a2815f0c" ON "tasks_task" ("project_id");

CREATE INDEX "tasks_task_user_id_f0e531b0" ON "tasks_task" ("user_id");

CREATE INDEX "tasks_task_workspace_id_f79e2ad7" ON "tasks_task" ("workspace_id");

CREATE INDEX "tasks_taska_user_id_cd0d05_idx" ON "tasks_taskactivity" ("user_id", "task_pk", "created_at");

CREATE INDEX "tasks_taskactivity_actor_id_3060c598" ON "tasks_taskactivity" ("actor_id");

CREATE INDEX "tasks_taskactivity_task_id_fcdac15b" ON "tasks_taskactivity" ("task_id");

CREATE INDEX "tasks_taskactivity_user_id_d3328274" ON "tasks_taskactivity" ("user_id");

CREATE INDEX "tasks_taskactivity_workspace_id_ec6ccb10" ON "tasks_taskactivity" ("workspace_id");

CREATE INDEX "tasks_taskcomment_author_id_74ce12bd" ON "tasks_taskcomment" ("author_id");

CREATE INDEX "tasks_taskcomment_task_id_36403ad8" ON "tasks_taskcomment" ("task_id");

CREATE INDEX "tasks_taskdependency_blocked_id_c6ef7886" ON "tasks_taskdependency" ("blocked_id");

CREATE INDEX "tasks_taskdependency_blocker_id_8d150298" ON "tasks_taskdependency" ("blocker_id");

CREATE INDEX "tasks_taskdependency_created_by_id_bc6dcff1" ON "tasks_taskdependency" ("created_by_id");

CREATE INDEX "tasks_taskfield_workspace_id_139c3275" ON "tasks_taskfield" ("workspace_id");

CREATE INDEX "tasks_taskstatus_slug_bf49044b" ON "tasks_taskstatus" ("slug");

CREATE INDEX "tasks_taskstatus_user_id_01b65c9f" ON "tasks_taskstatus" ("user_id");

CREATE INDEX "tasks_taskstatus_workspace_id_fa8ea244" ON "tasks_taskstatus" ("workspace_id");

CREATE UNIQUE INDEX "unique_primary_email" ON "account_emailaddress" ("user_id", "primary") WHERE "primary";

CREATE UNIQUE INDEX "unique_verified_email" ON "account_emailaddress" ("email") WHERE "verified";

CREATE INDEX "users_user_groups_group_id_9afc8d0e" ON "users_user_groups" ("group_id");

CREATE INDEX "users_user_groups_user_id_5f6f5a90" ON "users_user_groups" ("user_id");

CREATE UNIQUE INDEX "users_user_groups_user_id_group_id_b88eab82_uniq" ON "users_user_groups" ("user_id", "group_id");

CREATE INDEX "users_user_parent_id_f6411e6b" ON "users_user" ("parent_id");

CREATE INDEX "users_user_user_permissions_permission_id_0b93982e" ON "users_user_user_permissions" ("permission_id");

CREATE INDEX "users_user_user_permissions_user_id_20aca447" ON "users_user_user_permissions" ("user_id");

CREATE UNIQUE INDEX "users_user_user_permissions_user_id_permission_id_43338c45_uniq" ON "users_user_user_permissions" ("user_id", "permission_id");

CREATE INDEX "workspaces_membership_user_id_96a9ee37" ON "workspaces_membership" ("user_id");

CREATE INDEX "workspaces_membership_workspace_id_03c7ef39" ON "workspaces_membership" ("workspace_id");

CREATE INDEX "workspaces_workspace_owner_id_d8b120c0" ON "workspaces_workspace" ("owner_id");
```
