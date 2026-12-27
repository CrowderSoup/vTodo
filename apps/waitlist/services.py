"""The public waitlist: ask for a spot, confirm it by email, wait for an invite.

Asking stores nothing. The emailed link carries the address, signed, and
opening it is what adds the row. An admin then sends a normal site invite
from the admin page.
"""

import logging

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.db.models import Exists, OuterRef
from django.urls import reverse

from apps.emailauth.models import EmailIdentity
from apps.siteadmin.models import SiteInvite
from config.ratelimit import within_rate_limit

from .models import WaitlistEntry

logger = logging.getLogger(__name__)

SALT = "waitlist-confirm"
CONFIRM_SECONDS = 2 * 24 * 60 * 60
IP_LIMIT, IP_WINDOW = 8, 60 * 60
EMAIL_LIMIT, EMAIL_WINDOW = 3, 24 * 60 * 60


class WaitlistError(Exception):
    """The message is safe to show the person."""


def request_spot(raw_email: str, ip: str) -> None:
    """Email a confirmation link. Someone already on the list, or with an
    account, is told so in the email and not on the page, so the form can't be
    used to find out who uses vTodo."""
    email = (raw_email or "").strip().lower()
    try:
        validate_email(email)
        WaitlistEntry._meta.get_field("email").run_validators(email)
    except ValidationError as exc:
        raise WaitlistError("Enter a valid email address.") from exc
    if not (
        within_rate_limit(f"waitlist_ip:{ip}", IP_LIMIT, IP_WINDOW)
        and within_rate_limit(f"waitlist_email:{email}", EMAIL_LIMIT, EMAIL_WINDOW)
    ):
        raise WaitlistError("Too many tries. Give it a while, then try again.")

    subject, message = _email_for(email)
    try:
        send_mail(subject=subject, message=message, from_email=None, recipient_list=[email], fail_silently=False)
    except Exception as exc:
        logger.exception("Couldn't send a waitlist email")
        raise WaitlistError("We couldn't send the confirmation email. Try again in a minute.") from exc


def _email_for(email: str) -> tuple[str, str]:
    if EmailIdentity.objects.filter(email__iexact=email).exists():
        return (
            "You already have a vTodo account",
            "You asked to join the vTodo waitlist, but this email already has an account.\n\n"
            f"Sign in: {settings.VTODO_PUBLIC_URL}{reverse('accounts:login')}\n",
        )
    if WaitlistEntry.objects.filter(email=email).exists():
        return (
            "You're already on the vTodo waitlist",
            "You're already on the list, so there's nothing more to do. "
            "We'll email this address when your invite is ready.\n",
        )
    token = signing.dumps(email, salt=SALT)
    link = f"{settings.VTODO_PUBLIC_URL}{reverse('waitlist:confirm', args=[token])}"
    return (
        "Confirm your spot on the vTodo waitlist",
        "Someone, hopefully you, asked to join the vTodo waitlist with this email.\n\n"
        f"Confirm your spot: {link}\n\n"
        "The link works for two days. If it wasn't you, ignore this and nothing happens.\n",
    )


def confirm(token: str) -> WaitlistEntry:
    """Add the address in a signed link to the list. Opening it twice is fine."""
    try:
        email = signing.loads(token, salt=SALT, max_age=CONFIRM_SECONDS)
    except signing.SignatureExpired as exc:
        raise WaitlistError("That link has expired. Join the list again and we'll send a new one.") from exc
    except signing.BadSignature as exc:
        raise WaitlistError("That link doesn't work. Check that you copied all of it, or join the list again.") from exc
    return WaitlistEntry.objects.get_or_create(email=email)[0]


def waiting():
    """Everyone on the list without an account yet, longest wait first, each
    with whether they have a live invite or had one before."""
    invites = SiteInvite.objects.filter(email__iexact=OuterRef("email"))
    return (
        WaitlistEntry.objects.filter(~Exists(EmailIdentity.objects.filter(email__iexact=OuterRef("email"))))
        .annotate(
            invite_pending=Exists(SiteInvite.objects.pending().filter(email__iexact=OuterRef("email"))),
            invited_before=Exists(invites),
        )
        .order_by("joined_at", "pk")
    )
