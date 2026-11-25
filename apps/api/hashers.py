"""How OAuth client secrets are stored (config/settings.py:OAUTH2_PROVIDER).

django-oauth-toolkit stores a client's secret hashed, with Django's password
hasher by default: PBKDF2 at over a million rounds, so each token request from
a client with a secret (the claude.ai connector refreshing, say) spent 1-3 s of
CPU checking it. Those rounds are there to slow down guessing a password a
person chose. A client secret is 128 random characters that we generated
(CLIENT_SECRET_GENERATOR_LENGTH), far past guessing however fast each guess is,
so one round of salted HMAC-SHA256 keeps it just as safe.

Secrets stored before this change are re-hashed the first time their client
signs in with them (apps/api/oauth_validators.py:FastClientSecrets).
"""

from django.contrib.auth.hashers import PBKDF2PasswordHasher


class ClientSecretHasher(PBKDF2PasswordHasher):
    algorithm = "client_secret_pbkdf2_sha256"
    iterations = 1
