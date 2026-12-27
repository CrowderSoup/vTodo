from django.conf import settings
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views import View

from config.ratelimit import client_ip

from . import services


def _landing(request, status=200, **context):
    context.update(public_url=settings.VTODO_PUBLIC_URL, vjournal_url=settings.VJOURNAL_URL.strip("/"))
    return render(request, "landing/landing.html", context, status=status)


class LandingView(View):
    """The front page. Signed in, it's still the way into the app: the PWA's
    start_url and vJournal's app switcher both point here."""

    def get(self, request):
        if request.user.is_authenticated:
            return redirect(settings.LOGIN_REDIRECT_URL)
        return _landing(request)


class JoinView(View):
    def get(self, request):
        return redirect(reverse("waitlist:landing") + "#waitlist")

    def post(self, request):
        # "company" is a field people can't see. Bots fill it in, and get the
        # same page as everyone else.
        if not request.POST.get("company"):
            email = request.POST.get("email", "")
            try:
                services.request_spot(email, client_ip(request))
            except services.WaitlistError as exc:
                return _landing(request, status=400, error=str(exc), email=email)
        return render(request, "landing/waitlist_status.html", {"status": "sent"})


class ConfirmView(View):
    def get(self, request, token):
        try:
            entry = services.confirm(token)
        except services.WaitlistError as exc:
            return render(request, "landing/waitlist_status.html", {"status": "error", "error": str(exc)}, status=400)
        return render(request, "landing/waitlist_status.html", {"status": "confirmed", "entry": entry})
