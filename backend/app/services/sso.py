"""Company single sign-on: OpenID Connect authorization code flow with PKCE.

It signs in people who already have an active account here; it never creates one.
The ID token comes straight from the provider's token endpoint over TLS, which OpenID
Connect Core 3.1.3.7 accepts in place of checking its signature.
"""
import base64
import hashlib
import json
import os
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlparse

import httpx

from . import DomainError


@dataclass(frozen=True)
class Settings:
    issuer: str = ""
    client_id: str = ""
    client_secret: str = ""
    redirect_uri: str = ""

    @property
    def enabled(self) -> bool:
        return bool(self.issuer and self.client_id and self.redirect_uri)


SETTINGS = Settings(
    issuer=os.getenv("CLAIMS_OIDC_ISSUER", "").rstrip("/"),
    client_id=os.getenv("CLAIMS_OIDC_CLIENT_ID", ""),
    client_secret=os.getenv("CLAIMS_OIDC_CLIENT_SECRET", ""),
    redirect_uri=os.getenv("CLAIMS_OIDC_REDIRECT_URI", ""),
)


def _secure(url: str) -> str:
    parts = urlparse(url)
    if parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1"):
        raise DomainError("The sign-in provider must use HTTPS", 502)
    return url


def discover() -> dict:
    url = _secure(f"{SETTINGS.issuer}/.well-known/openid-configuration")
    document = httpx.get(url, timeout=10).raise_for_status().json()
    for key in ("authorization_endpoint", "token_endpoint"):
        _secure(document[key])
    return document


def begin() -> tuple[str, dict]:
    """Return (provider URL to visit, values to remember until the callback)."""
    pending = {"state": secrets.token_urlsafe(24), "nonce": secrets.token_urlsafe(24),
               "verifier": secrets.token_urlsafe(48), "exp": int(time.time()) + 600}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(pending["verifier"].encode()).digest())
    query = urlencode({
        "response_type": "code", "client_id": SETTINGS.client_id, "redirect_uri": SETTINGS.redirect_uri,
        "scope": "openid email profile", "state": pending["state"], "nonce": pending["nonce"],
        "code_challenge": challenge.decode().rstrip("="), "code_challenge_method": "S256",
    })
    return f"{discover()['authorization_endpoint']}?{query}", pending


def exchange(code: str, verifier: str) -> dict:
    """Swap the code for the ID token and return its claims."""
    response = httpx.post(discover()["token_endpoint"], timeout=10, data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": SETTINGS.redirect_uri,
        "client_id": SETTINGS.client_id, "client_secret": SETTINGS.client_secret,
        "code_verifier": verifier,
    })
    payload = response.raise_for_status().json()["id_token"].split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def verified_email(code: str, state: str, pending: dict | None) -> str:
    if not pending or pending.get("exp", 0) < time.time() or not secrets.compare_digest(
            state.encode(), str(pending.get("state", "")).encode()):
        raise DomainError("This sign-in attempt expired. Start again", 401)
    try:
        claims = exchange(code, pending["verifier"])
    except (httpx.HTTPError, KeyError, ValueError, IndexError) as error:
        raise DomainError("The sign-in provider did not answer correctly", 502) from error
    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    valid = (str(claims.get("iss", "")).rstrip("/") == SETTINGS.issuer and SETTINGS.client_id in audiences
             and claims.get("exp", 0) > time.time() and claims.get("nonce") == pending["nonce"])
    if not valid:
        raise DomainError("The sign-in response could not be trusted", 401)
    if claims.get("email_verified") is not True or not claims.get("email"):
        raise DomainError("Your company account has no verified email address", 401)
    return str(claims["email"]).strip().lower()
