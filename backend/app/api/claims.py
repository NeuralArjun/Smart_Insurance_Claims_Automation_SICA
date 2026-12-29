"""Claim endpoints. Routes check identity and hand off to services and the workflow."""
import base64
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Header, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import jobs, storage
from ..agents import graph, tools
from ..config import INLINE_JOBS
from ..db import session_scope
from ..models import Claim, Document, User
from ..services import DomainError, checks, claims, docintel, rules, search, verification
from .deps import current_user, get_session, require
from .views import claim_detail, claim_row, document_view

router = APIRouter(prefix="/api/v1")

QUEUES = {
    "verification": {"PENDING_VERIFICATION", "RETURNED_BY_MANAGER"},
    "approvals": {"PENDING_MANAGER"},
    "specialist": {"SPECIALIST_REVIEW"},
    "delegated": {"PENDING_DELEGATED"},
}


class Intake(BaseModel):
    claimant_name: str = Field(min_length=2, max_length=160)
    contact: str = Field(default="", max_length=160)
    policy_number: str = Field(min_length=3, max_length=40)
    incident_date: str = Field(min_length=8, max_length=20)
    location: str = Field(min_length=2, max_length=240)
    description: str = Field(default="", max_length=4000)
    vehicle_registration: str = Field(min_length=2, max_length=30)
    workshop_name: str = Field(default="", max_length=160)
    workshop_address: str = Field(default="", max_length=240)
    reported_date: str = Field(default="", max_length=20)
    branch: str = Field(default="", max_length=60)


class FieldUpdate(BaseModel):
    name: str
    action: str = Field(pattern="^(confirm|edit|na)$")
    value: str | None = Field(default=None, max_length=500)
    reason: str | None = Field(default=None, max_length=500)


class Verification(BaseModel):
    action: str = Field(pattern="^(save|submit|return|reprocess)$")
    version: int
    updates: list[FieldUpdate] = []
    reason: str = Field(default="", max_length=300)


class Decision(BaseModel):
    decision: str = Field(pattern="^(approve|reject|return|proceed)$")
    reason: str = Field(default="", max_length=1000)
    version: int


def _view(claim_id: str, user_id: int) -> dict:
    with session_scope() as s:
        return claim_detail(s, claims.get_claim(s, claim_id), s.get(User, user_id))


def _visible(session: Session, claim_id: str, user: User) -> Claim:
    claim = claims.get_claim(session, claim_id)
    claims.ensure_can_view(user, claim)
    return claim


@router.get("/claims")
def list_claims(queue: str = "", q: str = "", status: str = "", date_from: date | None = None,
                date_to: date | None = None, assignee: int | None = None,
                amount_min: Decimal | None = None, amount_max: Decimal | None = None,
                exceptions: bool = False, user: User = Depends(current_user),
                session: Session = Depends(get_session, scope="function")):
    if queue and queue not in QUEUES:
        raise DomainError("Unknown queue", 422)
    statuses = QUEUES[queue] if queue else {status} if status else set()
    found = search.find_claims(session, user, search.Filters(
        text=q, statuses=tuple(statuses), date_from=date_from, date_to=date_to, assignee=assignee,
        amount_min=amount_min, amount_max=amount_max, exceptions=exceptions))
    hidden = {"check_label": "", "needs_look": False} if user.role == "field" else {}
    names = {u.id: u.name for u in search.assignees(session)}
    return [{**claim_row(c), **hidden, "assignee": names.get(c.assigned_verifier, "")} for c in found]


@router.get("/assignees")
def list_assignees(user: User = Depends(require("verifier", "assessor", "manager", "head", "auditor")),
                   session: Session = Depends(get_session, scope="function")):
    return [{"id": u.id, "name": u.name} for u in search.assignees(session)]


@router.post("/claims", status_code=201)
def create_claim(body: Intake, user: User = Depends(require("field")),
                 idempotency_key: str | None = Header(default=None)):
    with tools.acting_as(user.id):
        made = tools.run(tools.create_claim_draft, **body.model_dump(), idempotency_key=idempotency_key or "")
    with session_scope() as s:
        return claim_row(claims.get_claim(s, made["claim_id"]))


@router.get("/claims/{claim_id}")
def get_claim(claim_id: str, user: User = Depends(current_user), session: Session = Depends(get_session, scope="function")):
    return claim_detail(session, _visible(session, claim_id, user), user)


@router.post("/claims/{claim_id}/files")
def upload_files(claim_id: str, files: list[UploadFile] = File(...),
                       user: User = Depends(require("field"))):
    if len(files) > 20:
        raise DomainError("Upload at most 20 files at a time", 422)
    results = []
    for upload in files:
        data = upload.file.read(50 * 1024 * 1024 + 1)
        with session_scope() as s:
            _visible(s, claim_id, user)
        name = upload.filename or "upload"
        content = base64.b64encode(data).decode()
        with tools.acting_as(user.id):
            tools.call(tools.validate_upload, claim_id, filename=name, content_base64=content)
            stored = tools.call(tools.store_file, claim_id, claim_id=claim_id, filename=name,
                                content_base64=content)
        with session_scope() as s:
            claim = claims.get_claim(s, claim_id)
            if claim.status == "DRAFT" and stored["status"] == "stored":
                claims.set_status(claim, "UPLOADED")
            names = rules.labels(claims.active_rules(s).config)
            results.append(document_view(s.get(Document, stored["file_id"]), names))
    return results


@router.delete("/claims/{claim_id}/files/{file_id}")
def remove_file(claim_id: str, file_id: str, user: User = Depends(require("field"))):
    with session_scope() as s:
        key = claims.remove_file(s, _visible(s, claim_id, user), user, file_id)
    if key:  # only once the removal is committed
        storage.delete(key)
    return {"removed": file_id}


@router.post("/claims/{claim_id}/ingestion", status_code=202)
def start_ingestion(claim_id: str, background: BackgroundTasks, user: User = Depends(require("field"))):
    with session_scope() as s:
        claim = _visible(s, claim_id, user)
        if claim.status not in claims.FIELD_EDITABLE:
            raise DomainError("This claim has already been submitted", 409)
        if not claims.stored_documents(s, claim_id):
            raise DomainError("Upload at least one valid document before submitting", 422)
        claims.set_status(claim, "PROCESSING")
        jobs.enqueue(s, claim_id)
    if INLINE_JOBS:
        background.add_task(jobs.run_pending)
    else:
        jobs.wake()
    return {"status": "PROCESSING"}


def _run_workflow(claim_id: str, action) -> None:
    try:
        action()
    except checks.PolicyServiceUnavailable as error:
        raise DomainError("The policy service is unavailable. The claim is saved; run the checks again "
                          "when it returns", 503) from error


@router.post("/claims/{claim_id}/verification")
def verify(claim_id: str, body: Verification, user: User = Depends(require("verifier"))):
    with session_scope() as s:
        claim = claims.get_claim(s, claim_id)
        verification.ensure_open(claim, user, body.version)
    if body.updates:
        with tools.acting_as(user.id):
            tools.call(tools.update_claim_fields, claim_id, claim_id=claim_id,
                       updates=[u.model_dump() for u in body.updates], version=body.version)
    if body.action != "save":
        if body.action == "return" and not body.reason.strip():
            raise DomainError("Say what evidence is needed", 422)
        if body.action == "submit":
            with session_scope() as s:
                verification.ensure_ready_to_submit(s, claims.get_claim(s, claim_id))
        payload = {"action": body.action, "actor_id": user.id, "reason": body.reason.strip()}
        _run_workflow(claim_id, lambda: graph.resume(claim_id, "human_verification", payload))
    return _view(claim_id, user.id)


@router.post("/claims/{claim_id}/checks")
def run_checks(claim_id: str, user: User = Depends(require("assessor", "verifier"))):
    """Retry checks that were interrupted, or re-run them during specialist review."""
    with session_scope() as s:
        status = claims.get_claim(s, claim_id).status
    if status in ("VERIFIED", "CHECK_IN_PROGRESS"):
        _run_workflow(claim_id, lambda: graph.start(claim_id))
    elif status == "SPECIALIST_REVIEW" and user.role == "assessor":
        with session_scope() as s:
            values = verification.verified_values(s, claims.get_claim(s, claim_id))
        with session_scope() as s:
            policy = checks.policy_details(s, values.get("policy_number", ""))
            duplicates = checks.find_duplicates(s, claim_id, values)
            outcome = checks.run_rules(s, claim_id, values, policy, duplicates)
            checks.create_assessment(s, claim_id, values, outcome)
    else:
        raise DomainError("Checks cannot be run at this stage", 409)
    return _view(claim_id, user.id)


@router.post("/claims/{claim_id}/manager-decision")
@router.post("/claims/{claim_id}/decision")
def decide(claim_id: str, body: Decision, user: User = Depends(require("manager", "assessor"))):
    with session_scope() as s:
        claim = claims.get_claim(s, claim_id)
        checks.ensure_can_decide(claim, user, body.decision, body.reason)
        if claim.version != body.version:
            raise DomainError("This claim changed since you opened it. Reload and check it again", 409)
        node = {"PENDING_MANAGER": "manager_approval", "PENDING_DELEGATED": "delegated_authority",
                "SPECIALIST_REVIEW": "specialist_review"}[claim.status]
    payload = {"action": body.decision, "actor_id": user.id, "reason": body.reason.strip()}
    graph.resume(claim_id, node, payload)
    return _view(claim_id, user.id)


@router.get("/claims/{claim_id}/history")
def history(claim_id: str, user: User = Depends(current_user)):
    with session_scope() as s:
        _visible(s, claim_id, user)
    with tools.acting_as(user.id):
        events = tools.run(tools.get_claim_history, claim_id=claim_id)
    return events[::-1]


@router.get("/claims/{claim_id}/fields/{name}/sources")
def field_sources(claim_id: str, name: str,
                  user: User = Depends(require("verifier", "assessor", "manager", "head", "auditor"))):
    with session_scope() as s:
        _visible(s, claim_id, user)
        names = rules.labels(claims.active_rules(s).config)
    sources = tools.run(tools.compare_field_sources, claim_id=claim_id, field_name=name)
    return [{**c, "label": names.get(c["category"], "Document")} for c in sources]


@router.post("/claims/{claim_id}/close")
def close_claim(claim_id: str, user: User = Depends(require("manager", "head"))):
    with session_scope() as s:
        checks.close(s, claim_id, user)
    return _view(claim_id, user.id)


@router.get("/documents/{file_id}/pages/{page}")
def document_page(file_id: str, page: int, user: User = Depends(current_user),
                  session: Session = Depends(get_session, scope="function")):
    document = session.get(Document, file_id)
    if document is None or not document.object_key:
        raise DomainError("File not found", 404)
    _visible(session, document.claim_id, user)
    try:
        png = docintel.render_page(storage.get(document.object_key), document.mime, page)
    except ValueError as error:
        raise DomainError("Page not found", 404) from error
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, no-store"})
