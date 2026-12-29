"""Sign-in endpoints. Replace with the company OIDC provider for production."""
import logging
import time
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..config import DEMO_MODE, LLM_ENABLED
from ..models import User
from ..security import hash_password, issue_token, open_payload, seal_payload, verify_password
from ..services import DomainError, audit, mfa, sso
from .deps import current_user, get_session
from .views import user_view

router = APIRouter(prefix="/api/v1")
_failures: dict[str, list[float]] = {}
_WINDOW, _LIMIT, _ADDRESS_LIMIT = 900, 5, 30
_DUMMY_HASH = hash_password("no such account")


def _recent(key: str) -> list[float]:
    return [t for t in _failures.get(key, []) if time.time() - t < _WINDOW]


log = logging.getLogger(__name__)
_SSO_COOKIE = "claims_sso"


def _fail(*keys: str) -> None:
    if len(_failures) > 10_000:
        _failures.clear()
    for key in keys:
        _failures[key] = [*_recent(key), time.time()]


def _use_code(session: Session, user: User, code: str) -> bool:
    """Accept an authenticator code once."""
    step = mfa.matching_step(mfa.open_sealed(user.totp_secret), code.strip(), user.totp_last_step)
    if step is None:
        return False
    return session.execute(update(User).where(User.id == user.id, User.totp_last_step < step)
                           .values(totp_last_step=step)).rowcount == 1


class Login(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)
    code: str = Field(default="", max_length=12)


class Code(BaseModel):
    code: str = Field(max_length=12)


class DemoLogin(BaseModel):
    role: str


def _signed_in(session: Session, user: User) -> dict:
    audit.record(session, category="signin", summary="Signed in", actor=user)
    return {"token": issue_token(user.id, user.token_version), "user": user_view(user)}


@router.get("/config")
def public_config():
    return {"demo_mode": DEMO_MODE, "ai_vision": LLM_ENABLED, "sso_enabled": sso.SETTINGS.enabled}


@router.post("/auth/login")
def login(body: Login, request: Request, session: Session = Depends(get_session, scope="function")):
    email = body.email.strip().lower()
    address = request.client.host if request.client else "unknown"
    # Keyed by account and address together, so a stranger cannot lock the real user out.
    pair = f"{address}|{email}"
    if len(_recent(pair)) >= _LIMIT or len(_recent(address)) >= _ADDRESS_LIMIT:
        raise DomainError("Too many attempts. Try again in 15 minutes", 429)
    user = session.scalars(select(User).where(User.email == email, User.active)).first()
    valid = verify_password(body.password, user.password_hash if user else _DUMMY_HASH)
    if user is None or not valid:
        _fail(pair, address)
        raise DomainError("Email or password is incorrect", 401)
    if user.totp_enabled and not _use_code(session, user, body.code):
        if body.code:
            _fail(pair, address)
        return JSONResponse({"detail": "Enter the current code from your authenticator app",
                             "mfa_required": True}, status_code=401)
    _failures.pop(pair, None)
    return _signed_in(session, user)


@router.post("/auth/demo")
def demo_login(body: DemoLogin, session: Session = Depends(get_session, scope="function")):
    if not DEMO_MODE:
        raise DomainError("Demo sign-in is disabled", 404)
    user = session.scalars(select(User).where(
        User.role == body.role, User.active, User.totp_enabled.is_(False)).order_by(User.id)).first()
    if user is None:
        raise DomainError("No demo user for that role", 404)
    return _signed_in(session, user)


@router.get("/auth/me")
def me(user: User = Depends(current_user)):
    return user_view(user)


@router.post("/auth/mfa/setup")
def mfa_setup(user: User = Depends(current_user), session: Session = Depends(get_session, scope="function")):
    account = session.get(User, user.id)
    if account.totp_enabled:
        raise DomainError("Two-step sign-in is already on", 409)
    secret = mfa.new_secret()
    account.totp_secret = mfa.seal(secret)
    return {"secret": secret, "uri": mfa.setup_uri(secret, account.email)}


def _switch_mfa(session: Session, user: User, code: str, turn_on: bool) -> dict:
    account = session.get(User, user.id)
    key = f"mfa|{user.id}"
    if len(_recent(key)) >= _LIMIT:
        raise DomainError("Too many attempts. Try again in 15 minutes", 429)
    if account.totp_enabled == turn_on or not account.totp_secret:
        raise DomainError("Nothing to change. Reload and try again", 409)
    if not _use_code(session, account, code):
        _fail(key)
        raise DomainError("That code is not correct", 422)
    account.totp_enabled = turn_on
    if not turn_on:
        account.totp_secret = ""
    audit.record(session, category="configuration", actor=account,
                 summary=f"Turned two-step sign-in {'on' if turn_on else 'off'}")
    return {"mfa_enabled": turn_on}


@router.post("/auth/mfa/enable")
def mfa_enable(body: Code, user: User = Depends(current_user), session: Session = Depends(get_session, scope="function")):
    return _switch_mfa(session, user, body.code, True)


@router.post("/auth/mfa/disable")
def mfa_disable(body: Code, user: User = Depends(current_user), session: Session = Depends(get_session, scope="function")):
    return _switch_mfa(session, user, body.code, False)


@router.get("/auth/sso/start")
def sso_start(request: Request):
    if not sso.SETTINGS.enabled:
        raise DomainError("Single sign-on is not set up", 404)
    try:
        url, pending = sso.begin()
    except (httpx.HTTPError, KeyError, ValueError, DomainError):
        log.exception("Could not reach the sign-in provider")
        return RedirectResponse(f"/#sso_error={quote('The sign-in provider could not be reached')}", 302)
    response = RedirectResponse(url, 302)
    response.set_cookie(_SSO_COOKIE, seal_payload("sso", pending), max_age=600, httponly=True,
                        samesite="lax", secure=request.url.scheme == "https", path="/api/v1/auth/sso")
    return response


@router.get("/auth/sso/callback")
def sso_callback(request: Request, code: str = "", state: str = "",
                 session: Session = Depends(get_session, scope="function")):
    """The token goes back in the URL fragment, which browsers never send to a server."""
    pending = open_payload("sso", request.cookies.get(_SSO_COOKIE, ""))
    try:
        if not sso.SETTINGS.enabled or not code:
            raise DomainError("Sign-in was cancelled", 401)
        email = sso.verified_email(code, state, pending)
        user = session.scalars(select(User).where(User.email == email, User.active)).first()
        if user is None:
            raise DomainError("There is no active account for that email. Ask an administrator", 403)
        target = f"/#sso={_signed_in(session, user)['token']}"
    except DomainError as error:
        target = f"/#sso_error={quote(str(error))}"
    response = RedirectResponse(target, 302)
    response.delete_cookie(_SSO_COOKIE, path="/api/v1/auth/sso")
    return response
