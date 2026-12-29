"""Merge candidates from all documents into one draft. Missing values are flagged, never invented."""
from .fields import FIELDS, FieldSpec

# Fields where documents that disagree must be settled by a person.
_CONFLICT_FIELDS = {"claimant_name", "vehicle_registration", "claimed_amount", "policy_number", "vin"}


def _rank(spec: FieldSpec, category: str) -> int:
    return spec.sources.index(category) if category in spec.sources else len(spec.sources)


def assemble(candidates: list[dict], confidence_threshold: float) -> list[dict]:
    """`candidates` carry: name, value, confidence, page, method, bbox, file_id, category."""
    rows = []
    for spec in FIELDS:
        matches = sorted((c for c in candidates if c["name"] == spec.name),
                         key=lambda c: (_rank(spec, c["category"]), -c["confidence"]))
        if not matches and spec.optional:
            continue
        if not matches:
            rows.append({"name": spec.name, "value": "", "confidence": 0.0, "file_id": "", "page": 1,
                         "bbox": None, "method": "", "flag": "missing", "candidates": [],
                         "note": "Not found in any document. Enter it from the evidence or mark not applicable."})
            continue
        best = matches[0]
        distinct = {m["value"].casefold() for m in matches}
        flag, note, value = "", "", best["value"]
        if spec.name in _CONFLICT_FIELDS and len(distinct) > 1:
            flag, value = "conflict", ""
            note = "Documents disagree. Choose the correct value."
        elif best["confidence"] < confidence_threshold:
            flag = "low"
            note = ("Part of this value is unclear. Check the source and correct it."
                    if "?" in value else "Low confidence. Check it against the source.")
        rows.append({"name": spec.name, "value": value, "confidence": best["confidence"],
                     "file_id": best["file_id"], "page": best["page"], "bbox": best["bbox"],
                     "method": best["method"], "flag": flag, "note": note, "candidates": matches})
    return rows
