"""The claim schema: fields, where they are read from, and how values are normalised."""
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class FieldSpec:
    name: str
    label: str
    group: str
    kind: str  # text | date | money | number | id | reg
    labels: tuple[str, ...]
    sources: tuple[str, ...]  # document categories, most authoritative first
    optional: bool = False  # listed only when a document actually states it


_FORM, _ID, _REG, _EST, _INV, _PHOTO = (
    "claim_form", "id_proof", "vehicle_document", "repair_estimate", "invoice", "damage_photo")

FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("claimant_name", "Claimant name", "Claimant and policy", "text",
              ("claimant name", "insured name", "name"), (_FORM, _ID)),
    FieldSpec("policy_number", "Policy number", "Claimant and policy", "text",
              ("policy number", "policy no"), (_FORM,)),
    FieldSpec("id_number", "ID number", "Claimant and policy", "id",
              ("id number", "identity number", "licence number"), (_ID,)),
    FieldSpec("id_expiry", "ID expiry date", "Claimant and policy", "date",
              ("expiry date", "id expiry", "valid until"), (_ID,), optional=True),
    FieldSpec("incident_date", "Incident date", "Incident", "date",
              ("incident date", "date of incident", "date of accident"), (_FORM,)),
    FieldSpec("location", "Location", "Incident", "text",
              ("location", "place of incident"), (_FORM,)),
    FieldSpec("cause", "Cause", "Incident", "text",
              ("cause", "cause of loss"), (_FORM,)),
    FieldSpec("police_reference", "Police reference", "Incident", "text",
              ("police reference", "police ref", "fir number"), (_FORM,)),
    FieldSpec("vehicle_registration", "Registration", "Vehicle", "reg",
              ("registration number", "registration", "vehicle number", "reg no"), (_REG, _FORM, _EST, _INV)),
    FieldSpec("type_and_year", "Type and year", "Vehicle", "text",
              ("type and year", "body type and year", "make model year"), (_REG,)),
    FieldSpec("vehicle_make", "Make", "Vehicle", "text",
              ("make", "vehicle make"), (_REG, _EST, _INV), optional=True),
    FieldSpec("vehicle_model", "Model", "Vehicle", "text",
              ("model", "vehicle model"), (_REG, _EST, _INV), optional=True),
    FieldSpec("vehicle_year", "Year", "Vehicle", "number",
              ("year of manufacture", "model year", "year"), (_REG,), optional=True),
    FieldSpec("vin", "VIN / chassis number", "Vehicle", "reg",
              ("vin", "chassis number", "chassis no"), (_REG, _EST, _INV), optional=True),
    FieldSpec("odometer", "Odometer", "Vehicle", "number",
              ("odometer", "odometer reading", "mileage"), (_PHOTO, _REG, _EST)),
    FieldSpec("workshop_name", "Workshop", "Workshop and repair", "text",
              ("workshop", "workshop name", "garage"), (_EST, _INV)),
    FieldSpec("labour", "Labour", "Workshop and repair", "money",
              ("labour", "labor", "labour charges"), (_EST, _INV)),
    FieldSpec("parts", "Parts", "Workshop and repair", "money",
              ("parts", "parts total"), (_EST, _INV)),
    FieldSpec("tax", "Tax", "Workshop and repair", "money",
              ("tax", "gst", "vat"), (_EST, _INV)),
    FieldSpec("claimed_amount", "Claimed amount", "Amount", "money",
              ("claimed amount", "amount claimed", "estimate total", "invoice total", "total"),
              (_EST, _FORM, _INV)),
)
BY_NAME = {f.name: f for f in FIELDS}
_DATE_FORMATS = ("%d %b %Y", "%d %B %Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y")


def to_money(value: str) -> Decimal:
    cleaned = re.sub(r"[^\d.\-]", "", value.replace(",", ""))
    try:
        return Decimal(cleaned).quantize(Decimal("0.01"))
    except InvalidOperation as error:
        raise ValueError(f"'{value}' is not an amount") from error


def mask_id(value: str) -> str:
    """Keep only the last four characters of an identity number."""
    compact = re.sub(r"[\s-]", "", value)
    if not compact or compact.upper().startswith("XXXX"):
        return value.strip()
    return f"XXXX XXXX {compact[-4:]}"


def normalise(kind: str, value: str) -> str:
    """Return the canonical form; unclear values are kept as read, never guessed."""
    value = " ".join(value.split())
    if kind == "id":
        return mask_id(value)
    if not value or "?" in value:
        return value
    if kind == "money":
        return str(to_money(value))
    if kind == "date":
        for fmt in _DATE_FORMATS:
            try:
                return datetime.strptime(value, fmt).date().isoformat()
            except ValueError:
                continue
        raise ValueError(f"'{value}' is not a date")
    if kind == "number":
        digits = re.sub(r"[^\d]", "", value)
        if not digits:
            raise ValueError(f"'{value}' is not a number")
        return digits
    if kind == "reg":
        return value.upper()
    return value
