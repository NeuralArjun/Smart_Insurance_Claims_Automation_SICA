"""Claim checks, assessment, routing and authorised decisions."""
import os
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import now
from ..models import Assessment, Claim, Document, Policy, User
from . import DomainError, audit, rules, summary as summaries
from .claims import active_rules, current_fields, get_claim, set_status, stored_documents
from .notifications import notify

QUEUE_ROLE = {"PENDING_MANAGER": "manager", "PENDING_DELEGATED": "assessor", "SPECIALIST_REVIEW": "assessor"}


class PolicyServiceUnavailable(RuntimeError):
    """Coverage must never be assumed when the policy system cannot be reached."""


def policy_details(session: Session, number: str) -> dict | None:
    if os.getenv("CLAIMS_POLICY_DOWN") == "1":
        raise PolicyServiceUnavailable("Policy service is unavailable")
    policy = session.get(Policy, number.strip().upper())
    if policy is None:
        return None
    return {c.name: getattr(policy, c.name) for c in Policy.__table__.columns}


def find_duplicates(session: Session, claim_id: str, values: dict) -> dict:
    """Signals only: a person decides what they mean."""
    claim = get_claim(session, claim_id)
    when = values.get("incident_date") or claim.incident_date
    registration = values.get("vehicle_registration") or claim.vehicle_registration
    policy = values.get("policy_number") or claim.policy_number
    matches = session.scalars(select(Claim.id).where(
        Claim.id < claim_id, Claim.tenant == claim.tenant, Claim.incident_date == when,
        Claim.status != "DRAFT",
        or_(Claim.vehicle_registration == registration, Claim.policy_number == policy))).all()
    hashes = [d.sha256 for d in stored_documents(session, claim_id)]
    reused = session.scalars(select(Document.filename).where(
        Document.claim_id < claim_id, Document.sha256.in_(hashes),
        Document.status != "removed")).all()
    return {"claims": list(matches), "files": list(reused)}


def run_rules(session: Session, claim_id: str, values: dict, policy: dict | None, duplicates: dict) -> dict:
    claim = get_claim(session, claim_id)
    active = active_rules(session)
    candidates = {row.name: row.candidates for row in current_fields(session, claim)}
    outcome = rules.evaluate(rules.CheckInput(
        values=values, candidates=candidates,
        categories=[d.category for d in stored_documents(session, claim_id)],
        policy=policy, duplicates=duplicates["claims"], reused_files=duplicates["files"],
        config=active.config))
    return {**outcome, "assessed": str(outcome["assessed"]), "rule_version": active.version}


def _summary(values: dict, outcome: dict) -> str:
    """Plain-language decision pack, built only from verified values and rule results."""
    parts = [f"{values.get('cause') or 'Incident'} at {values.get('location') or 'an unrecorded location'}."]
    policy_rule = outcome["results"][0]
    parts.append("The policy was active and the vehicle matches it." if policy_rule["outcome"] == "pass"
                 else f"{policy_rule['reason']}.")
    if values.get("claimed_amount"):
        parts.append(f"Repairs are estimated at {Decimal(values['claimed_amount']):,.2f}"
                     f" by {values.get('workshop_name') or 'an unnamed workshop'}.")
    consistency = next(r for r in outcome["results"] if r["id"] == "R-CON")
    if consistency["outcome"] == "review":
        parts.append(f"{consistency['reason']}.")
    return " ".join(parts)


def _summary_facts(values: dict, outcome: dict) -> dict:
    """What the summary model may see: the incident and the checks, no names or identity numbers."""
    return {
        "cause": values.get("cause", ""), "location": values.get("location", ""),
        "incident_date": values.get("incident_date", ""), "claimed": values.get("claimed_amount", ""),
        "assessed": outcome["assessed"], "workshop": values.get("workshop_name", ""),
        "checks": [{"check": r["name"], "outcome": r["outcome"]} for r in outcome["results"]],
    }


def create_assessment(session: Session, claim_id: str, values: dict, outcome: dict) -> str:
    claim = get_claim(session, claim_id)
    # Before any write: recording model usage needs SQLite's write lock.
    text, source = summaries.write(_summary_facts(values, outcome), _summary(values, outcome), claim_id)
    flagged = [r for r in outcome["results"] if r["outcome"] in ("fail", "review")]
    recommendation = ("Specialist review before any decision" if outcome["needs_specialist"]
                      else "Checks support approval at the assessed amount")
    session.add(Assessment(
        claim_id=claim_id, rule_version=outcome["rule_version"], results=outcome["results"],
        breakdown=outcome["breakdown"], assessed_amount=outcome["assessed"],
        recommendation=recommendation, risk_flags=flagged,
        evidence_snapshot=[{"file_id": d.id, "sha256": d.sha256, "category": d.category}
                           for d in stored_documents(session, claim_id)]))
    claim.claimed_amount = values.get("claimed_amount") or None
    claim.assessed_amount = outcome["assessed"]
    claim.check_label = outcome["label"]
    claim.needs_look = bool(flagged)
    claim.summary, claim.summary_source = text, source
    for name in ("claimant_name", "policy_number", "incident_date", "location",
                 "vehicle_registration", "workshop_name"):
        if values.get(name):
            setattr(claim, name, values[name])
    audit.record(session, category="checks", claim_id=claim_id, rule_version=outcome["rule_version"],
                 summary=f"Ran {len(outcome['results'])} claim checks, {len(flagged)} to review")
    return recommendation


def latest_assessment(session: Session, claim_id: str) -> Assessment | None:
    return session.scalars(select(Assessment).where(Assessment.claim_id == claim_id)
                           .order_by(Assessment.id.desc())).first()


def route(session: Session, claim_id: str, queue: str) -> None:
    claim = get_claim(session, claim_id)
    threshold = Decimal(active_rules(session).config["threshold"])
    before = claim.status
    status, summary = {
        "specialist": ("SPECIALIST_REVIEW", f"Sent to specialist, {claim.check_label.lower()}"),
        "manager": ("PENDING_MANAGER", f"Sent to manager, amount above {threshold:,.0f}"),
        "delegated": ("PENDING_DELEGATED", "Sent to delegated claims authority"),
    }[queue]
    set_status(claim, status)
    audit.record(session, category="routing", claim_id=claim_id, summary=summary,
                 before=before, after=status)


def close(session: Session, claim_id: str, actor: User) -> None:
    claim = get_claim(session, claim_id)
    if claim.status not in ("APPROVED", "REJECTED"):
        raise DomainError("Only an approved or rejected claim can be closed", 409)
    before = claim.status.capitalize()
    claim.outcome = claim.status
    set_status(claim, "CLOSED")
    claim.closed_at = now()
    audit.record(session, category="decision", claim_id=claim_id, actor=actor, summary="Closed claim",
                 before=before, after="Closed")


def ensure_can_decide(claim: Claim, actor: User, decision: str, reason: str) -> None:
    required = QUEUE_ROLE.get(claim.status)
    if required is None:
        raise DomainError("This claim is not waiting for a decision", 409)
    if actor.role != required:
        raise DomainError("You do not have authority to decide this claim", 403)
    allowed = {"proceed", "return"} if claim.status == "SPECIALIST_REVIEW" else {"approve", "reject", "return"}
    if decision not in allowed:
        raise DomainError("That decision is not available for this claim", 422)
    if decision != "approve" and not reason.strip():
        raise DomainError("A reason is required", 422)


def record_decision(session: Session, claim_id: str, actor: User, decision: str, reason: str) -> None:
    claim = get_claim(session, claim_id)
    ensure_can_decide(claim, actor, decision, reason)
    before = claim.status.replace("_", " ").capitalize()
    amount = Decimal(claim.assessed_amount or "0")
    status, summary = {
        "approve": ("APPROVED", f"Approved claim at {amount:,.2f}"),
        "reject": ("REJECTED", "Rejected claim"),
        "return": ("RETURNED_BY_MANAGER", "Returned claim for more information"),
        "proceed": (claim.status, "Completed specialist review"),
    }[decision]
    if decision != "proceed":
        set_status(claim, status)
    if status in ("APPROVED", "REJECTED"):
        claim.decided_at = now()
    if decision == "return":
        claim.return_reason = reason
    version = session.scalars(select(Assessment.rule_version).where(
        Assessment.claim_id == claim_id).order_by(Assessment.id.desc())).first() or ""
    audit.record(session, category="decision", claim_id=claim_id, actor=actor, summary=summary,
                 before=before, after=status.replace("_", " ").capitalize(), reason=reason,
                 rule_version=version, details={"assessed_amount": str(amount)})
    if decision == "return":
        notify(session, f"{claim_id} was returned: {reason}", claim_id, role="verifier")
    elif decision != "proceed":
        notify(session, f"{claim_id} was {status.lower()}", claim_id, user_id=claim.created_by)
