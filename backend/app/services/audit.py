"""Tamper-evident activity log: each entry hashes the one before it."""
import hashlib
import json
from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..db import now
from ..models import AuditEvent

SYSTEM = ("Claims system", "system")


def _digest(e: AuditEvent) -> str:
    payload = json.dumps(
        [e.prev_hash, e.at.isoformat(), e.claim_id, e.actor_name, e.actor_role, e.category,
         e.summary, e.before, e.after, e.reason, e.details, e.rule_version],
        sort_keys=True, default=str,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def record(session: Session, *, category: str, summary: str, claim_id: str = "", actor=None,
           before: str = "", after: str = "", reason: str = "", details: dict | None = None,
           rule_version: str = "", at: datetime | None = None) -> AuditEvent:
    """Append one entry. `actor` is a User, or None for the system."""
    name, role = (actor.name, actor.role) if actor is not None else SYSTEM
    _serialise_writers(session)
    last = session.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(1)).first()
    event = AuditEvent(
        at=at or now(), claim_id=claim_id, actor_name=name, actor_role=role, category=category,
        summary=summary[:300], before=before, after=after, reason=reason,
        details=details or {}, rule_version=rule_version, prev_hash=last.hash if last else "",
    )
    event.hash = _digest(event)
    session.add(event)
    session.flush()
    return event


def _serialise_writers(session: Session) -> None:
    """Hold the write lock until commit, so two writers cannot chain from the same entry."""
    session.flush()
    if session.get_bind().dialect.name == "sqlite":
        session.execute(text("UPDATE rule_sets SET active = active WHERE 1 = 0"))
    else:
        session.execute(text("SELECT pg_advisory_xact_lock(727001)"))


def view(event: AuditEvent) -> dict:
    """The JSON shape of one log entry, shared by the API and the history tool."""
    return {
        "id": event.id, "at": event.at.isoformat() + "Z", "claim_id": event.claim_id, "actor": event.actor_name,
        "role": event.actor_role, "category": event.category, "summary": event.summary,
        "before": event.before, "after": event.after, "reason": event.reason,
        "rule_version": event.rule_version,
    }


def verify_chain(session: Session) -> bool:
    previous = ""
    for event in session.scalars(select(AuditEvent).order_by(AuditEvent.id)):
        if event.prev_hash != previous or event.hash != _digest(event):
            return False
        previous = event.hash
    return True
