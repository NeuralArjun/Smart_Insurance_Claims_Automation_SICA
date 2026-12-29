"""Human verification: confirm, correct, choose or mark not applicable, with history."""
from sqlalchemy.orm import Session

from ..db import now
from ..models import Claim, ClaimField, User
from . import DomainError, audit
from .claims import active_rules, current_fields
from .fields import BY_NAME, normalise

OPEN_STATUSES = {"PENDING_VERIFICATION", "RETURNED_BY_MANAGER"}


def ensure_open(claim: Claim, actor: User, version: int) -> None:
    if actor.role != "verifier":
        raise DomainError("Only a verifier can change claim fields", 403)
    if claim.status not in OPEN_STATUSES:
        raise DomainError("This claim is not waiting for verification", 409)
    if claim.version != version:
        raise DomainError("This claim changed since you opened it. Reload and try again", 409)


def _describe(label: str, action: str, row: ClaimField, value: str) -> str:
    if action == "na":
        return f"Marked {label.lower()} not applicable"
    if action == "confirm":
        return f"Confirmed {label.lower()}"
    if row.flag == "missing":
        return f"Entered missing {label.lower()}"
    if row.flag == "conflict":
        shown = f"{float(value):,.2f}" if BY_NAME[row.name].kind == "money" else value
        return f"Chose {label.lower()} {shown}"
    return f"Corrected {label.lower()}"


def apply_updates(session: Session, claim: Claim, actor: User, updates: list[dict], version: int) -> None:
    """Each update: {name, action: confirm|edit|na, value?, reason?}. All or nothing."""
    ensure_open(claim, actor, version)
    required = set(active_rules(session).config["required_fields"])
    rows = {row.name: row for row in current_fields(session, claim)}
    for update in updates:
        row, spec = rows.get(update["name"]), BY_NAME.get(update["name"])
        if row is None or spec is None:
            raise DomainError(f"Unknown field {update['name']}", 422)
        action, reason = update["action"], (update.get("reason") or "").strip()
        if action == "confirm":
            if row.flag and row.reviewed_value is None:
                raise DomainError(f"{spec.label} is flagged; correct it or choose a value", 422)
            value = row.reviewed_value if row.reviewed_value is not None else row.value
            status = "confirmed" if value == row.value else "corrected"
            reason = reason or row.reason
        elif action == "na":
            if spec.name in required:
                raise DomainError(f"{spec.label} is required", 422)
            value, status = "", "na"
            reason = reason or "Not applicable to this claim"
        elif action == "edit":
            try:
                value = normalise(spec.kind, update.get("value") or "")
            except ValueError as error:
                raise DomainError(f"{spec.label}: {error}", 422) from error
            if not value or "?" in value:
                raise DomainError(f"{spec.label} needs a complete value", 422)
            if not reason:
                raise DomainError(f"Give a reason for changing {spec.label.lower()}", 422)
            status = "corrected"
        else:
            raise DomainError("Unknown action", 422)
        before = row.reviewed_value if row.reviewed_value is not None else row.value
        audit.record(session, category="verification", claim_id=claim.id, actor=actor,
                     summary=_describe(spec.label, action, row, value),
                     before=before or (row.flag.capitalize() if row.flag else ""),
                     after=value or "Not applicable", reason=reason)
        row.reviewed_value, row.review_status, row.reason = value, status, reason
        row.reviewed_by, row.reviewed_at = actor.name, now()
    claim.version += 1


def ensure_ready_to_submit(session: Session, claim: Claim) -> None:
    open_fields = [BY_NAME[r.name].label for r in current_fields(session, claim) if r.review_status == "pending"]
    if open_fields:
        raise DomainError("Settle these fields first: " + ", ".join(open_fields), 422)


def verified_values(session: Session, claim: Claim) -> dict:
    return {r.name: (r.reviewed_value or "") for r in current_fields(session, claim)}
