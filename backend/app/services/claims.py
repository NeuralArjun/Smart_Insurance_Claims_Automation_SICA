"""Claim intake, evidence storage and draft assembly."""
import hashlib

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import storage
from ..config import TENANT
from ..db import now
from ..models import Claim, ClaimField, Document, RuleSet, User
from . import DomainError, assembly, audit, docintel, uploads
from .fields import normalise
from .notifications import notify

# Statuses in which the field employee may still add evidence.
FIELD_EDITABLE = {"DRAFT", "UPLOADED", "RETURNED_BY_VERIFIER", "NEEDS_FIELD_ACTION"}
# Only uploads that were never read may be withdrawn; anything submitted stays as evidence.
_REMOVABLE = {"stored", "quarantined"}


def active_rules(session: Session) -> RuleSet:
    rules = session.scalars(select(RuleSet).where(RuleSet.active)).first()
    if rules is None:
        raise DomainError("No active rule set is configured", 503)
    return rules


def get_claim(session: Session, claim_id: str) -> Claim:
    claim = session.get(Claim, claim_id)
    if claim is None or claim.tenant != TENANT:
        raise DomainError("Claim not found", 404)
    return claim


def ensure_can_view(user: User, claim: Claim) -> None:
    """Field employees see their own claims; other claim roles see all. Admins configure only."""
    if user.role == "admin" or (user.role == "field" and claim.created_by != user.id):
        raise DomainError("Claim not found", 404)


def set_status(claim: Claim, status: str) -> None:
    claim.status = status
    if status in ("APPROVED", "REJECTED"):
        claim.outcome = status
    claim.queued_at = now()
    claim.version += 1


def _next_id(session: Session, model, prefix: str, start: int) -> str:
    highest = session.scalar(select(func.max(model.id)).where(model.id.like(f"{prefix}-%")))
    return f"{prefix}-{(int(highest.split('-')[1]) + 1 if highest else start):06d}"


def create_claim(session: Session, actor: User, data: dict, idempotency_key: str | None = None) -> Claim:
    if idempotency_key:
        existing = session.scalars(select(Claim).where(Claim.idempotency_key == idempotency_key)).first()
        if existing:
            if existing.created_by != actor.id:
                raise DomainError("Idempotency key already used", 409)
            return existing
    values = {**data, "vehicle_registration": data.get("vehicle_registration", "").upper().strip()}
    values["reported_date"] = values.get("reported_date") or now().date().isoformat()
    values["branch"] = (values.get("branch") or actor.region or "").strip()
    for key in ("incident_date", "reported_date"):
        if values.get(key):
            try:
                values[key] = normalise("date", values[key])
            except ValueError as error:
                raise DomainError(str(error), 422) from error
    claim = Claim(id=_next_id(session, Claim, "CLM", 301), tenant=TENANT, created_by=actor.id,
                  idempotency_key=idempotency_key, **values)
    session.add(claim)
    session.flush()
    audit.record(session, category="intake", summary="Created claim", claim_id=claim.id, actor=actor,
                 after="Draft")
    return claim


def add_file(session: Session, claim: Claim, actor: User, filename: str, data: bytes) -> Document:
    """Validate then store. Rejected files are recorded as quarantined and never processed."""
    if claim.status not in FIELD_EDITABLE:
        raise DomainError("Evidence cannot be added at this stage", 409)
    config = active_rules(session).config
    name = filename.replace("\\", "/").rsplit("/", 1)[-1][:200] or "upload"
    digest = hashlib.sha256(data).hexdigest()
    existing = session.scalars(select(Document).where(
        Document.claim_id == claim.id, Document.sha256 == digest,
        Document.status != "removed")).first()
    if existing:
        return existing
    verdict = uploads.validate_upload(name, data, config["max_file_mb"], config["max_pages"])
    document = Document(
        id=_next_id(session, Document, "DOC", 181), claim_id=claim.id, filename=name,
        mime=verdict.mime, size=len(data), sha256=digest, page_count=verdict.pages,
        object_key=storage.put(data) if verdict.ok else "",
        status="stored" if verdict.ok else "quarantined", note=verdict.reason,
    )
    session.add(document)
    session.flush()
    summary = f"Uploaded {name}" if verdict.ok else f"Quarantined {name}: {verdict.reason}"
    audit.record(session, category="upload", summary=summary, claim_id=claim.id, actor=actor,
                 details={"file_id": document.id, "sha256": digest})
    return document


def stored_documents(session: Session, claim_id: str) -> list[Document]:
    return list(session.scalars(select(Document).where(
        Document.claim_id == claim_id,
        Document.status.not_in(("quarantined", "removed"))).order_by(Document.id)))


def remove_file(session: Session, claim: Claim, actor: User, file_id: str) -> str:
    """Withdraw a wrong upload. Returns the key of the stored copy, for the caller to delete."""
    if claim.status not in FIELD_EDITABLE:
        raise DomainError("Files cannot be removed at this stage", 409)
    document = session.get(Document, file_id)
    if document is None or document.claim_id != claim.id or document.status == "removed":
        raise DomainError("File not found", 404)
    if document.status not in _REMOVABLE:
        raise DomainError("This file was already submitted as evidence", 409)
    key, document.object_key, document.status = document.object_key, "", "removed"
    audit.record(session, category="upload", summary=f"Removed {document.filename}", claim_id=claim.id,
                 actor=actor, details={"file_id": document.id, "sha256": document.sha256})
    if claim.status == "UPLOADED" and not stored_documents(session, claim.id):
        set_status(claim, "DRAFT")
    return key


def custom_types(session: Session) -> tuple:
    """Administrator-defined document types in the hashable form the reader takes."""
    return tuple((d["key"], tuple(d["keywords"]))
                 for d in active_rules(session).config.get("custom_documents", []))


def record_reading(session: Session, file_id: str, reading: dict) -> None:
    document = session.get(Document, file_id)
    document.status, document.note = "processed", reading["note"]
    document.category, document.category_confidence = reading["category"], reading["confidence"]
    document.extraction_method = reading["method"]


def record_unreadable(session: Session, file_id: str, error: Exception) -> None:
    document = session.get(Document, file_id)
    document.status, document.note = "failed", f"Could not be read ({type(error).__name__})"
    audit.record(session, category="extraction", claim_id=document.claim_id,
                 summary=f"Could not read {document.filename}")


def request_evidence(session: Session, claim_id: str) -> None:
    """Nothing could be read, so the claim goes back to the person who captured it."""
    claim = get_claim(session, claim_id)
    set_status(claim, "NEEDS_FIELD_ACTION")
    claim.return_reason = "None of the files could be read. Add clearer photos or documents."
    audit.record(session, category="extraction", claim_id=claim_id, after="Needs field action",
                 summary="Asked the field employee for readable evidence")
    notify(session, f"{claim_id}: {claim.return_reason}", claim_id, user_id=claim.created_by)


def assemble_draft(session: Session, claim_id: str, candidates: list[dict]) -> int:
    """Write a new extraction version; earlier versions stay. Returns the number of flagged fields."""
    claim = get_claim(session, claim_id)
    rules = active_rules(session)
    claim.extraction_version += 1
    rows = assembly.assemble(candidates, rules.config["confidence_threshold"])
    for row in rows:
        session.add(ClaimField(
            claim_id=claim_id, extraction_version=claim.extraction_version, name=row["name"],
            value=row["value"], confidence=row["confidence"], source_file_id=row["file_id"],
            page=row["page"], bbox=row["bbox"], method=row["method"], flag=row["flag"],
            note=row["note"], candidates=row["candidates"]))
    flagged = sum(1 for r in rows if r["flag"])
    set_status(claim, "PENDING_VERIFICATION")
    claim.return_reason = ""
    if claim.assigned_verifier is None:
        verifier = session.scalars(select(User).where(User.role == "verifier", User.active)).first()
        claim.assigned_verifier = verifier.id if verifier else None
    audit.record(session, category="extraction", claim_id=claim_id,
                 summary=f"Filled claim draft, {flagged} fields flagged",
                 after="Pending verification", rule_version=rules.version,
                 details={"extraction_version": claim.extraction_version})
    notify(session, f"{claim_id} is ready for verification", claim_id, role="verifier")
    return flagged


def current_fields(session: Session, claim: Claim) -> list[ClaimField]:
    return list(session.scalars(select(ClaimField).where(
        ClaimField.claim_id == claim.id, ClaimField.extraction_version == claim.extraction_version,
    ).order_by(ClaimField.id)))
