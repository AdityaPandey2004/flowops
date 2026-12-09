"""Credential helpers for external webhook triggers.

Only the SHA-256 hash of a webhook secret is ever persisted. The plaintext is
returned to the owner once, at rotation time.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets

_WEBHOOK_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")


def generate_webhook_id() -> str:
    """Return a URL-safe, unguessable public identifier (192 bits)."""
    return secrets.token_urlsafe(24)


def generate_webhook_secret() -> str:
    """Return a URL-safe webhook secret (256 bits)."""
    return secrets.token_urlsafe(32)


def hash_webhook_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


# Used when no real hash exists to keep hash-comparison work similar for
# unknown webhook IDs and incorrect secrets.
_DUMMY_SECRET_HASH = hash_webhook_secret(secrets.token_urlsafe(32))


def is_valid_webhook_id_format(webhook_id: str) -> bool:
    return _WEBHOOK_ID_PATTERN.fullmatch(webhook_id) is not None


def verify_webhook_secret(
    supplied_secret: str | None,
    stored_hash: str | None,
) -> bool:
    """Constant-time check of a supplied secret against a stored hash."""
    supplied_hash = hash_webhook_secret(supplied_secret or "")
    expected_hash = stored_hash or _DUMMY_SECRET_HASH

    hashes_match = hmac.compare_digest(
        supplied_hash.encode("ascii"),
        expected_hash.encode("ascii"),
    )
    return hashes_match and bool(supplied_secret) and stored_hash is not None
