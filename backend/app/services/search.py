"""Claim search filters (BRD FR-18). Field employees only ever see their own claims."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import Numeric, cast, or_, select
from sqlalchemy.orm import Session

from ..models import Claim, User
from . import DomainError

_LIMIT = 500


@dataclass(frozen=True)
class Filters:
    text: str = ""
    statuses: tuple[str, ...] = ()
    date_from: date | None = None  # incident date
    date_to: date | None = None
    assignee: int | None = None
    amount_min: Decimal | None = None  # assessed amount
    amount_max: Decimal | None = None
    exceptions: bool = False


def assignees(session: Session) -> list[User]:
    return list(session.scalars(select(User).where(User.role == "verifier").order_by(User.name)))


def find_claims(session: Session, user: User, filters: Filters) -> list[Claim]:
    if user.role == "admin" or (user.role == "field" and filters.exceptions):
        raise DomainError("Your role does not allow this", 403)
    query = select(Claim)
    if user.role == "field":
        query = query.where(Claim.created_by == user.id)
    for condition in _conditions(filters):
        query = query.where(condition)
    return list(session.scalars(query.order_by(Claim.queued_at).limit(_LIMIT)))


def _conditions(f: Filters) -> list:
    amount = cast(Claim.assessed_amount, Numeric(14, 2))
    text = f.text.strip()
    like = f"%{text}%"
    wanted = [
        (f.statuses, lambda: Claim.status.in_(f.statuses)),
        (text, lambda: or_(Claim.id.ilike(like), Claim.claimant_name.ilike(like),
                           Claim.policy_number.ilike(like))),
        (f.date_from, lambda: Claim.incident_date >= f.date_from.isoformat()),
        (f.date_to, lambda: Claim.incident_date.between("0", f.date_to.isoformat())),
        (f.assignee is not None, lambda: Claim.assigned_verifier == f.assignee),
        (f.amount_min is not None, lambda: amount >= f.amount_min),
        (f.amount_max is not None, lambda: amount <= f.amount_max),
        (f.exceptions, lambda: Claim.needs_look),
    ]
    return [build() for active, build in wanted if active]
