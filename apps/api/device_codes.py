"""User code generation and normalization for OAuth 2.0 Device Authorization (RFC 8628).

Kept free of Django model/view imports so config/settings.py can reference
generate_user_code directly in OAUTH2_PROVIDER.
"""

import re
import secrets

# RFC 8628 §6.1: 20 unambiguous uppercase consonants — avoids vowels (no
# accidental words) and visually confusing characters (0/O, 1/I/L).
# 8 characters gives 20^8 (~25.6 billion, ~34.6 bits) combinations.
USER_CODE_ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"
USER_CODE_GROUP_SIZE = 4
USER_CODE_GROUPS = 2
USER_CODE_LENGTH = USER_CODE_GROUP_SIZE * USER_CODE_GROUPS


def generate_user_code() -> str:
    """Return a short, human-friendly code formatted as XXXX-XXXX."""
    raw = "".join(secrets.choice(USER_CODE_ALPHABET) for _ in range(USER_CODE_LENGTH))
    return f"{raw[:USER_CODE_GROUP_SIZE]}-{raw[USER_CODE_GROUP_SIZE:]}"


def normalize_user_code(value: str) -> str:
    """Normalize user-typed codes (case-insensitive, ignoring hyphens/spaces)."""
    cleaned = re.sub(r"[^A-Za-z0-9]", "", (value or "")).upper()
    if len(cleaned) == USER_CODE_LENGTH:
        return f"{cleaned[:USER_CODE_GROUP_SIZE]}-{cleaned[USER_CODE_GROUP_SIZE:]}"
    return (value or "").strip().upper()
