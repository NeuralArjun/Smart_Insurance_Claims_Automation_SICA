"""First-run data: rules, policies, one user per role and, in demo mode, sample claims.

Demo claims are pushed through the real pipeline and workflow, not inserted as results.
"""
import logging
import os
from datetime import timedelta

from sqlalchemy import select

from . import sample_docs
from .agents import graph
from .config import TENANT
from .db import now, session_scope
from .models import Claim, Policy, RuleSet, User
from .security import hash_password, verify_password
from .services import audit, claims, verification
from .services.rules import DEFAULT_CONFIG

log = logging.getLogger(__name__)

# Local demo credentials only. Override before sharing the demo; disable with CLAIMS_DEMO_MODE=0.
DEMO_PASSWORD = os.getenv("CLAIMS_DEMO_PASSWORD", "Claims@Demo1")
USERS = [
    ("kiran.das@example.com", "Kiran Das", "field"),
    ("nisha.menon@example.com", "Nisha Menon", "verifier"),
    ("ravi.iyer@example.com", "Ravi Iyer", "assessor"),
    ("sara.thomas@example.com", "Sara Thomas", "manager"),
    ("anand.varma@example.com", "Anand Varma", "head"),
    ("meera.pillai@example.com", "Meera Pillai", "admin"),
    ("joseph.mathew@example.com", "Joseph Mathew", "auditor"),
]


def _case(number, name, policy, date, location, cause, reg, labour, parts, tax, total,
          stage, hours=1, **extra) -> dict:
    return {"claim_id": f"CLM-{number:06d}", "name": name, "policy": policy, "date": date,
            "location": location, "cause": cause, "reg": reg, "labour": labour, "parts": parts,
            "tax": tax, "total": total, "stage": stage, "hours": hours,
            "police": extra.pop("police", f"PR-{2000 + number}"),
            "id": extra.pop("id", f"5521 8804 {number:04d}"),
            "vehicle": extra.pop("vehicle", "Sedan, 2022"),
            "workshop": extra.pop("workshop", "Northside Garage"), **extra}


# Order matters: duplicate detection compares a claim with lower-numbered ones.
CASES = [
    _case(318, "Leela Joseph", "POL-448201", "18 Dec 2026", "Market Road junction", "Rear-end collision",
          "AB12 CDE", "4,200.00", "11,350.00", "1,555.00", "17,105.00", "verify",
          form_total="17,500.00", police="PR-20?7", id="7710 2295 4471", vehicle="Hatchback, 2021"),
    _case(301, "Arjun Rao", "POL-447120", "02 Dec 2026", "Harbour Street", "Collision at signal",
          "KL07 AR 11", "2,000.00", "4,000.00", "600.00", "6,600.00", "approved"),
    _case(309, "Arjun Rao", "POL-447120", "02 Dec 2026", "Harbour Street", "Collision at signal",
          "KL07 AR 11", "9,613.64", "18,750.00", "2,836.36", "31,200.00", "manager", 27),
    _case(310, "Manoj Kumar", "POL-441100", "05 Dec 2026", "Ring Road", "Side collision",
          "KL08 MK 20", "5,000.00", "9,000.00", "1,400.00", "15,400.00", "rejected"),
    _case(311, "Manoj Kumar", "POL-441100", "05 Dec 2026", "Ring Road", "Side collision",
          "KL08 MK 20", "4,000.00", "8,000.00", "1,200.00", "13,200.00", "specialist", 30),
    _case(312, "Fatima Sheikh", "POL-446018", "14 Dec 2026", "Station Road", "Flood damage",
          "KL11 FS 08", "5,545.45", "8,000.00", "1,354.55", "14,900.00", "manager", 22),
    _case(313, "George Paul", "POL-448377", "15 Dec 2026", "Bypass flyover", "Collision with barrier",
          "KL05 GP 42", "9,104.55", "8,850.00", "1,795.45", "19,750.00", "manager", 20,
          estimate_reg="KL05 GP 24"),
    _case(314, "Sneha Pillai", "POL-443300", "16 Dec 2026", "Lake View Lane", "Vandalism",
          "KL01 SP 77", "1,500.00", "3,000.00", "450.00", "4,950.00", "returned", 19),
    _case(315, "Divya Nambiar", "POL-445902", "17 Dec 2026", "College Junction", "Hail damage",
          "KL09 DN 31", "4,704.55", "6,750.00", "1,145.45", "12,600.00", "manager", 5),
    _case(316, "Rahul Menon", "POL-442210", "17 Dec 2026", "Temple Road", "Parking collision",
          "KL10 RM 05", "3,000.00", "5,000.00", "800.00", "8,800.00", "delegated", 4),
    _case(317, "Imran Qureshi", "POL-447766", "19 Dec 2026", "Airport Road", "Collision with truck",
          "KL13 IQ 66", "7,536.36", "12,900.00", "2,043.64", "22,480.00", "manager", 3),
]


def _base(users: list) -> None:
    with session_scope() as s:
        s.add(RuleSet(version="v1.2", config=DEFAULT_CONFIG, active=True))
        for email, name, role in users:
            s.add(User(email=email, name=name, role=role, password_hash=hash_password(DEMO_PASSWORD)))
        for case in CASES:
            if s.get(Policy, case["policy"]) is None:
                s.add(Policy(
                    number=case["policy"], holder=case["name"], vehicle_registration=case["reg"],
                    start_date="2026-04-01", end_date="2027-03-31", status="active",
                    covered_causes=["collision", "theft", "fire", "flood", "vandalism", "hail"],
                    deductible="1000.00", depreciation_rate="0.20", limit="100000.00",
                    clause="4.2 Own damage"))
                s.flush()


def _user(session, role: str) -> User:
    return session.scalars(select(User).where(User.role == role)).first()


def _settle(claim_id: str) -> None:
    """Act as the verifier: confirm clear values, settle the flagged ones."""
    with session_scope() as s:
        claim = claims.get_claim(s, claim_id)
        updates = []
        for row in claims.current_fields(s, claim):
            if not row.flag:
                updates.append({"name": row.name, "action": "confirm"})
            elif row.candidates:
                updates.append({"name": row.name, "action": "edit", "value": row.candidates[0]["value"],
                                "reason": "Matches the itemised evidence"})
            else:
                updates.append({"name": row.name, "action": "na"})
        verification.apply_updates(s, claim, _user(s, "verifier"), updates, claim.version)


def _advance(case: dict) -> None:
    claim_id, stage = case["claim_id"], case["stage"]
    with session_scope() as s:
        verifier = _user(s, "verifier").id
        assessor = _user(s, "assessor").id
        manager = _user(s, "manager").id
    graph.start(claim_id)
    if stage == "verify":
        return
    if stage == "returned":
        graph.resume(claim_id, "human_verification",
                     {"action": "return", "actor_id": verifier, "reason": "Please send a clearer invoice"})
        return
    _settle(claim_id)
    graph.resume(claim_id, "human_verification", {"action": "submit", "actor_id": verifier, "reason": ""})
    if stage != "specialist" and "specialist_review" in graph.waiting_at(claim_id):
        graph.resume(claim_id, "specialist_review",
                     {"action": "proceed", "actor_id": assessor, "reason": "Reviewed; sent for a decision"})
    if stage == "approved":
        node = "manager_approval" if "manager_approval" in graph.waiting_at(claim_id) else "delegated_authority"
        actor = manager if node == "manager_approval" else assessor
        graph.resume(claim_id, node, {"action": "approve", "actor_id": actor, "reason": "Checks passed"})
    if stage == "rejected":
        graph.resume(claim_id, "manager_approval",
                     {"action": "reject", "actor_id": manager, "reason": "Damage predates the incident"})


def _demo_claims() -> None:
    for case in CASES:
        with session_scope() as s:
            field = _user(s, "field")
            claim = Claim(
                id=case["claim_id"], tenant=TENANT, created_by=field.id, claimant_name=case["name"],
                policy_number=case["policy"], vehicle_registration=case["reg"], location=case["location"],
                incident_date=claims.normalise("date", case["date"]), description=case["cause"],
                workshop_name=case["workshop"], status="DRAFT")
            s.add(claim)
            s.flush()
            audit.record(s, category="intake", summary="Created claim", claim_id=claim.id, actor=field)
            for filename, data in sample_docs.claim_bundle(case).items():
                claims.add_file(s, claim, field, filename, data)
            claims.set_status(claim, "UPLOADED")
        _advance(case)
        with session_scope() as s:
            claims.get_claim(s, case["claim_id"]).queued_at = now() - timedelta(hours=case["hours"])


def seed(with_demo_data: bool) -> None:
    with session_scope() as s:
        existing = list(s.scalars(select(User)))
        if existing:
            if not with_demo_data and any(u.active and verify_password(DEMO_PASSWORD, u.password_hash)
                                          for u in existing):
                raise RuntimeError("This database holds demo accounts. Use a new database for production")
            return
    admin_email = os.getenv("CLAIMS_ADMIN_EMAIL", "")
    if not with_demo_data:
        admin_password = os.getenv("CLAIMS_ADMIN_PASSWORD", "")
        if not admin_email or len(admin_password) < 10:
            raise RuntimeError("Set CLAIMS_ADMIN_EMAIL and CLAIMS_ADMIN_PASSWORD (10+ characters)")
        with session_scope() as s:
            s.add(RuleSet(version="v1.2", config=DEFAULT_CONFIG, active=True))
            s.add(User(email=admin_email.lower(), name="Administrator", role="admin",
                       password_hash=hash_password(admin_password)))
        return
    log.info("Creating demo data")
    _base(USERS)
    _demo_claims()
