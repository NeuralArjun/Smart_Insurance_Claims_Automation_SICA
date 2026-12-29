"""Remove evidence and extracted personal data from claims closed longer than the retention period.

The claim register entry and the append-only activity log are kept.
"""
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import storage
from ..db import now
from ..models import Assessment, Claim, ClaimField, Document, User
from . import audit
from .claims import active_rules


def due(session: Session) -> list[Claim]:
    days = active_rules(session).config.get("retention_days", 0)
    if days <= 0:  # 0 means keep everything
        return []
    cutoff = now() - timedelta(days=days)
    return list(session.scalars(select(Claim).where(
        Claim.status == "CLOSED", Claim.purged_at.is_(None), Claim.closed_at < cutoff).order_by(Claim.id)))


def _erase(session: Session, claim: Claim) -> None:
    for document in session.scalars(select(Document).where(Document.claim_id == claim.id)):
        if document.object_key:
            storage.delete(document.object_key)
        document.object_key = ""
        document.status = "removed" if document.status == "removed" else "deleted"
        document.filename, document.note = "Deleted file", "Removed under the retention policy"
    for field in session.scalars(select(ClaimField).where(ClaimField.claim_id == claim.id)):
        field.value, field.reviewed_value, field.reason, field.note = "", None, "", ""
        field.candidates, field.bbox = [], None
    for assessment in session.scalars(select(Assessment).where(Assessment.claim_id == claim.id)):
        assessment.results = [{**result, "reason": ""} for result in assessment.results]
        assessment.risk_flags = []
    claim.contact, claim.description, claim.summary = "", "", ""
    claim.purged_at = now()


def purge(session: Session, actor: User, claim_ids: list[str]) -> list[str]:
    """Delete only claims that are due right now, whatever else was asked for."""
    chosen = [claim for claim in due(session) if claim.id in set(claim_ids)]
    for claim in chosen:
        _erase(session, claim)
        audit.record(session, category="retention", claim_id=claim.id, actor=actor,
                     summary="Deleted evidence and extracted data under the retention policy")
    return [claim.id for claim in chosen]
