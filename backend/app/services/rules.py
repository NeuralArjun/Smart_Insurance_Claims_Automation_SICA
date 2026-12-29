"""Versioned claim-check rules. Each outcome is pass, fail, review, manager or delegated."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from . import amounts

DEFAULT_CONFIG = {
    "threshold": "10000.00",
    "threshold_operator": ">",
    "threshold_basis": "assessed",
    "tax_rate": "0.10",
    "confidence_threshold": 0.80,
    "required_documents": ["claim_form", "id_proof", "vehicle_document", "repair_estimate", "damage_photo"],
    "required_fields": ["claimant_name", "policy_number", "incident_date", "cause",
                        "vehicle_registration", "labour", "parts", "tax", "claimed_amount"],
    "max_file_mb": 15,
    "max_pages": 30,
    "custom_documents": [],   # [{key, label, keywords}] added by an administrator
    "specialist_checks": ["R-POL", "R-COV", "R-EVD", "R-AMT", "R-DUP", "R-ID"],
    "sla_hours": 48,
    "retention_days": 0,      # 0 keeps everything
}
DOC_LABELS = {"claim_form": "Claim form", "id_proof": "ID proof", "vehicle_document": "Registration",
              "repair_estimate": "Repair estimate", "invoice": "Invoice", "damage_photo": "Damage photos",
              "workshop_document": "Workshop document", "unknown": "Unclassified"}


def labels(config: dict) -> dict[str, str]:
    """Built-in document types plus the ones an administrator added."""
    return {**DOC_LABELS, **{d["key"]: d["label"] for d in config.get("custom_documents", [])}}


@dataclass(frozen=True)
class CheckInput:
    values: dict           # verified field values
    candidates: dict       # field name -> list of source candidates
    categories: list       # document categories present
    policy: dict | None
    duplicates: list       # claim ids that look like the same event
    reused_files: list     # filenames already uploaded on another claim
    config: dict


def _result(rule_id: str, name: str, outcome: str, reason: str, label: str = "") -> dict:
    return {"id": rule_id, "name": name, "outcome": outcome, "reason": reason, "label": label}


def _norm(value: str) -> str:
    return "".join(value.split()).casefold()


def _day(value: str) -> str:
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return value
    return f"{parsed.day} {parsed:%b %Y}"


def _shown(name: str, value: str) -> str:
    return f"{Decimal(value):,.2f}" if name == "claimed_amount" and value.replace(".", "", 1).isdigit() else value


def _policy_validity(data: CheckInput) -> dict:
    policy, values = data.policy, data.values
    if policy is None:
        return _result("R-POL", "Policy validity", "review", "Policy not found; coverage is not assumed")
    when = values.get("incident_date", "")
    if policy["status"] != "active" or not (policy["start_date"] <= when <= policy["end_date"]):
        return _result("R-POL", "Policy validity", "fail",
                       f"Policy was not active on the incident date {_day(when) or 'unknown'}")
    reg = values.get("vehicle_registration", "")
    if _norm(reg) != _norm(policy["vehicle_registration"]):
        return _result("R-POL", "Policy validity", "fail", f"Vehicle {reg or 'unknown'} is not on the policy")
    return _result("R-POL", "Policy validity", "pass",
                   f"Active {_day(policy['start_date'])} to {_day(policy['end_date'])}; vehicle {reg} is on the policy")


def _coverage(data: CheckInput) -> dict:
    if data.policy is None:
        return _result("R-COV", "Coverage", "review", "No policy data available")
    cause = data.values.get("cause", "").casefold()
    for covered in data.policy["covered_causes"]:
        if covered.casefold() in cause:
            return _result("R-COV", "Coverage", "pass",
                           f"{covered.capitalize()} damage is covered. Clause {data.policy['clause']}")
    return _result("R-COV", "Coverage", "review",
                   f"'{cause or 'no cause'}' does not match a covered event; check clause {data.policy['clause']}")


def _evidence(data: CheckInput) -> dict:
    required = data.config["required_documents"]
    names = labels(data.config)
    missing = [names.get(c, c) for c in required if c not in data.categories]
    if missing:
        return _result("R-EVD", "Evidence", "fail", "Missing: " + ", ".join(missing))
    return _result("R-EVD", "Evidence", "pass", f"All {len(required)} required documents are present")


def _consistency(data: CheckInput) -> dict:
    notes, registration_differs = [], False
    for name, label in (("claimant_name", "Name"), ("vehicle_registration", "Vehicle number"),
                        ("claimed_amount", "Amount")):
        sources = data.candidates.get(name, [])
        if len({_norm(c["value"]) for c in sources}) > 1:
            names = labels(data.config)
            listed = "; ".join(f"{names.get(c['category'], 'Document')} says {_shown(name, c['value'])}"
                               for c in sources)
            notes.append(f"{label}: {listed}. Settled by the verifier")
            registration_differs = registration_differs or name == "vehicle_registration"
    if notes:
        return _result("R-CON", "Consistency", "review", ". ".join(notes),
                       "Vehicle number differs" if registration_differs else "")
    return _result("R-CON", "Consistency", "pass", "Names, vehicle and amounts agree across documents")


def _duplicate(data: CheckInput) -> dict:
    notes = []
    if data.duplicates:
        notes.append("Same vehicle or policy and incident date as " + ", ".join(data.duplicates))
    if data.reused_files:
        notes.append("Files already used on another claim: " + ", ".join(dict.fromkeys(data.reused_files)))
    if notes:
        return _result("R-DUP", "Duplicate", "review", ". ".join(notes) + ". Not a fraud finding",
                       "Possible duplicate")
    return _result("R-DUP", "Duplicate", "pass", "No matching policy, date or vehicle")


def _identity(data: CheckInput) -> dict | None:
    """Only reported when the identity document states an expiry date."""
    expiry, when = data.values.get("id_expiry", ""), data.values.get("incident_date", "")
    if not expiry:
        return None
    if expiry < when:
        return _result("R-ID", "Identity document", "review",
                       f"ID expired on {_day(expiry)}, before the incident", "ID expired")
    return _result("R-ID", "Identity document", "pass", f"ID valid until {_day(expiry)}")


def amount_inputs(values: dict, policy: dict | None, config: dict) -> dict[str, str]:
    """Arguments for the amount calculation, as decimal strings."""
    def amount(name: str) -> str:
        return str(values.get(name) or "0")

    return {
        "labour": amount("labour"), "parts": amount("parts"), "tax": amount("tax"),
        "claimed": amount("claimed_amount"),
        "depreciation_rate": str(policy["depreciation_rate"]) if policy else "0",
        "deductible": str(policy["deductible"]) if policy else "0",
        "limit": str(policy["limit"]) if policy else amount("claimed_amount"),
        "tax_rate": str(config["tax_rate"]),
    }


def evaluate(data: CheckInput) -> dict:
    values, config, policy = data.values, data.config, data.policy

    def amount(name: str) -> Decimal:
        return Decimal(values[name]) if values.get(name) else Decimal("0")

    calc = amounts.calculate(**{k: Decimal(v) for k, v in amount_inputs(values, policy, config).items()})
    amount_rule = (_result("R-AMT", "Amounts", "review", ". ".join(calc["problems"])) if calc["problems"]
                   else _result("R-AMT", "Amounts", "pass", "Line totals, tax and deductions add up"))
    results = [_policy_validity(data), _coverage(data), _evidence(data), _consistency(data),
               amount_rule, _duplicate(data)]
    identity = _identity(data)
    results += [identity] if identity else []

    basis = amount("claimed_amount") if config["threshold_basis"] == "claimed" else calc["assessed"]
    threshold = Decimal(config["threshold"])
    manager = amounts.needs_manager(basis, threshold, config["threshold_operator"])
    relation = "above" if basis > threshold else "equal to" if basis == threshold else "below"
    results.append(_result("R-LIM", "Approval limit", "manager" if manager else "delegated",
                           f"{basis:,.2f} is {relation} {threshold:,.2f}"))

    # A settled consistency difference stays visible but does not by itself need a specialist.
    routed = config.get("specialist_checks", DEFAULT_CONFIG["specialist_checks"])
    specialist = any(r["outcome"] in ("fail", "review") and r["id"] in routed for r in results)
    flagged = [r for r in results if r["outcome"] in ("fail", "review")]
    label = next((r["label"] for r in flagged if r["label"]), "")
    if not label:
        label = f"{len(flagged)} item{'s' if len(flagged) > 1 else ''} to review" if flagged else "All passed"
    return {"results": results, "breakdown": calc["lines"], "assessed": calc["assessed"],
            "needs_manager": manager, "needs_specialist": specialist, "label": label}
