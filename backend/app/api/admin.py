"""Administration of the policy register and of other people's passwords."""
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Policy, User
from ..security import hash_password
from ..services import DomainError, audit
from .deps import get_session, require
from .views import user_view

router = APIRouter(prefix="/api/v1/admin")
_CENT = Decimal("0.01")


class NewPolicy(BaseModel):
    number: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9/-]{2,39}$")
    holder: str = Field(min_length=2, max_length=160)
    vehicle_registration: str = Field(min_length=3, max_length=30)
    start_date: date
    end_date: date
    covered_causes: list[str] = Field(min_length=1, max_length=20)
    deductible: Decimal = Field(ge=0, le=10**9)
    depreciation_percent: Decimal = Field(ge=0, le=100)
    limit: Decimal = Field(gt=0, le=10**12)
    clause: str = Field(default="", max_length=60)

    @field_validator("covered_causes")
    @classmethod
    def clean_causes(cls, causes: list[str]) -> list[str]:
        cleaned = list(dict.fromkeys(c.strip().lower() for c in causes if c.strip()))
        if not cleaned:
            raise ValueError("Name at least one covered cause")
        return cleaned

    @model_validator(mode="after")
    def dates_in_order(self) -> "NewPolicy":
        if self.end_date < self.start_date:
            raise ValueError("The end date is before the start date")
        return self


def _view(policy: Policy) -> dict:
    percent = (Decimal(policy.depreciation_rate) * 100).normalize()
    return {
        "number": policy.number, "holder": policy.holder,
        "vehicle_registration": policy.vehicle_registration, "start_date": policy.start_date,
        "end_date": policy.end_date, "status": policy.status, "covered_causes": policy.covered_causes,
        "deductible": policy.deductible, "depreciation_percent": f"{percent:f}",
        "limit": policy.limit, "clause": policy.clause,
    }


@router.get("/policies")
def list_policies(user: User = Depends(require("admin")),
                  session: Session = Depends(get_session, scope="function")):
    return [_view(p) for p in session.scalars(select(Policy).order_by(Policy.number))]


@router.post("/policies", status_code=201)
def add_policy(body: NewPolicy, user: User = Depends(require("admin")),
               session: Session = Depends(get_session, scope="function")):
    """Stands in for the insurer's policy system, which the claim checks look up."""
    number = body.number.upper()
    if session.get(Policy, number):
        raise DomainError("That policy number is already in the register", 409)
    policy = Policy(
        number=number, holder=body.holder.strip(),
        vehicle_registration=body.vehicle_registration.strip().upper(),
        start_date=body.start_date.isoformat(), end_date=body.end_date.isoformat(), status="active",
        covered_causes=body.covered_causes, deductible=str(body.deductible.quantize(_CENT)),
        depreciation_rate=str(body.depreciation_percent / 100),
        limit=str(body.limit.quantize(_CENT)), clause=body.clause.strip())
    session.add(policy)
    audit.record(session, category="configuration", actor=user, summary=f"Added policy {number}")
    return _view(policy)


class NewPassword(BaseModel):
    password: str = Field(min_length=10, max_length=200)


@router.post("/users/{user_id}/password")
def reset_password(user_id: int, body: NewPassword, user: User = Depends(require("admin")),
                   session: Session = Depends(get_session, scope="function")):
    """Set a temporary password and end that person's existing sign-ins."""
    target = session.get(User, user_id)
    if target is None or target.id == user.id:
        raise DomainError("You cannot change that account", 422)
    target.password_hash = hash_password(body.password)
    target.token_version += 1
    audit.record(session, category="configuration", actor=user,
                 summary=f"Reset the password for {target.name}")
    return user_view(target)
