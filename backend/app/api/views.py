"""JSON shapes returned by the API."""
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AuditEvent, Claim, Document, User
from ..services import audit, claims, checks, rules
from ..services.fields import BY_NAME

event_view = audit.view


def iso(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def user_view(user: User) -> dict:
    return {"id": user.id, "name": user.name, "email": user.email, "role": user.role, "active": user.active,
            "region": user.region, "mfa_enabled": user.totp_enabled}


def claim_row(claim: Claim) -> dict:
    return {
        "id": claim.id, "status": claim.status, "claim_type": claim.claim_type,
        "claimant_name": claim.claimant_name, "policy_number": claim.policy_number,
        "incident_date": claim.incident_date, "claimed_amount": claim.claimed_amount,
        "assessed_amount": claim.assessed_amount, "check_label": claim.check_label,
        "needs_look": claim.needs_look, "queued_at": iso(claim.queued_at),
        "created_at": iso(claim.created_at), "return_reason": claim.return_reason,
        "branch": claim.branch, "reported_date": claim.reported_date, "outcome": claim.outcome,
        "closed_at": iso(claim.closed_at),
    }


def document_view(document: Document, names: dict[str, str]) -> dict:
    return {
        "id": document.id, "filename": document.filename, "category": document.category,
        "label": names.get(document.category, "Unclassified"), "status": document.status,
        "confidence": document.category_confidence, "pages": document.page_count,
        "note": document.note, "method": document.extraction_method, "sha256": document.sha256,
    }


def claim_detail(session: Session, claim: Claim, user: User) -> dict:
    documents = list(session.scalars(select(Document).where(
        Document.claim_id == claim.id, Document.status != "removed").order_by(Document.id)))
    creator = session.get(User, claim.created_by)
    rows = claims.current_fields(session, claim)
    config = claims.active_rules(session).config
    names = rules.labels(config)
    fields = []
    for row in rows:
        spec = BY_NAME[row.name]
        source = next((d for d in documents if d.id == row.source_file_id), None)
        options = [{"value": c["value"], "file_id": c["file_id"],
                    "label": names.get(c["category"], "Document")} for c in row.candidates]
        fields.append({
            "name": row.name, "label": spec.label, "group": spec.group, "kind": spec.kind,
            "value": row.value, "confidence": row.confidence, "flag": row.flag, "note": row.note,
            "source_file_id": row.source_file_id,
            "source_label": names.get(source.category, "Document") if source else "",
            "page": row.page, "bbox": row.bbox, "method": row.method, "options": options,
            "review_status": row.review_status, "reviewed_value": row.reviewed_value,
            "reviewed_by": row.reviewed_by, "reviewed_at": iso(row.reviewed_at), "reason": row.reason,
            "required": row.name in config["required_fields"],
        })
    assessment = checks.latest_assessment(session, claim.id)
    required_role = checks.QUEUE_ROLE.get(claim.status)
    if user.role == "field":
        assessment = None
    return {
        **claim_row(claim),
        **({"check_label": "", "needs_look": False} if user.role == "field" else {}),
        "contact": claim.contact, "location": claim.location, "description": claim.description,
        "vehicle_registration": claim.vehicle_registration, "workshop_name": claim.workshop_name,
        "workshop_address": claim.workshop_address, "summary": "" if user.role == "field" else claim.summary, "version": claim.version,
        "extraction_version": claim.extraction_version,
        "captured_by": creator.name if creator else "",
        "documents": [document_view(d, names) for d in documents],
        "summary_source": claim.summary_source,
        "purged_at": iso(claim.purged_at),
        "fields": fields,
        "assessment": None if assessment is None else {
            "results": assessment.results, "breakdown": assessment.breakdown,
            "assessed_amount": assessment.assessed_amount, "rule_version": assessment.rule_version,
            "recommendation": assessment.recommendation,
        },
        "can_decide": required_role == user.role,
    }
