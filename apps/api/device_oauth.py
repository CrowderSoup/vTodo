"""OAuth 2.0 Device Authorization Grant (RFC 8628) endpoints and verification page.

Wraps django-oauth-toolkit's device flow views to enforce:
- client grant-type authorization and scope validation at /o/device-authorization/
- oauthlib 4.0.x compatibility (accepting Content-Type charset parameters and
  stripping extra response fields DOT's DeviceCodeResponse dataclass rejects)
- client binding, expiry, active-user, slow_down, and atomic single-use
  enforcement at /o/token/
- a single-page login-protected verification and approval flow at /o/device/
"""

import json
from datetime import timedelta
from urllib.parse import urlencode

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.http import HttpResponseBadRequest, JsonResponse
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

from .device_codes import normalize_user_code

DEVICE_CODE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"


def _no_store_json(data, status=200, headers=None):
    response = JsonResponse(data=data, status=status)
    for k, v in (headers or {}).items():
        if k.lower() != "content-type":
            response[k] = v
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    return response


class NativeDeviceAuthorizationView(DeviceAuthorizationView):
    """POST /o/device-authorization/ — starts an RFC 8628 device flow."""

    def post(self, request, *args, **kwargs):
        if request.content_type != "application/x-www-form-urlencoded":
            return _no_store_json(
                {
                    "error": "invalid_request",
                    "error_description": "Content-Type must be application/x-www-form-urlencoded.",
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

        client_id = request.POST.get("client_id", "").strip()
        Application = get_application_model()
        application = Application.objects.filter(client_id=client_id).first()
        if application is None:
            return _no_store_json(
                {"error": "invalid_client", "error_description": "No application found for client_id."},
                status=401,
                headers=headers,
            )
        if not application.allows_grant_type(Application.GRANT_DEVICE_CODE):
            return _no_store_json(
                {
                    "error": "unauthorized_client",
                    "error_description": "Client is not authorized for the device authorization grant.",
                },
                status=400,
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
        if not application.allows_grant_type(Application.GRANT_DEVICE_CODE):
            return _no_store_json({"error": "unauthorized_client"}, status=400)

        DeviceGrant = get_device_grant_model()
        with transaction.atomic():
            grant = (
                DeviceGrant.objects.select_for_update()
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


def _find_device_grant(raw_code: str, *, for_update: bool = False):
    """Look up the most recent DeviceGrant matching raw_code (normalized or exact)."""
    DeviceGrant = get_device_grant_model()
    qs = DeviceGrant.objects.select_for_update() if for_update else DeviceGrant.objects.all()
    normalized = normalize_user_code(raw_code)
    grant = qs.filter(user_code=normalized).order_by("-expires").first()
    if grant is None and raw_code.strip() and raw_code.strip() != normalized:
        grant = qs.filter(user_code=raw_code.strip()).order_by("-expires").first()
    return grant


def _validate_pending_grant(grant):
    """Return an error string if the grant can't be confirmed, else None."""
    if grant is None:
        return "We couldn't find that code. Check the code shown in the app and try again."
    if grant.is_expired():
        return "That code has expired. Start sign-in again in the app to get a new code."
    if grant.status != grant.AUTHORIZATION_PENDING:
        return "That code has already been used."
    return None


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
        error = _validate_pending_grant(grant)
        if error:
            return render(
                request,
                self.template_name,
                {"step": "enter_code", "user_code": raw_code, "error": error},
            )

        application = get_application_model().objects.filter(client_id=grant.client_id).first()
        if application is None:
            return render(
                request,
                self.template_name,
                {
                    "step": "enter_code",
                    "user_code": raw_code,
                    "error": "The requesting app is no longer registered.",
                },
            )

        return render(
            request,
            self.template_name,
            {
                "step": "confirm",
                "grant": grant,
                "application": application,
                "scopes_descriptions": _scope_descriptions(grant),
            },
        )

    def post(self, request):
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
            error = _validate_pending_grant(grant)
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
            error = _validate_pending_grant(grant)
            if error:
                return render(
                    request,
                    self.template_name,
                    {"step": "enter_code", "user_code": raw_code, "error": error},
                )

            application = get_application_model().objects.filter(client_id=grant.client_id).first()
            if application is None:
                return render(
                    request,
                    self.template_name,
                    {
                        "step": "enter_code",
                        "user_code": raw_code,
                        "error": "The requesting app is no longer registered.",
                    },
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
