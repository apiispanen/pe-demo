"""Authentication for the web app.

Deliberately minimal and self-contained — a single demo account, a signed
session cookie, and PBKDF2 password hashing from the standard library (no bcrypt
dependency). It is enough to gate the demo and to show a client that the surface
is protected; it is *not* a production identity system, and the code says so.

The demo credentials are configurable via the environment
(`AUTH_USERNAME` / `AUTH_PASSWORD`) and default to a documented pair so the app
runs out of the box.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass

# Documented defaults so `python -m fderag.webapp` works with no configuration.
DEFAULT_USERNAME = "analyst"
DEFAULT_PASSWORD = "pe-demo-2026"  # noqa: S105 - intentional demo credential

_PBKDF2_ROUNDS = 200_000


def hash_password(password: str, salt: bytes | None = None) -> str:
    """PBKDF2-HMAC-SHA256 hash, stored as ``salt$hash`` in hex."""
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ROUNDS)
    return f"{salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Constant-time verification against a stored ``salt$hash``."""
    try:
        salt_hex, hash_hex = stored.split("$", 1)
        salt = bytes.fromhex(salt_hex)
    except (ValueError, TypeError):
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ROUNDS)
    return hmac.compare_digest(dk.hex(), hash_hex)


@dataclass(frozen=True)
class User:
    username: str
    display_name: str


class UserStore:
    """A one-account store built from the environment.

    Passwords are hashed at construction; the plaintext is never retained. Swap
    this class for a real directory (LDAP, a users table, an OIDC provider) and
    the rest of the app is unchanged — it only ever calls ``authenticate``.
    """

    def __init__(self, username: str, password: str, display_name: str | None = None) -> None:
        self._username = username
        self._hash = hash_password(password)
        self._display_name = display_name or username.title()

    def authenticate(self, username: str, password: str) -> User | None:
        if not username or not password:
            return None
        # Compare the username in constant time too, so timing does not reveal
        # whether the username exists.
        user_ok = hmac.compare_digest(username, self._username)
        pass_ok = verify_password(password, self._hash)
        if user_ok and pass_ok:
            return User(username=self._username, display_name=self._display_name)
        return None

    def get(self, username: str) -> User | None:
        if username == self._username:
            return User(username=self._username, display_name=self._display_name)
        return None


def build_user_store() -> UserStore:
    username = os.getenv("AUTH_USERNAME", DEFAULT_USERNAME)
    password = os.getenv("AUTH_PASSWORD", DEFAULT_PASSWORD)
    return UserStore(username, password)


def session_secret() -> str:
    """Secret that signs the session cookie.

    A stable value keeps sessions valid across restarts; if unset we generate a
    per-process random one (sessions reset on restart, which is fine for a demo)
    and warn, since a fixed secret is what you actually want in deployment.
    """
    secret = os.getenv("SESSION_SECRET")
    if secret:
        return secret
    print(
        "[auth] SESSION_SECRET not set — generating an ephemeral one. "
        "Sessions will not survive a restart. Set SESSION_SECRET for persistence."
    )
    return secrets.token_hex(32)
