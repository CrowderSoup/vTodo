from django.conf import settings
from django.http import HttpResponse
from django.urls import include, path
from django.views.generic import RedirectView
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView
from oauth2_provider.urls import metadata_urlpatterns as oauth2_metadata_urlpatterns

from apps.api.device_oauth import (
    DeviceVerificationView,
    NativeDeviceAuthorizationView,
    NativeTokenView,
    VtodoDCRManagementView,
    VtodoDCRView,
    device_route_disabled,
)
from apps.users.views import HomeView
from config import app_links

urlpatterns = [
    path("up/", lambda request: HttpResponse("OK")),
    path(".well-known/assetlinks.json", app_links.assetlinks, name="assetlinks"),
    path("", RedirectView.as_view(url="/login/", permanent=False)),
    path("login/", include("apps.accounts.urls", namespace="accounts")),
    path("home/", HomeView.as_view(), name="home"),
    path("accounts/", include("allauth.urls")),
    path("board/", include("apps.boards.urls", namespace="boards")),
    path("", include("apps.attachments.urls", namespace="attachments")),
    path("list/", include("apps.boards.urls_list", namespace="list")),
    path("projects/", include("apps.boards.urls_projects", namespace="projects")),
    path("my-work/", include("apps.boards.urls_my_work", namespace="my_work")),
    path("calendar/", include("apps.boards.urls_calendar", namespace="calendar")),
    path("settings/", include("apps.users.urls", namespace="users")),
    path("workspaces/", include("apps.workspaces.urls", namespace="workspaces")),
    path("integrations/", include("apps.integrations.urls", namespace="integrations")),
    path("admin-panel/", include("apps.siteadmin.urls", namespace="siteadmin")),
    # OAuth 2.1 authorization server, for remote MCP clients (Claude) — see
    # config/settings.py:OAUTH2_PROVIDER. RFC 8414 well-known metadata is
    # mounted twice per django-oauth-toolkit's own guidance: once at the
    # domain root (strict form) and once under o/ (fallback form clients
    # also probe for), both pointing at the same o/ issuer.
    path(
        "",
        include((oauth2_metadata_urlpatterns, "oauth2_provider"), namespace="oauth2_metadata"),
    ),
    # RFC 8628 device flow endpoints, DCR guard, and verification page override
    # DOT's defaults (apps/api/device_oauth.py); reverse('oauth2_provider:...')
    # keeps working through the include below. DOT's separate device-confirm
    # and device-grant-status routes are disabled (404).
    path("o/device-authorization/", NativeDeviceAuthorizationView.as_view()),
    path("o/token/", NativeTokenView.as_view()),
    path("o/device/", DeviceVerificationView.as_view()),
    path("o/device-confirm/<slug:client_id>/<slug:user_code>", device_route_disabled),
    path("o/device-grant-status/<slug:client_id>/<slug:user_code>", device_route_disabled),
    path("o/register/", VtodoDCRView.as_view()),
    path("o/register/<str:client_id>/", VtodoDCRManagementView.as_view()),
    path("o/", include("oauth2_provider.urls", namespace="oauth2_provider")),
    # REST API
    path("api/v1/", include("apps.api.urls")),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/redoc/", SpectacularRedocView.as_view(url_name="schema"), name="redoc"),
]

if settings.DEBUG:
    try:
        from debug_toolbar.toolbar import debug_toolbar_urls

        urlpatterns += debug_toolbar_urls()
    except ImportError:
        pass
