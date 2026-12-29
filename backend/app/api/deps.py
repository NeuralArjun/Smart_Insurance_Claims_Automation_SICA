"""Authentication and role dependencies."""
from fastapi import Depends, Header
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import User
from ..security import read_token
from ..services import DomainError


def get_session():
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def current_user(authorization: str = Header(default=""), session: Session = Depends(get_session, scope="function")) -> User:
    signed = read_token(authorization.removeprefix("Bearer ").strip())
    user = session.get(User, signed[0]) if signed else None
    if user is None or not user.active or user.token_version != signed[1]:
        raise DomainError("Please sign in", 401)
    return user


def require(*roles: str):
    def dependency(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise DomainError("Your role does not allow this", 403)
        return user
    return dependency
