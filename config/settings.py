from pathlib import Path

import environ
from django.conf import global_settings
from django.utils.csp import CSP

from apps.accounts.oidc import DEFAULT_NAME, DEFAULT_PROVIDER_ID, oidc_provider_settings
from apps.api.device_codes import generate_user_code

env = environ.Env(
    DEBUG=(bool, False),
    ALLOWED_HOSTS=(list, ["localhost", "127.0.0.1"]),
    CSRF_TRUSTED_ORIGINS=(list, []),
)

BASE_DIR = Path(__file__).resolve().parent.parent

environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("SECRET_KEY", default="django-insecure-change-me-in-production")
# Fernet key for encrypting third-party integration credentials at rest.
# No default: a missing key must fail startup loudly rather than
# silently encrypting real user credentials with a key checked into source control.
# Generate one with:
# `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
INTEGRATIONS_ENCRYPTION_KEY = env("INTEGRATIONS_ENCRYPTION_KEY")
DEBUG = env("DEBUG")
ALLOWED_HOSTS = env("ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env("CSRF_TRUSTED_ORIGINS")

# Emails granted admin access (see apps.users.selectors.is_admin) -- matched against
# verified EmailIdentity emails, which are always stored lower-cased.
ADMIN_EMAILS = [e.strip().lower() for e in env.list("ADMIN_EMAILS", default=[])]

# Trust the X-Forwarded-Proto header from reverse proxies (e.g. DO App Platform)
# so that request.build_absolute_uri() generates https:// URLs correctly.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

if not DEBUG:
    # The app sits behind a TLS-terminating proxy (see SECURE_PROXY_SSL_HEADER
    # above), so it's safe to mark cookies secure-only and enable HSTS here.
    #
    # Kamal-proxy already terminates TLS and redirects http->https at the edge
    # (see proxy.ssl in config/deploy.yml), so SECURE_SSL_REDIRECT defaults off
    # to avoid a redundant/incorrect redirect if SECURE_PROXY_SSL_HEADER isn't
    # seen (e.g. CI, or Kamal's healthcheck reaching the app directly). Flip it
    # on via env if the proxy setup ever changes.
    SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=False)
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_HTTPONLY = True
    # CSRF_COOKIE_HTTPONLY stays off: static/app.js reads the csrftoken cookie
    # to send X-CSRFToken on htmx requests.
    SESSION_COOKIE_SAMESITE = "Lax"
    CSRF_COOKIE_SAMESITE = "Lax"
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=60 * 60 * 24 * 365)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool("SECURE_HSTS_INCLUDE_SUBDOMAINS", default=True)
    # Preload only means anything on a registrable domain; crowdersoup.com
    # (webstead) already sends it, and that covers this subdomain.
    SECURE_HSTS_PRELOAD = env.bool("SECURE_HSTS_PRELOAD", default=False)

INSTALLED_APPS = [
    # Local apps — users first because AUTH_USER_MODEL depends on it
    "apps.users.apps.UsersConfig",
    "apps.workspaces.apps.WorkspacesConfig",
    "apps.accounts.apps.AccountsConfig",
    "apps.emailauth.apps.EmailAuthConfig",
    "apps.teams.apps.TeamsConfig",
    "apps.boards.apps.BoardsConfig",
    "apps.tasks.apps.TasksConfig",
    "apps.attachments.apps.AttachmentsConfig",
    "apps.integrations.apps.IntegrationsConfig",
    "apps.siteadmin.apps.SiteAdminConfig",
    "apps.waitlist.apps.WaitlistConfig",
    # Django contrib
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.sites",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third party
    "django_htmx",
    "whitenoise.runserver_nostatic",
    "rest_framework",
    "rest_framework.authtoken",
    "drf_spectacular",
    "apps.api.apps.ApiConfig",
    "oauth2_provider",
    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "allauth.socialaccount.providers.google",
]

SITE_ID = 1

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        # Settings → API token, plus the per-device tokens the Android app
        # gets from Google sign-in (apps.api.models.DeviceToken).
        "apps.api.authentication.ApiTokenAuthentication",
        # Remote MCP clients' OAuth tokens, forwarded by mcp_server. Listed
        # before SessionAuthentication so a 401 still advertises a scheme.
        # Both honour X-Vtodo-Act-As (apps/api/authentication.py).
        "apps.api.authentication.OAuth2ActAsAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
        "apps.api.permissions.OAuthTokenHasTasksScope",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # Only the anonymous Google sign-in exchange is throttled (see
    # apps.api.views.GoogleSignInView). kamal-proxy is the one proxy in front
    # of the app, so the client is the last X-Forwarded-For hop; without this
    # DRF keys on the whole header, which the client controls.
    "NUM_PROXIES": env.int("DRF_NUM_PROXIES", default=1),
    "DEFAULT_THROTTLE_RATES": {
        "google_sign_in": env("GOOGLE_SIGN_IN_RATE", default="20/hour"),
    },
}

SPECTACULAR_SETTINGS = {
    "TITLE": "vtodo API",
    "DESCRIPTION": "REST API for the vtodo personal task manager.",
    "VERSION": "1.0.0",
}

# vtodo's own public origin (also used by mcp_server and RFC 8628 verification URIs).
VTODO_PUBLIC_URL = env("VTODO_API_URL", default="https://vtodo.crowdersoup.com").rstrip("/")

# Only allowlisted first-party native clients may use the RFC 8628 device flow.
# DCR is open for MCP clients, so without this allowlist anyone could register
# a fake "vChat" client and phish users through /o/device/.
VTODO_DEVICE_FLOW_CLIENT_IDS = {"vchat"}
VTODO_DEVICE_CODE_EXPIRE_SECONDS = 600

# OAuth 2.1 authorization server (django-oauth-toolkit) — lets remote MCP
# clients (Claude Desktop/Code) and native apps (RFC 8628 device flow, e.g.
# vChat) authorize against a vtodo account instead of using a shared static
# token. See mcp_server/server.py, apps/api/device_oauth.py, and
# apps/api/views.py:WhoAmIView for the resource-server side of this.
OAUTH2_PROVIDER = {
    "PKCE_REQUIRED": True,
    "SCOPES": {
        "tasks": "Read and change your tasks, projects, and workspaces",
    },
    "DEFAULT_SCOPES": ["tasks"],
    "ACCESS_TOKEN_EXPIRE_SECONDS": 3600,
    # Counted from when the grant's access token last expired, so a grant
    # in use never runs out. Idle for 30 days, it has to be authorized again.
    "REFRESH_TOKEN_EXPIRE_SECONDS": 60 * 60 * 24 * 30,
    # Refresh tokens don't rotate. With rotation, MCP clients kept getting
    # signed out mid-session. A client that lost a refresh response, or held
    # an older copy of the token, sent the old refresh token again minutes
    # later. Reuse protection took that as theft and revoked the whole grant,
    # which signed out every session using the connector. No grace period
    # covers a retry that comes minutes later. Claude stores these refresh
    # tokens on its own servers.
    "ROTATE_REFRESH_TOKEN": False,
    # Only matters for refresh tokens rotated before rotation was turned off.
    "REFRESH_TOKEN_REUSE_PROTECTION": True,
    # Also how long VtodoOAuth2Validator hands back the same access token
    # when one grant is refreshed several times in a row.
    "REFRESH_TOKEN_GRACE_PERIOD_SECONDS": 120,
    "OAUTH2_VALIDATOR_CLASS": "apps.api.oauth_validators.VtodoOAuth2Validator",
    # RFC 8628 device authorization grant for native apps (e.g. vChat).
    "OAUTH_DEVICE_VERIFICATION_URI": f"{VTODO_PUBLIC_URL}/o/device/",
    "OAUTH_DEVICE_VERIFICATION_URI_COMPLETE": f"{VTODO_PUBLIC_URL}/o/device/?user_code={{user_code}}",
    "OAUTH_DEVICE_USER_CODE_GENERATOR": generate_user_code,
    # Client secrets are long and random, so they skip the password hasher's
    # million rounds (apps/api/hashers.py).
    "CLIENT_SECRET_HASHER": "client_secret_pbkdf2_sha256",
    # MCP clients (e.g. Claude) self-register via RFC 7591 before any user is
    # logged in, so registration can't require an authenticated session —
    # this is the toolkit's "open registration" permission class.
    "DCR_ENABLED": True,
    "DCR_REGISTRATION_PERMISSION_CLASSES": ("oauth2_provider.dcr.AllowAllDCRPermission",),
    # MCP only ever uses authorization_code + PKCE (S256) — lock out the
    # other grant types and weaker PKCE method rather than leave them
    # reachable with no caller needing them.
    "COMPLIANT_BCP_RFC9700_IMPLICIT_GRANT": True,
    "COMPLIANT_BCP_RFC9700_PASSWORD_GRANT": True,
    "COMPLIANT_BCP_RFC9700_PKCE_METHOD": True,
    "COMPLIANT_BCP_RFC9700_ACCESS_TOKEN_TRANSPORT": True,
    "COMPLIANT_BCP_RFC9700_AUTHZ_RESPONSE_ISS": True,
    # RFC 8707: tokens minted for mcp_server's resource (VTODO_MCP_PUBLIC_URL)
    # are forwarded by it to this API, which lives on a different host. Accept
    # that one audience on /api/v1/ only -- see
    # apps/api/views.py:validate_api_resource_token.
    "RESOURCE_SERVER_TOKEN_RESOURCE_VALIDATOR": "apps.api.views.validate_api_resource_token",
}
# Django's own list first, so people's passwords keep its default.
PASSWORD_HASHERS = [*global_settings.PASSWORD_HASHERS, "apps.api.hashers.ClientSecretHasher"]

# mcp_server's public resource identifier, the audience of the OAuth tokens
# it forwards to the API. Its host is where config/asgi.py serves MCP.
VTODO_MCP_RESOURCE_URL = env("VTODO_MCP_PUBLIC_URL", default="")

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # Pages and API JSON, gzipped: List and Board are a few hundred KB of
    # HTML. Below WhiteNoise, which serves static files pre-compressed and
    # answers before this runs. (BREACH: Django masks the CSRF token anew on
    # every response, which is the secret that attack goes after.)
    "django.middleware.gzip.GZipMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "observability.UserMiddleware",
    "observability.profiling.ProfileMiddleware",
    "apps.users.middleware.TimezoneMiddleware",
    "apps.workspaces.middleware.ActiveWorkspaceMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            # One way to say a date everywhere: |short_date, |changed, |day_time.
            "builtins": ["apps.tasks.templatetags.dates"],
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.siteadmin.context_processors.admin_status",
                "apps.workspaces.context_processors.workspace_nav",
                "apps.workspaces.context_processors.vsuite_apps",
                "observability.browser_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": env.db("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}"),
}
# DATABASE_PORT moves the connection to another port of the same server: 25061
# is DigitalOcean's PgBouncer pool, which is named after its database and
# takes the same login (crowder-cloud's docs/database-users.md). It's set in
# config/deploy.yml, so moving onto the pool or off it is a commit, not a
# change to the DATABASE_URL secret.
if env("DATABASE_PORT", default=""):
    DATABASES["default"]["PORT"] = env.int("DATABASE_PORT")
# Production Postgres is DigitalOcean's managed cluster, over TLS: a new
# connection is a TCP and TLS handshake plus a password exchange, before any
# query. So connections are reused, and health checks reopen one the server
# has dropped instead of failing the request.
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True
# Behind DigitalOcean's PgBouncer pool (port 25061, transaction mode; see
# crowder-cloud's docs/database-users.md) our connections are clients of the
# pool, which shares a few real connections with nothing else, so they don't
# count against the cluster's limit. Transaction mode can hand each
# transaction a different server connection, so nothing may outlive one: no
# server-side cursors (.iterator()) and no prepared statements. Turning
# PGBOUNCER on without a pool costs nothing.
PGBOUNCER = env.bool("PGBOUNCER", default=str(DATABASES["default"].get("PORT", "")) == "25061")
POSTGRES = DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql"
if PGBOUNCER:
    DATABASES["default"]["DISABLE_SERVER_SIDE_CURSORS"] = True
    if POSTGRES:
        DATABASES["default"].setdefault("OPTIONS", {})["prepare_threshold"] = None
# The web process (uvicorn, config/asgi.py) keeps a pool of connections.
# Under ASGI Django can't keep a connection between requests: each request
# runs on a thread of its own, so a persistent connection would be left open
# on a thread that's gone. WEB_WORKERS (1) x DB_POOL_MAX (10) at most, all
# PgBouncer clients. The scheduled jobs' thread (config/periodic.py) borrows
# from the same pool. DB_POOL=False keeps a persistent connection per thread
# instead (CONN_MAX_AGE).
DB_POOL = POSTGRES and env.bool("DB_POOL", default=True)
if DB_POOL:
    DATABASES["default"]["CONN_MAX_AGE"] = 0
    DATABASES["default"].setdefault("OPTIONS", {})["pool"] = {
        "min_size": env.int("DB_POOL_MIN", default=1),
        "max_size": env.int("DB_POOL_MAX", default=10 if PGBOUNCER else 3),
        "timeout": env.int("DB_POOL_TIMEOUT", default=10),
        "max_idle": env.int("DB_POOL_MAX_IDLE", default=300),
    }
else:
    DATABASES["default"]["CONN_MAX_AGE"] = env.int("CONN_MAX_AGE", default=600)

AUTH_USER_MODEL = "users.User"
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/home/"
LOGOUT_REDIRECT_URL = "/login/"

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

STORAGES = {
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

def cache_config(redis_url):
    """Redis when a URL is configured. In-memory when it is not.

    The web process uses the cache for invite rate limiting, sessions
    (SESSION_ENGINE, written through to the database), and the scheduled
    jobs' run locks (config/periodic.py). Leaving CELERY_BROKER_URL unset
    lets the board run without Redis.
    """
    if redis_url:
        return {
            "default": {
                "BACKEND": "django.core.cache.backends.redis.RedisCache",
                "LOCATION": redis_url,
            }
        }
    return {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "vtodo-local",
        }
    }


# The Redis URL. Still named for Celery, which vTodo no longer runs, so the
# deploy's existing secret keeps working. Empty means no Redis.
CACHES = cache_config(env("CELERY_BROKER_URL", default=""))
# Sessions read from the cache (Redis in production), written through to the
# database so a Redis restart doesn't sign anyone out. Saves a session query
# on every request.
SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"

# Scheduled jobs: dotted path -> interval in seconds. They run on a thread in
# the web process (config/periodic.py, started by config/asgi.py) when
# RUN_PERIODIC_JOBS is on, which config/deploy.yml sets. Off by default, so
# tests, local runs and management commands don't start it.
RUN_PERIODIC_JOBS = env.bool("RUN_PERIODIC_JOBS", default=False)
PERIODIC_JOBS = {
    "apps.integrations.tasks.sync_all_google_calendar_connections": 600,
    "apps.attachments.tasks.purge_vupload_deletions": 600,
    "apps.api.tasks.purge_expired_device_grants": 3600,
}
# GlitchTip heartbeat monitors, pinged when a scheduled job finishes
# (config/periodic.py). Empty URL: no ping. The URLs are secrets (the UUID is
# the only guard), one monitor per job.
HEARTBEATS = {
    "apps.integrations.tasks.sync_all_google_calendar_connections": env("HEARTBEAT_GCAL_SYNC_URL", default=""),
    "apps.attachments.tasks.purge_vupload_deletions": env("HEARTBEAT_VUPLOAD_PURGE_URL", default=""),
}

# vUpload, the suite's internal file store (attachments). No public hostname:
# http://vupload:8080 on the droplet's Docker network. Either one empty turns
# attachments off.
VUPLOAD_URL = env("VUPLOAD_URL", default="")

# Android App Links: /.well-known/assetlinks.json (config/app_links.py) lets
# the Android app open vTodo links instead of the browser. SHA-256 fingerprints
# of the certificates that sign the app, comma-separated, colon form
# ("AB:CD:..."), from `keytool -list -v -keystore vtodo-release.jks`. Never the
# committed debug key's: its password is public. Empty serves a 404, so links
# stay in the browser.
ANDROID_APP_PACKAGE = "com.crowdersoup.vtodo"
ANDROID_APP_LINK_FINGERPRINTS = env.list("ANDROID_APP_LINK_FINGERPRINTS", default=[])

# The vSuite app switcher by the logo: vTodo's siblings, by their address.
# Empty leaves an app out of the menu.
VJOURNAL_URL = env("VJOURNAL_URL", default="https://vjournal.crowdersoup.com/").rstrip("/") + "/"
VUPLOAD_APP_KEY = env("VUPLOAD_APP_KEY", default="")

# Email
EMAIL_BACKEND = env(
    "EMAIL_BACKEND",
    default="django.core.mail.backends.console.EmailBackend",
)
EMAIL_HOST = env("EMAIL_HOST", default="")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
# Use EMAIL_USE_SSL=True for port 465 (implicit SSL), EMAIL_USE_TLS=True for port 587 (STARTTLS).
# These are mutually exclusive — do not set both to True.
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=False)
EMAIL_USE_SSL = env.bool("EMAIL_USE_SSL", default=False)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="vtodo <noreply@example.com>")

# Logging
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            # trace_id matches the request's trace in GlitchTip ("-" outside one).
            "format": "{levelname} {asctime} {name} trace={trace_id} {message}",
            "style": "{",
        },
    },
    "filters": {
        "trace_id": {"()": "observability.TraceIdFilter"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
            "filters": ["trace_id"],
        },
    },
    "loggers": {
        "apps": {
            "handlers": ["console"],
            "level": "DEBUG",
            "propagate": False,
        },
        "django": {
            "handlers": ["console"],
            "level": "WARNING",
        },
        # mcp_server (vtodo.mcp), which runs in the web process.
        "vtodo": {
            "handlers": ["console"],
            "level": "INFO",
        },
    },
}

# Google OAuth (django-allauth) — settings-based provider app, no DB SocialApp/admin needed.
# Exposed as plain settings too, since apps.integrations.google_calendar reuses the same
# registered OAuth client for its own (separate, incremental-consent) calendar connect flow.
GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID", default="")
GOOGLE_CLIENT_SECRET = env("GOOGLE_CLIENT_SECRET", default="")

# OpenID Connect sign-in (Pocket ID, Authentik, Keycloak, ...) is optional.
# Any missing URL, client id, or secret leaves the provider unregistered, so
# the login page stays Google-only. See apps/accounts/oidc.py for why
# OIDC_PROVIDER_ID must not change once accounts are linked.
OIDC_URL = env("OIDC_URL", default="")
OIDC_CLIENT_ID = env("OIDC_CLIENT_ID", default="")
OIDC_CLIENT_SECRET = env("OIDC_CLIENT_SECRET", default="")
OIDC_PROVIDER_ID = env("OIDC_PROVIDER_ID", default="").strip() or DEFAULT_PROVIDER_ID
OIDC_NAME = env("OIDC_NAME", default="").strip() or DEFAULT_NAME
_oidc_provider = oidc_provider_settings(
    OIDC_URL, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, OIDC_PROVIDER_ID, OIDC_NAME
)
OIDC_ENABLED = _oidc_provider is not None

SOCIALACCOUNT_PROVIDERS = {
    "google": {
        "APP": {
            "client_id": GOOGLE_CLIENT_ID,
            "secret": GOOGLE_CLIENT_SECRET,
            "key": "",
        },
        "SCOPE": ["profile", "email"],
        "AUTH_PARAMS": {"access_type": "online"},
    },
}
if OIDC_ENABLED:
    INSTALLED_APPS.append("allauth.socialaccount.providers.openid_connect")
    SOCIALACCOUNT_PROVIDERS["openid_connect"] = _oidc_provider
SOCIALACCOUNT_ADAPTER = "apps.accounts.adapters.SocialAccountAdapter"
# The User model has no `email` field (email lives on apps.emailauth.EmailIdentity) —
# tell allauth's account app not to assume/sync one.
ACCOUNT_USER_MODEL_EMAIL_FIELD = None
# `username` is an opaque generated slug (see apps.users.models.UserManager), not something
# to show people — prefer the human-entered display name in allauth's messages/templates.
ACCOUNT_USER_DISPLAY = lambda user: user.display_name or user.username  # noqa: E731

# Where presigned attachment URLs point (see VUPLOAD_URL).
VUPLOAD_UPLOAD_ORIGIN = env(
    "VUPLOAD_UPLOAD_ORIGIN", default="https://crowdersoup-vupload.sfo3.digitaloceanspaces.com"
)

# Content Security Policy (Django 6.0 built-in, ContentSecurityPolicyMiddleware).
# Every script and stylesheet is vTodo's own (static/vendor/ holds htmx, oat,
# and vSuite's theme and Markdown editor), and no template has inline script
# or on*= handlers, so scripts are 'self' only: injected markup can't run
# code. Styles still allow inline style="" (templates set a few colours that
# way, and the editor, CodeMirror, adds its own styles as it draws). No form-action: sign-in and the MCP OAuth consent page
# redirect to Google, the OpenID Connect provider, and the client.
SECURE_CSP = {
    "default-src": [CSP.SELF],
    "script-src": [CSP.SELF],
    "style-src": [CSP.SELF, CSP.UNSAFE_INLINE],
    # Avatars from Google, and attachment previews from vUpload's bucket.
    "img-src": [CSP.SELF, "data:", "blob:", "https:"],
    # The browser PUTs attachments straight to vUpload's bucket.
    # ... and, with the browser SDK on, sends errors and traces to GlitchTip.
    "connect-src": [CSP.SELF, VUPLOAD_UPLOAD_ORIGIN]
    + (["https://errors.crowder.cloud"] if env("SENTRY_BROWSER_DSN", default="") else []),
    "font-src": [CSP.SELF],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
}

if DEBUG:
    try:
        import debug_toolbar  # noqa: F401

        INSTALLED_APPS += ["debug_toolbar"]
        MIDDLEWARE.insert(1, "debug_toolbar.middleware.DebugToolbarMiddleware")
        INTERNAL_IPS = ["127.0.0.1"]
    except ImportError:
        pass

# Error tracking, request tracing, and logs to GlitchTip (observability/).
# Off without SENTRY_DSN. SENTRY_COMPONENT names the process ("web"; the
# standalone mcp_server starts its own).
import observability  # noqa: E402

observability.init(env("SENTRY_COMPONENT", default="web"))
