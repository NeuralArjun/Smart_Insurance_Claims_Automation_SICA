"""Operational figures for the dashboard."""
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import LLM_INPUT_PRICE, LLM_OUTPUT_PRICE
from ..db import now
from ..models import AiUsage, Assessment, AuditEvent, Claim, ClaimField, User
from .claims import active_rules
from .fields import BY_NAME

_DONE = ("APPROVED", "REJECTED", "CLOSED")
_STAGES = ("DRAFT", "PROCESSING", "PENDING_VERIFICATION", "RETURNED_BY_VERIFIER", "NEEDS_FIELD_ACTION",
           "VERIFIED", "SPECIALIST_REVIEW", "PENDING_MANAGER", "PENDING_DELEGATED", "RETURNED_BY_MANAGER",
           *_DONE)


def _claims(session: Session, date_from: date | None, date_to: date | None, branch: str) -> list[Claim]:
    query = select(Claim)
    if date_from:
        query = query.where(Claim.created_at >= date_from)
    if date_to:
        query = query.where(Claim.created_at < date_to + timedelta(days=1))
    if branch:
        query = query.where(Claim.branch == branch)
    return list(session.scalars(query))


def _share(count: int, total: int) -> float:
    return round(100 * count / total, 1) if total else 0.0


def _hours(seconds: float) -> float:
    return round(seconds / 3600, 1)


def _outcome(claim: Claim) -> str:
    return claim.outcome or (claim.status if claim.status in ("APPROVED", "REJECTED") else "")


def _amount_band(amount: Decimal) -> str:
    if amount <= 5000:
        return "Up to 5,000"
    if amount <= 10000:
        return "5,001 to 10,000"
    return "10,001 to 25,000" if amount <= 25000 else "Above 25,000"


def _workload(claims: list[Claim]) -> dict:
    open_claims = [c for c in claims if c.status not in _DONE]
    decided = [(c.decided_at - c.created_at).total_seconds() for c in claims if c.decided_at]
    return {
        "total": len(claims), "open": len(open_claims),
        "approved": sum(_outcome(c) == "APPROVED" for c in claims),
        "rejected": sum(_outcome(c) == "REJECTED" for c in claims),
        "escalated": sum(c.status == "PENDING_MANAGER" for c in claims),
        "average_hours_to_decision": _hours(sum(decided) / len(decided)) if decided else 0,
        "oldest_open_hours": _hours(max(((now() - c.queued_at).total_seconds() for c in open_claims), default=0)),
        "by_status": Counter(c.status for c in claims),
        "by_amount_band": Counter(_amount_band(Decimal(c.assessed_amount)) for c in claims if c.assessed_amount),
        "by_branch": Counter(c.branch or "Not recorded" for c in claims),
    }


def _people(session: Session, claims: list[Claim]) -> dict:
    names = {u.id: u.name for u in session.scalars(select(User))}
    verifiers: dict[int, list[Claim]] = defaultdict(list)
    for claim in claims:
        if claim.assigned_verifier:
            verifiers[claim.assigned_verifier].append(claim)
    captured = Counter(claim.created_by for claim in claims)
    return {
        "by_verifier": [{"name": names.get(i, "Unknown"), "claims": len(rows),
                         "decided": sum(bool(_outcome(c)) for c in rows)} for i, rows in verifiers.items()],
        "by_field_employee": [{"name": names.get(i, "Unknown"), "claims": n} for i, n in captured.items()],
    }


def _stage_hours(session: Session, ids: set[str]) -> list[dict]:
    """Average time between one status change and the next, read from the activity log."""
    changes: dict[str, list] = defaultdict(list)
    for event in session.scalars(select(AuditEvent).where(AuditEvent.after != "").order_by(AuditEvent.id)):
        stage = event.after.upper().replace(" ", "_")
        if event.claim_id in ids and stage in _STAGES:
            changes[event.claim_id].append((stage, event.at))
    spent: dict[str, list[float]] = defaultdict(list)
    for steps in changes.values():
        for (stage, start), (_, end) in zip(steps, steps[1:]):
            spent[stage].append((end - start).total_seconds())
    return [{"stage": s.capitalize().replace("_", " "), "hours": _hours(sum(spent[s]) / len(spent[s])),
             "samples": len(spent[s])} for s in _STAGES if spent[s]]


def _sla(claims: list[Claim], limit: int) -> dict:
    late = [c for c in claims if c.status not in _DONE and now() - c.queued_at > timedelta(hours=limit)]
    return {"hours": limit, "breaches": len(late), "by_status": Counter(c.status for c in late)}


def _quality(session: Session, ids: set[str]) -> dict:
    fields = [f for f in session.scalars(select(ClaimField)) if f.claim_id in ids]
    reviewed = [f for f in fields if f.review_status != "pending"]
    corrected = Counter(BY_NAME[f.name].label for f in reviewed if f.review_status == "corrected")
    latest = {a.claim_id: a for a in session.scalars(select(Assessment).order_by(Assessment.id))
              if a.claim_id in ids}
    checks: dict[str, Counter] = defaultdict(Counter)
    for assessment in latest.values():
        for result in assessment.results:
            if result["id"] != "R-LIM":
                checks[result["name"]][result["outcome"]] += 1
    return {
        "low_confidence_rate": _share(sum(f.flag == "low" for f in fields), len(fields)),
        "missing_rate": _share(sum(f.flag == "missing" for f in fields), len(fields)),
        "conflict_rate": _share(sum(f.flag == "conflict" for f in fields), len(fields)),
        "correction_rate": _share(sum(corrected.values()), len(reviewed)),
        "corrections_by_field": dict(corrected.most_common(8)),
        "rule_outcomes": checks,
    }


def _ai(session: Session, claim_count: int) -> dict:
    rows = list(session.scalars(select(AiUsage)))
    spent_in = sum(r.input_tokens for r in rows)
    spent_out = sum(r.output_tokens for r in rows)
    cost = (spent_in * LLM_INPUT_PRICE + spent_out * LLM_OUTPUT_PRICE) / 1_000_000
    return {"calls": len(rows), "input_tokens": spent_in, "output_tokens": spent_out,
            "estimated_cost_usd": round(cost, 4),
            "cost_per_claim_usd": round(cost / claim_count, 4) if claim_count else 0}


def dashboard(session: Session, date_from: date | None, date_to: date | None, branch: str) -> dict:
    claims = _claims(session, date_from, date_to, branch)
    ids = {c.id for c in claims}
    limit = active_rules(session).config.get("sla_hours", 48)
    total_claims = len(session.scalars(select(Claim.id)).all())
    return {
        **_workload(claims), **_people(session, claims), **_quality(session, ids),
        "stage_hours": _stage_hours(session, ids), "sla": _sla(claims, limit),
        "ai": _ai(session, total_claims),
        "branches": sorted(b for b in session.scalars(select(Claim.branch).distinct()) if b),
    }
