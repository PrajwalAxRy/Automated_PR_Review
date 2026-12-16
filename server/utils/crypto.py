"""Authenticated encryption for cookie payloads.

The GitHub access token lives inside the session cookie, so signing alone is not
enough — we encrypt with Fernet (AES-128-CBC + HMAC) keyed off ``SESSION_SECRET``
so the raw token is never readable from the cookie value.
"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


def _fernet(secret: str) -> Fernet:
    """Derive a stable Fernet key from an arbitrary-length secret string."""
    digest = hashlib.sha256(secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(value: str, secret: str) -> str:
    return _fernet(secret).encrypt(value.encode("utf-8")).decode("ascii")


def decrypt(payload: str, secret: str, max_age: int | None = None) -> str | None:
    """Return the plaintext, or ``None`` if the payload is tampered with or expired."""
    try:
        raw = _fernet(secret).decrypt(payload.encode("ascii"), ttl=max_age)
    except (InvalidToken, ValueError, TypeError):
        return None
    return raw.decode("utf-8")
