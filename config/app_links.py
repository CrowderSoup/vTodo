"""Android App Links: the statement that lets the app open vTodo's links.

Android fetches https://<host>/.well-known/assetlinks.json when the app is
installed and checks the app's signing certificate against it. It has to be
served as JSON, with a 200 and no redirect, to anyone (no login).
"""
from django.conf import settings
from django.http import Http404, JsonResponse
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_GET


@require_GET
@cache_control(public=True, max_age=3600)
def assetlinks(request):
    fingerprints = [f.strip().upper() for f in settings.ANDROID_APP_LINK_FINGERPRINTS if f.strip()]
    if not fingerprints:
        raise Http404("App Links aren't set up on this server.")
    statements = [
        {
            "relation": ["delegate_permission/common.handle_all_urls"],
            "target": {
                "namespace": "android_app",
                "package_name": settings.ANDROID_APP_PACKAGE,
                "sha256_cert_fingerprints": fingerprints,
            },
        }
    ]
    return JsonResponse(statements, safe=False)
