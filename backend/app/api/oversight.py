"""Activity log, dashboard, notifications and administration."""
import csv
import io
from datetime import date, timedelta

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from ..agents import graph
from ..db import now, session_scope
from ..models import AuditEvent, Notification, RuleSet, User
from ..security import hash_password
from ..services import DomainError, audit, claims, reports, retention
from ..services import rules as rule_names
from ..services.fields import BY_NAME
from ..services.rules import DEFAULT_CONFIG, DOC_LABELS
from .deps import current_user, get_session, require
from .views import claim_row, event_view, iso, user_view

router = APIRouter(prefix="/api/v1")
SPECIALIST_OPTIONS = {"R-POL": "Policy validity", "R-COV": "Coverage", "R-EVD": "Evidence",
                      "R-CON": "Consistency", "R-AMT": "Amounts", "R-DUP": "Duplicate",
                      "R-ID": "Identity document"}
ROLES = ("field", "verifier", "assessor", "manager", "head", "admin", "auditor")
_HIDDEN = ("tool", "workflow", "signin")


def _events(session: Session, q: str, date: str, actor: str, category: str) -> list[AuditEvent]:
    query = select(AuditEvent)
    if category:
        query = query.where(AuditEvent.category == category)
    else:
        query = query.where(AuditEvent.category.not_in(_HIDDEN))
    if date in ("today", "week"):
        start = now().replace(hour=0, minute=0, second=0, microsecond=0)
        query = query.where(AuditEvent.at >= (start if date == "today" else start - timedelta(days=6)))
    if actor:
        query = query.where(AuditEvent.actor_name == actor)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(AuditEvent.claim_id.ilike(like), AuditEvent.actor_name.ilike(like),
                                AuditEvent.summary.ilike(like)))
    return list(session.scalars(query.order_by(AuditEvent.at.desc(), AuditEvent.id.desc())))


@router.get("/activity")
def activity(q: str = "", date: str = "", actor: str = "", category: str = "",
             user: User = Depends(require("head", "auditor")), session: Session = Depends(get_session, scope="function")):
    events = _events(session, q, date, actor, category)
    total = len(_events(session, "", "", "", category))
    return {
        "entries": [event_view(e) for e in events[:500]], "shown": len(events), "total": total,
        "actors": sorted(session.scalars(select(AuditEvent.actor_name).distinct())),
        "categories": sorted(session.scalars(select(AuditEvent.category).distinct())),
        "intact": audit.verify_chain(session),
    }


def _csv_safe(value: str) -> str:
    """Stop spreadsheet programs from running a cell as a formula."""
    return f"'{value}" if value[:1] in ("=", "+", "-", "@", "\t") else value


@router.get("/activity/export")
def export_activity(q: str = "", date: str = "", actor: str = "", category: str = "",
                    user: User = Depends(require("head", "auditor")), session: Session = Depends(get_session, scope="function")):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["time_utc", "claim", "done_by", "role", "activity", "what_happened",
                     "before", "after", "reason", "rule_version", "hash"])
    for e in _events(session, q, date, actor, category):
        writer.writerow([_csv_safe(str(v)) for v in (
            iso(e.at), e.claim_id, e.actor_name, e.actor_role, e.category, e.summary,
            e.before, e.after, e.reason, e.rule_version, e.hash)])
    audit.record(session, category="export", summary="Exported the activity log", actor=user)
    return Response(out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=activity-log.csv"})


@router.get("/dashboard")
def dashboard(date_from: date | None = None, date_to: date | None = None, branch: str = "",
              user: User = Depends(require("manager", "head", "auditor", "admin")),
              session: Session = Depends(get_session, scope="function")):
    return reports.dashboard(session, date_from, date_to, branch)


@router.get("/admin/retention")
def retention_due(user: User = Depends(require("admin")), session: Session = Depends(get_session, scope="function")):
    return {"claims": [claim_row(c) for c in retention.due(session)],
            "retention_days": claims.active_rules(session).config.get("retention_days", 0)}


class Purge(BaseModel):
    claim_ids: list[str] = Field(min_length=1, max_length=500)


@router.post("/admin/retention/purge")
def retention_purge(body: Purge, user: User = Depends(require("admin"))):
    with session_scope() as s:
        purged = retention.purge(s, user, body.claim_ids)
    for claim_id in purged:
        graph.forget(claim_id)
    return {"purged": purged}


@router.post("/admin/users/{user_id}/mfa-reset")
def reset_mfa(user_id: int, user: User = Depends(require("admin")), session: Session = Depends(get_session, scope="function")):
    """For someone who lost their authenticator."""
    target = session.get(User, user_id)
    if target is None or target.id == user.id:
        raise DomainError("You cannot change that account", 422)
    target.totp_enabled, target.totp_secret = False, ""
    audit.record(session, category="configuration", actor=user,
                 summary=f"Reset two-step sign-in for {target.name}")
    return user_view(target)


@router.get("/notifications")
def notifications(user: User = Depends(current_user), session: Session = Depends(get_session, scope="function")):
    rows = session.scalars(select(Notification).where(Notification.user_id == user.id)
                           .order_by(Notification.id.desc()).limit(30))
    return [{"id": n.id, "claim_id": n.claim_id, "message": n.message, "read": n.read,
             "at": iso(n.created_at)} for n in rows]


@router.post("/notifications/read", status_code=204)
def mark_read(user: User = Depends(current_user), session: Session = Depends(get_session, scope="function")):
    session.execute(update(Notification).where(Notification.user_id == user.id).values(read=True))


class CustomDocument(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{2,29}$")
    label: str = Field(min_length=2, max_length=60)
    keywords: list[str] = Field(min_length=1, max_length=20)


class RuleChange(BaseModel):
    threshold: str = Field(pattern=r"^\d{1,12}(\.\d{1,2})?$")
    threshold_operator: str = Field(pattern=r"^(>|>=)$")
    threshold_basis: str = Field(pattern=r"^(assessed|claimed)$")
    tax_rate: str = Field(pattern=r"^0(\.\d{1,4})?$")
    confidence_threshold: float = Field(ge=0, le=1)
    required_documents: list[str]
    required_fields: list[str]
    max_file_mb: int = Field(ge=1, le=50)
    max_pages: int = Field(ge=1, le=200)
    custom_documents: list[CustomDocument] = Field(default=[], max_length=20)
    specialist_checks: list[str] = DEFAULT_CONFIG["specialist_checks"]
    sla_hours: int = Field(default=48, ge=1, le=2000)
    retention_days: int = Field(default=0, ge=0, le=36500)


@router.get("/admin/rules")
def list_rules(user: User = Depends(require("admin", "auditor")), session: Session = Depends(get_session, scope="function")):
    rows = session.scalars(select(RuleSet).order_by(RuleSet.created_at.desc()))
    names = rule_names.labels(claims.active_rules(session).config)
    return {
        "versions": [{"version": r.version, "config": {**DEFAULT_CONFIG, **r.config}, "active": r.active,
                      "created_by": r.created_by, "created_at": iso(r.created_at)} for r in rows],
        "document_types": {k: v for k, v in names.items() if k != "unknown"},
        "specialist_options": SPECIALIST_OPTIONS,
        "fields": {name: spec.label for name, spec in BY_NAME.items()},
    }


@router.post("/admin/rules", status_code=201)
def publish_rules(body: RuleChange, user: User = Depends(require("admin")),
                  session: Session = Depends(get_session, scope="function")):
    custom = [d.key for d in body.custom_documents]
    if set(custom) & set(DOC_LABELS) or len(custom) != len(set(custom)):
        raise DomainError("Each new document type needs its own key", 422)
    if any(not word.strip() for d in body.custom_documents for word in d.keywords):
        raise DomainError("Document keywords cannot be blank", 422)
    if (set(body.required_documents) - set(DOC_LABELS) - set(custom)
            or set(body.required_fields) - set(BY_NAME)
            or set(body.specialist_checks) - set(SPECIALIST_OPTIONS)):
        raise DomainError("Unknown document type, field or check", 422)
    previous = claims.active_rules(session)
    count = len(list(session.scalars(select(RuleSet.version))))
    version = f"v1.{count + 2}"
    previous.active = False
    session.add(RuleSet(version=version, config=body.model_dump(), created_by=user.name, active=True))
    audit.record(session, category="configuration", actor=user, summary=f"Published rules {version}",
                 before=previous.version, after=version, rule_version=version)
    return {"version": version}


class NewUser(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)
    name: str = Field(min_length=2, max_length=120)
    role: str
    password: str = Field(min_length=10, max_length=200)
    region: str = Field(default="", max_length=60)


@router.get("/admin/users")
def list_users(user: User = Depends(require("admin")), session: Session = Depends(get_session, scope="function")):
    return [user_view(u) for u in session.scalars(select(User).order_by(User.id))]


@router.post("/admin/users", status_code=201)
def add_user(body: NewUser, user: User = Depends(require("admin")), session: Session = Depends(get_session, scope="function")):
    email = body.email.lower()
    if body.role not in ROLES:
        raise DomainError("Unknown role", 422)
    if session.scalars(select(User).where(User.email == email)).first():
        raise DomainError("That email already has an account", 409)
    created = User(email=email, name=body.name, role=body.role, region=body.region.strip(),
                   password_hash=hash_password(body.password))
    session.add(created)
    audit.record(session, category="configuration", actor=user, summary=f"Added user {body.name} ({body.role})")
    session.flush()
    return user_view(created)


@router.post("/admin/users/{user_id}/toggle")
def toggle_user(user_id: int, user: User = Depends(require("admin")), session: Session = Depends(get_session, scope="function")):
    target = session.get(User, user_id)
    if target is None or target.id == user.id:
        raise DomainError("You cannot change that account", 422)
    target.active = not target.active
    audit.record(session, category="configuration", actor=user,
                 summary=f"{'Enabled' if target.active else 'Disabled'} user {target.name}")
    return user_view(target)
