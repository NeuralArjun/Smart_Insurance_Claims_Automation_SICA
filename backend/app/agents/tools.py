"""Typed LangChain tools (BRD section 9). Each one calls a domain service; no rules live here.

The acting user comes from a server-side context, never from a tool argument, so a model
cannot impersonate anyone. Services enforce permissions.
"""
import base64
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal

from langchain_core.tools import tool
from sqlalchemy import select

from .. import storage
from ..db import session_scope
from ..models import AuditEvent, Document, User
from ..services import DomainError, amounts, audit, checks, claims, docintel, notifications, uploads, verification
from ..services.fields import FIELDS

actor_id: ContextVar[int | None] = ContextVar("actor_id", default=None)
_used: set[str] = set()


@contextmanager
def acting_as(user_id: int):
    """Set who the tools act for, for the duration of one request or workflow step."""
    token = actor_id.set(user_id)
    try:
        yield
    finally:
        actor_id.reset(token)


def used_names() -> set[str]:
    return set(_used)


def _actor(session) -> User:
    user = session.get(User, actor_id.get() or 0)
    if user is None or not user.active:
        raise DomainError("No authenticated actor", 401)
    return user


def _document(session, file_id: str) -> Document:
    document = session.get(Document, file_id)
    if document is None or not document.object_key:
        raise DomainError("File not found", 404)
    return document


def _read(session, document: Document):
    return docintel.read_document(storage.get(document.object_key), document.mime, document.filename,
                                  claims.custom_types(session))


@tool
def validate_upload(filename: str, content_base64: str) -> dict:
    """Check filename, signature, size, page count and scan status of an upload."""
    with session_scope() as s:
        config = claims.active_rules(s).config
    verdict = uploads.validate_upload(filename, base64.b64decode(content_base64),
                                      config["max_file_mb"], config["max_pages"])
    return {"ok": verdict.ok, "mime": verdict.mime, "pages": verdict.pages, "reason": verdict.reason}


@tool
def store_file(claim_id: str, filename: str, content_base64: str) -> dict:
    """Validate and persist a file against a claim; returns its file ID."""
    with session_scope() as s:
        document = claims.add_file(s, claims.get_claim(s, claim_id), _actor(s), filename,
                                   base64.b64decode(content_base64))
        return {"file_id": document.id, "status": document.status, "reason": document.note}


@tool
def classify_document(file_id: str) -> dict:
    """Return the document type, confidence and method."""
    with session_scope() as s:
        reading = _read(s, _document(s, file_id))
        return {"category": reading.category, "confidence": reading.category_confidence,
                "method": reading.method, "note": reading.note}


@tool
def ocr_extract(file_id: str) -> dict:
    """Extract page text from a PDF, image or Word file."""
    with session_scope() as s:
        document = _document(s, file_id)
        pages, method, confidence = docintel.read_pages(storage.get(document.object_key), document.mime)
        return {"pages": pages, "method": method, "confidence": confidence}


@tool
def extract_document_fields(file_id: str) -> list[dict]:
    """Return typed candidate fields with confidence and source coordinates."""
    with session_scope() as s:
        return [dict(vars(c)) for c in _read(s, _document(s, file_id)).candidates]


@tool
def get_claim_schema() -> list[dict]:
    """Required and optional claim fields with their types."""
    with session_scope() as s:
        required = set(claims.active_rules(s).config["required_fields"])
    return [{"name": f.name, "label": f.label, "type": f.kind, "required": f.name in required} for f in FIELDS]


@tool
def create_claim_draft(claimant_name: str, policy_number: str, incident_date: str = "",
                       location: str = "", vehicle_registration: str = "", contact: str = "",
                       description: str = "", workshop_name: str = "", workshop_address: str = "",
                       reported_date: str = "", branch: str = "", idempotency_key: str = "") -> dict:
    """Create a claim draft from an intake payload."""
    with session_scope() as s:
        actor = _actor(s)
        if actor.role != "field":
            raise DomainError("Only a field employee can create a claim", 403)
        claim = claims.create_claim(s, actor, {
            "claimant_name": claimant_name, "policy_number": policy_number, "incident_date": incident_date,
            "location": location, "vehicle_registration": vehicle_registration, "contact": contact,
            "description": description, "workshop_name": workshop_name, "workshop_address": workshop_address,
            "reported_date": reported_date, "branch": branch}, idempotency_key or None)
        return {"claim_id": claim.id, "status": claim.status}


@tool
def update_claim_fields(claim_id: str, updates: list[dict], version: int) -> dict:
    """Apply authorised verifier updates with reason and version token."""
    with session_scope() as s:
        claim = claims.get_claim(s, claim_id)
        verification.apply_updates(s, claim, _actor(s), updates, version)
        return {"claim_id": claim_id, "version": claim.version}


@tool
def compare_field_sources(claim_id: str, field_name: str) -> list[dict]:
    """All candidate values for one field with their document provenance."""
    with session_scope() as s:
        rows = claims.current_fields(s, claims.get_claim(s, claim_id))
        return next((r.candidates for r in rows if r.name == field_name), [])


@tool
def get_policy_details(policy_number: str) -> dict | None:
    """Policy status, coverage, limits and excess from the policy service."""
    with session_scope() as s:
        return checks.policy_details(s, policy_number)


@tool
def check_duplicate_claim(claim_id: str, values: dict) -> dict:
    """Potential duplicates by policy, date, vehicle and repeated files."""
    with session_scope() as s:
        return checks.find_duplicates(s, claim_id, values)


@tool
def calculate_claim_amount(labour: str, parts: str, tax: str, claimed: str, depreciation_rate: str,
                           deductible: str, limit: str, tax_rate: str = "0.10") -> dict:
    """Deterministic decimal breakdown of the assessed amount."""
    result = amounts.calculate(
        labour=Decimal(labour), parts=Decimal(parts), tax=Decimal(tax), claimed=Decimal(claimed),
        depreciation_rate=Decimal(depreciation_rate), deductible=Decimal(deductible),
        limit=Decimal(limit), tax_rate=Decimal(tax_rate))
    return {**result, "assessed": str(result["assessed"])}


@tool
def run_claim_rules(claim_id: str, values: dict, policy: dict | None, duplicates: dict) -> dict:
    """Run the active versioned rule set; per-rule pass, fail or review."""
    with session_scope() as s:
        return checks.run_rules(s, claim_id, values, policy, duplicates)


@tool
def create_assessment(claim_id: str, values: dict, outcome: dict) -> str:
    """Persist rule results, amount breakdown and recommendation."""
    with session_scope() as s:
        return checks.create_assessment(s, claim_id, values, outcome)


@tool
def route_claim(claim_id: str, queue: str) -> str:
    """Move a checked claim to the specialist, manager or delegated queue."""
    with session_scope() as s:
        checks.route(s, claim_id, queue)
        return queue


@tool
def manager_decision(claim_id: str, decision: str, reason: str = "") -> str:
    """Record an authorised approve, reject or return with rationale."""
    with session_scope() as s:
        checks.record_decision(s, claim_id, _actor(s), decision, reason)
        return decision


@tool
def get_claim_history(claim_id: str) -> list[dict]:
    """Audit timeline for a claim, oldest first."""
    with session_scope() as s:
        claims.ensure_can_view(_actor(s), claims.get_claim(s, claim_id))
        events = s.scalars(select(AuditEvent).where(AuditEvent.claim_id == claim_id).order_by(AuditEvent.id))
        return [audit.view(e) for e in events]


@tool
def send_notification(claim_id: str, role: str, message: str) -> int:
    """Send an in-app (and email, if configured) notification to a role."""
    with session_scope() as s:
        return notifications.notify(s, message, claim_id, role=role)


ALL_TOOLS = [validate_upload, store_file, classify_document, ocr_extract, extract_document_fields,
             get_claim_schema, create_claim_draft, update_claim_fields, compare_field_sources,
             get_policy_details, check_duplicate_claim, calculate_claim_amount, run_claim_rules,
             create_assessment, route_claim, manager_decision, get_claim_history, send_notification]


def run(a_tool, /, **arguments):
    """Invoke a tool. Use directly for read-only lookups that need no log entry."""
    _used.add(a_tool.name)
    return a_tool.invoke(arguments)


def call(a_tool, audit_claim_id: str, /, **arguments):
    """Invoke a tool and record the call in the audit log."""
    result = run(a_tool, **arguments)
    with session_scope() as s:
        audit.record(s, category="tool", claim_id=audit_claim_id, summary=f"Called {a_tool.name}")
    return result
