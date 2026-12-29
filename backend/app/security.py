"""Password hashing and signed, short-lived access tokens (standard library only)."""
import base64
import hashlib
import hmac
import json
import os
import time

from .config import TOKEN_SECRET, TOKEN_TTL_SECONDS

_ITERATIONS = 310_000


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    salt_hex, digest_hex = stored.split("$", 1)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), _ITERATIONS)
    return hmac.compare_digest(digest.hex(), digest_hex)


def _sign(body: str) -> str:
    return hmac.new(TOKEN_SECRET.encode(), body.encode(), hashlib.sha256).hexdigest()


def seal_payload(purpose: str, payload: dict) -> str:
    """A signed, tamper-evident value for one purpose; it is not accepted as an access token."""
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
    return f"{body}.{_sign(f'{purpose}:{body}')}"


def open_payload(purpose: str, sealed: str) -> dict | None:
    try:
        body, signature = sealed.split(".", 1)
        if not hmac.compare_digest(signature.encode(), _sign(f"{purpose}:{body}").encode()):
            return None
        return json.loads(base64.urlsafe_b64decode(body))
    except ValueError:
        return None


def issue_token(user_id: int, version: int) -> str:
    payload = json.dumps({"sub": user_id, "exp": int(time.time()) + TOKEN_TTL_SECONDS, "ver": version})
    body = base64.urlsafe_b64encode(payload.encode()).decode()
    return f"{body}.{_sign(body)}"


def read_token(token: str) -> tuple[int, int] | None:
    """Return (user id, token version), or None if the token is forged, malformed or expired."""
    try:
        body, signature = token.split(".", 1)
        if not hmac.compare_digest(signature, _sign(body)):
            return None
        payload = json.loads(base64.urlsafe_b64decode(body))
        # Tokens issued before versions existed count as version 0.
        return (payload["sub"], payload.get("ver", 0)) if payload["exp"] > time.time() else None
    except (ValueError, KeyError):
        return None
