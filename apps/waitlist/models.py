from django.db import models


class WaitlistEntry(models.Model):
    """Someone waiting for an invite. A row exists only once they've opened
    the link sent to their email, so every address here is confirmed.

    Being invited and having an account aren't stored here: they're the
    SiteInvite and EmailIdentity with the same email (see services.waiting).
    """

    email = models.EmailField(unique=True)  # lower-cased
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["joined_at"]

    def __str__(self):
        return self.email
