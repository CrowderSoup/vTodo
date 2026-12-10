"""OAuth 2.0 Device Authorization Grant (RFC 8628) endpoints and verification page.

Wraps django-oauth-toolkit's device flow and DCR views to enforce:
- an explicit client allowlist (settings.VTODO_DEVICE_FLOW_CLIENT_IDS) for the
  device grant, and blocking device_code in open Dynamic Client Registration
- 600s device-code lifetime, scope validation, and oauthlib 4.0.x compatibility
- cache-based rate limiting on /o/device-authorization/ (by IP) and
  POST /o/device/ (by user and IP)
- client binding, expiry, active-user, slow_down, and atomic single-use
  enforcement at /o/token/
- a single-page login-protected verification and approval flow at /o/device/
  with a single generic error for invalid/expired/used codes
"""

import json
from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.cache import cache
from django.db import transaction
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseNotFound, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View
from oauth2_provider.models import (
    DeviceCodeResponse,
    DeviceRequest,
    create_device_grant,
    get_application_model,
    get_device_grant_model,
)
from oauth2_provider.scopes import get_scopes_backend
from oauth2_provider.views.base import TokenView
from oauth2_provider.views.device import DeviceAuthorizationView
from oauth2_provider.views.dynamic_client_registration import (
    DynamicClientRegistrationManagementView,
    DynamicClientRegistrationView,
)
from oauthlib.oauth2 import DeviceApplicationServer

from .device_codes import normalize_user_code

DEVICE_CODE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"

# Single generic error for unknown, expired, used, or disallowed codes on /o/device/.
INVALID_CODE_ERROR = (
    "That code isn't valid or has expired. Check the code in the app or start sign-in again."
)

# Rate limits (window in seconds). Overridable in settings for tests/deploys.
DEFAULT_DEVICE_AUTH_RATE_LIMIT = 20
DEFAULT_DEVICE_AUTH_RATE_WINDOW = 3600
DEFAULT_DEVICE_VERIFY_USER_RATE_LIMIT = 20
DEFAULT_DEVICE_VERIFY_IP_RATE_LIMIT = 30
DEFAULT_DEVICE_VERIFY_RATE_WINDOW = 900


def _no_store_json(data, status=200, headers=None):
    response = JsonResponse(data=data, status=status)
    for k, v in (headers or {}).items():
        if k.lower() != "content-type":
            response[k] = v
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    return response


def _is_allowed_device_client(client_id: str) -> bool:
    allowlist = getattr(settings, "VTODO_DEVICE_FLOW_CLIENT_IDS", set())
    return bool(client_id) and client_id in allowlist


def _client_ip(request) -> str:
    """Caller IP, matching DRF's NUM_PROXIES handling for kamal-proxy."""
    xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
    num_proxies = getattr(settings, "REST_FRAMEWORK", {}).get("NUM_PROXIES")
    if xff and num_proxies:
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        if hops:
            return hops[-min(num_proxies, len(hops))]
    return request.META.get("REMOTE_ADDR", "unknown")


def _within_rate_limit(key: str, limit: int, window_seconds: int) -> bool:
    """Increment a fixed-window cache counter and return True if within limit."""
    if cache.add(key, 1, window_seconds):
        return True
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, window_seconds)
        return True
    return count <= limit


def _device_code_expire_seconds() -> int:
    return int(getattr(settings, "VTODO_DEVICE_CODE_EXPIRE_SECONDS", 600))


class VtodoDeviceApplicationServer(DeviceApplicationServer):
    """DeviceApplicationServer that honours VTODO_DEVICE_CODE_EXPIRE_SECONDS.

    oauthlib's DeviceApplicationServer.__init__ ignores expires_in in **kwargs
    and leaves DeviceAuthorizationEndpoint at its 1800s default.
    """

    def __init__(self, request_validator, verification_uri, **kwargs):
        super().__init__(request_validator, verification_uri=verification_uri, **kwargs)

    @property
    def expires_in(self):
        return _device_code_expire_seconds()


class NativeDeviceAuthorizationView(DeviceAuthorizationView):
    """POST /o/device-authorization/ — starts an RFC 8628 device flow."""

    server_class = VtodoDeviceApplicationServer

    def post(self, request, *args, **kwargs):
        auth_limit = getattr(settings, "DEVICE_AUTH_RATE_LIMIT", DEFAULT_DEVICE_AUTH_RATE_LIMIT)
        auth_window = getattr(settings, "DEVICE_AUTH_RATE_WINDOW", DEFAULT_DEVICE_AUTH_RATE_WINDOW)
        if not _within_rate_limit(f"device_auth_ip:{_client_ip(request)}", auth_limit, auth_window):
            return _no_store_json(
                {
                    "error": "slow_down",
                    "error_description": "Too many authorization requests. Try again later.",
                },
                status=429,
                headers={"Retry-After": str(auth_window)},
            )

        if request.content_type != "application/x-www-form-urlencoded":
            return _no_store_json(
                {
                    "error": "invalid_request",
                    "error_description": "Content-Type must be application/x-www-form-urlencoded.",
                },
                status=400,
            )

        client_id = request.POST.get("client_id", "").strip()
        Application = get_application_model()
        application = Application.objects.filter(client_id=client_id).first() if client_id else None
        if application is not None and (
            not _is_allowed_device_client(client_id)
            or not application.allows_grant_type(Application.GRANT_DEVICE_CODE)
        ):
            return _no_store_json(
                {
                    "error": "unauthorized_client",
                    "error_description": "Client is not authorized for the device authorization grant.",
                },
                status=400,
            )

        # oauthlib checks exact string equality against "application/x-www-form-urlencoded",
        # rejecting valid headers that include "; charset=utf-8". Normalize temporarily.
        original_ct = request.META.get("CONTENT_TYPE")
        if original_ct != "application/x-www-form-urlencoded":
            request.META["CONTENT_TYPE"] = "application/x-www-form-urlencoded"
        try:
            headers, response, status = self.create_device_authorization_response(request)
        finally:
            if original_ct is None:
                request.META.pop("CONTENT_TYPE", None)
            else:
                request.META["CONTENT_TYPE"] = original_ct

        if status != 200:
            body = json.loads(response) if isinstance(response, str) else response
            return _no_store_json(body, status=status, headers=headers)

        # oauthlib 4.0.1+ adds an optional "scope" field that DOT's DeviceCodeResponse rejects.
        response.pop("scope", None)

        if application is None:
            return _no_store_json(
                {"error": "invalid_client", "error_description": "No application found for client_id."},
                status=401,
                headers=headers,
            )

        scopes_backend = get_scopes_backend()
        requested_scope = request.POST.get("scope", "").strip()
        if requested_scope:
            requested_list = requested_scope.split()
            available = set(scopes_backend.get_available_scopes(application=application, request=request))
            if not set(requested_list).issubset(available):
                return _no_store_json(
                    {"error": "invalid_scope", "error_description": "Invalid scope requested."},
                    status=400,
                    headers=headers,
                )
            scope = " ".join(requested_list)
        else:
            scope = " ".join(scopes_backend.get_default_scopes(application=application, request=request))

        device_request = DeviceRequest(client_id=client_id, scope=scope)
        device_response = DeviceCodeResponse(**response)
        grant = create_device_grant(device_request, device_response)

        # Sync the configured interval and backdate last_checked by one interval so
        # the client's first poll receives authorization_pending rather than slow_down,
        # while rapid follow-up polls still trigger slow_down.
        interval = device_response.interval
        get_device_grant_model().objects.filter(pk=grant.pk).update(
            interval=interval,
            last_checked=timezone.now() - timedelta(seconds=interval),
        )

        return _no_store_json(response, status=status, headers=headers)


class NativeTokenView(TokenView):
    """POST /o/token/ — extends DOT's TokenView with hardened RFC 8628 device_code handling."""

    def post(self, request, *args, **kwargs):
        if request.POST.get("grant_type") == DEVICE_CODE_GRANT_TYPE:
            device_code = request.POST.get("device_code", "").strip()
            if not device_code:
                return _no_store_json(
                    {"error": "invalid_request", "error_description": "Missing device_code."},
                    status=400,
                )
            return self.device_flow_token_response(request, device_code, *args, **kwargs)
        return super().post(request, *args, **kwargs)

    def device_flow_token_response(self, request, device_code, *args, **kwargs):
        client_id = request.POST.get("client_id", "").strip()
        if not client_id:
            return _no_store_json(
                {"error": "invalid_client", "error_description": "Missing client_id."},
                status=401,
            )

        Application = get_application_model()
        application = Application.objects.filter(client_id=client_id).first()
        if application is None:
            return _no_store_json({"error": "invalid_client"}, status=401)
        if (
            not _is_allowed_device_client(client_id)
            or not application.allows_grant_type(Application.GRANT_DEVICE_CODE)
        ):
            return _no_store_json({"error": "unauthorized_client"}, status=400)

        DeviceGrant = get_device_grant_model()
        with transaction.atomic():
            grant = (
                # Lock only the grant row: Postgres refuses FOR UPDATE on the
                # nullable side of the outer join that select_related("user")
                # adds (SQLite, which the tests use, doesn't care).
                DeviceGrant.objects.select_for_update(of=("self",))
                .select_related("user")
                .filter(device_code=device_code, client_id=client_id)
                .first()
            )
            if grant is None:
                return _no_store_json({"error": "invalid_grant"}, status=400)
            if grant.is_expired():
                return _no_store_json({"error": "expired_token"}, status=400)
            if grant.status == grant.AUTHORIZATION_PENDING:
                now = timezone.now()
                if now - grant.last_checked < timedelta(seconds=grant.interval):
                    return _no_store_json({"error": "slow_down"}, status=400)
                grant.save(update_fields=["last_checked"])
                return _no_store_json({"error": "authorization_pending"}, status=400)
            if grant.status == grant.DENIED:
                return _no_store_json({"error": "access_denied"}, status=400)
            if grant.status != grant.AUTHORIZED or grant.user is None or not grant.user.is_active:
                return _no_store_json({"error": "invalid_grant"}, status=400)

            url, headers, body, status = self.create_token_response(request)
            data = json.loads(body) if isinstance(body, str) else body
            return _no_store_json(data, status=status, headers=headers)


def _reject_device_grant_in_dcr(body):
    """Return a 400 RFC 7591 error if DCR metadata requests the device_code grant."""
    try:
        data = json.loads(body)
    except (json.JSONDecodeError, ValueError):
        return None  # Let DOT emit its own invalid_client_metadata error.
    if isinstance(data, dict):
        grant_types = data.get("grant_types")
        if isinstance(grant_types, list) and DEVICE_CODE_GRANT_TYPE in grant_types:
            return JsonResponse(
                {
                    "error": "invalid_client_metadata",
                    "error_description": "Dynamic client registration does not allow the device_code grant.",
                },
                status=400,
            )
    return None


class VtodoDCRView(DynamicClientRegistrationView):
    """POST /o/register/ — blocks device_code in open dynamic client registration."""

    def post(self, request, *args, **kwargs):
        rejected = _reject_device_grant_in_dcr(request.body)
        if rejected is not None:
            return rejected
        return super().post(request, *args, **kwargs)


class VtodoDCRManagementView(DynamicClientRegistrationManagementView):
    """PUT /o/register/<client_id>/ — blocks switching a DCR client to device_code."""

    def put(self, request, client_id, *args, **kwargs):
        auth = self._authenticate_registration_request(request, client_id)
        if isinstance(auth, HttpResponse):
            return auth
        rejected = _reject_device_grant_in_dcr(request.body)
        if rejected is not None:
            return rejected
        return super().put(request, client_id, *args, **kwargs)


def device_route_disabled(request, *args, **kwargs):
    """Return 404 for DOT's unused device-confirm and device-grant-status routes."""
    return HttpResponseNotFound()


def _find_device_grant(raw_code: str, *, for_update: bool = False):
    """Look up the most recent DeviceGrant matching raw_code (normalized or exact)."""
    DeviceGrant = get_device_grant_model()
    qs = DeviceGrant.objects.select_for_update() if for_update else DeviceGrant.objects.all()
    normalized = normalize_user_code(raw_code)
    grant = qs.filter(user_code=normalized).order_by("-expires").first()
    if grant is None and raw_code.strip() and raw_code.strip() != normalized:
        grant = qs.filter(user_code=raw_code.strip()).order_by("-expires").first()
    return grant


def _resolve_pending_grant(grant):
    """Return (application, error) for a grant; uses a single generic error for
    unknown, expired, used, or disallowed codes."""
    if grant is None:
        return None, INVALID_CODE_ERROR
    if grant.is_expired():
        return None, INVALID_CODE_ERROR
    if grant.status != grant.AUTHORIZATION_PENDING:
        return None, INVALID_CODE_ERROR
    if not _is_allowed_device_client(grant.client_id):
        return None, INVALID_CODE_ERROR
    Application = get_application_model()
    application = Application.objects.filter(client_id=grant.client_id).first()
    if application is None or not application.allows_grant_type(Application.GRANT_DEVICE_CODE):
        return None, INVALID_CODE_ERROR
    return application, None


def _scope_descriptions(grant):
    all_scopes = get_scopes_backend().get_all_scopes()
    scopes = grant.scope.split() if grant.scope else []
    return [all_scopes.get(scope, scope) for scope in scopes]


class DeviceVerificationView(LoginRequiredMixin, View):
    """GET/POST /o/device/ — user verification and approval page for RFC 8628."""

    template_name = "oauth2_provider/device/verify.html"

    def get(self, request):
        raw_code = request.GET.get("user_code", "").strip()
        if not raw_code:
            return render(request, self.template_name, {"step": "enter_code", "user_code": ""})

        grant = _find_device_grant(raw_code)
        application, error = _resolve_pending_grant(grant)
        if error:
            return render(
                request,
                self.template_name,
                {"step": "enter_code", "user_code": raw_code, "error": error},
            )

        return render(
            request,
            self.template_name,
            {
                "step": "confirm",
                "grant": grant,
                "application": application,
                "is_verified_app": _is_allowed_device_client(grant.client_id),
                "scopes_descriptions": _scope_descriptions(grant),
            },
        )

    def post(self, request):
        user_limit = getattr(
            settings, "DEVICE_VERIFY_USER_RATE_LIMIT", DEFAULT_DEVICE_VERIFY_USER_RATE_LIMIT
        )
        ip_limit = getattr(
            settings, "DEVICE_VERIFY_IP_RATE_LIMIT", DEFAULT_DEVICE_VERIFY_IP_RATE_LIMIT
        )
        window = getattr(
            settings, "DEVICE_VERIFY_RATE_WINDOW", DEFAULT_DEVICE_VERIFY_RATE_WINDOW
        )
        user_ok = _within_rate_limit(f"device_verify_user:{request.user.pk}", user_limit, window)
        ip_ok = _within_rate_limit(f"device_verify_ip:{_client_ip(request)}", ip_limit, window)
        if not user_ok or not ip_ok:
            return render(
                request,
                self.template_name,
                {
                    "step": "enter_code",
                    "user_code": request.POST.get("user_code", "").strip(),
                    "error": "Too many attempts. Please wait a few minutes and try again.",
                },
                status=429,
            )

        raw_code = request.POST.get("user_code", "").strip()
        action = request.POST.get("action", "").strip().lower()

        if not raw_code:
            return render(
                request,
                self.template_name,
                {
                    "step": "enter_code",
                    "user_code": "",
                    "error": "Enter the code shown in the app.",
                },
            )

        if not action:
            grant = _find_device_grant(raw_code)
            _application, error = _resolve_pending_grant(grant)
            if error:
                return render(
                    request,
                    self.template_name,
                    {"step": "enter_code", "user_code": raw_code, "error": error},
                )
            query = urlencode({"user_code": grant.user_code})
            return redirect(f"{reverse('oauth2_provider:device')}?{query}")

        if action not in ("approve", "accept", "deny"):
            return HttpResponseBadRequest("Invalid action.")

        with transaction.atomic():
            grant = _find_device_grant(raw_code, for_update=True)
            application, error = _resolve_pending_grant(grant)
            if error:
                return render(
                    request,
                    self.template_name,
                    {"step": "enter_code", "user_code": raw_code, "error": error},
                )

            approved = action in ("approve", "accept")
            grant.user = request.user
            grant.status = grant.AUTHORIZED if approved else grant.DENIED
            grant.save(update_fields=["user", "status"])

        return render(
            request,
            self.template_name,
            {
                "step": "done",
                "approved": approved,
                "application": application,
                "user_code": grant.user_code,
            },
        )
