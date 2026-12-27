from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views import View

from apps.users.selectors import is_admin
from apps.waitlist.services import waiting

from .models import SiteInvite, SiteSettings
from .services import InviteError, send_site_invite


class AdminRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        return is_admin(self.request.user)


class DashboardView(AdminRequiredMixin, View):
    def get(self, request):
        site_settings = SiteSettings.load()
        pending_invites = list(SiteInvite.objects.pending())
        context = {
            "site_settings": site_settings,
            "mode_choices": SiteSettings.MODE_CHOICES,
            "pending_invites": pending_invites,
            "waitlist": waiting(),
            "active_tab": "admin",
        }
        return render(request, "siteadmin/dashboard.html", context)


class SignupModeUpdateView(AdminRequiredMixin, View):
    def post(self, request):
        mode = request.POST.get("signup_mode", "").strip()
        valid_modes = {choice for choice, _ in SiteSettings.MODE_CHOICES}
        if mode not in valid_modes:
            messages.error(request, "Not a valid signup mode.")
            return redirect(reverse("siteadmin:dashboard"))

        site_settings = SiteSettings.load()
        site_settings.signup_mode = mode
        site_settings.save(update_fields=["signup_mode"])
        messages.success(request, "Signup mode updated.")
        return redirect(reverse("siteadmin:dashboard"))


class SiteInviteCreateView(AdminRequiredMixin, View):
    """Invite an email address: one typed in, or one from the waitlist."""

    def post(self, request):
        email = request.POST.get("email", "").strip().lower()
        try:
            send_site_invite(email, request.user, request.build_absolute_uri(reverse("accounts:login")))
        except InviteError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"Invited {email}.")
        return redirect(reverse("siteadmin:dashboard"))
