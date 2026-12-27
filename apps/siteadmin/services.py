from django.core.cache import cache
from django.core.mail import send_mail

from .models import SiteInvite

INVITE_RATE_LIMIT = 5
INVITE_RATE_WINDOW = 3600  # seconds (1 hour)


class InviteError(Exception):
    """An invite that wasn't sent. The message is safe to show the admin."""


def send_site_invite(email: str, invited_by, login_url: str) -> SiteInvite:
    """Create an invite and email it. If the email can't be sent, no invite is kept."""
    if not email:
        raise InviteError("Enter an email address to invite.")
    rate_key = f"site_invite_rate:{email}"
    count = cache.get(rate_key, 0)
    if count >= INVITE_RATE_LIMIT:
        raise InviteError("Too many invites sent to that address. Try again later.")

    invite = SiteInvite.generate(email, invited_by)
    try:
        send_mail(
            subject="You've been invited to vTodo",
            message=(
                f"{invited_by.display_name or invited_by.username} invited you to join vTodo.\n\n"
                f"Log in at {login_url} with this email address to create your account.\n\n"
                "This invite expires in 7 days."
            ),
            from_email=None,
            recipient_list=[email],
            fail_silently=False,
        )
    except Exception as exc:
        invite.delete()
        raise InviteError("Failed to send invite email. Please try again later.") from exc
    cache.set(rate_key, count + 1, INVITE_RATE_WINDOW)
    return invite
