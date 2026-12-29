"""Rules, upload safety and the end-to-end workflow."""
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import sample_docs
from app.db import engine
from app.main import app
from app.services import amounts, uploads
from app.services.fields import mask_id, normalise


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


def login(client, role):
    token = client.post("/api/v1/auth/demo", json={"role": role}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def get(client, role, claim_id):
    return client.get(f"/api/v1/claims/{claim_id}", headers=login(client, role)).json()


def test_amount_breakdown_matches_the_wireframe():
    result = amounts.calculate(
        labour=Decimal("4200"), parts=Decimal("11350"), tax=Decimal("1555"), claimed=Decimal("17105"),
        depreciation_rate=Decimal("0.20"), deductible=Decimal("1000"), limit=Decimal("100000"),
        tax_rate=Decimal("0.10"))
    assert result["assessed"] == Decimal("13835.00")
    assert result["problems"] == []


@pytest.mark.parametrize("amount,operator,expected", [
    ("9999.99", ">", False), ("10000.00", ">", False), ("10000.01", ">", True),
    ("10000.00", ">=", True)])
def test_threshold_boundaries(amount, operator, expected):
    assert amounts.needs_manager(Decimal(amount), Decimal("10000"), operator) is expected


def test_identity_numbers_are_masked_and_unclear_values_kept():
    assert mask_id("7710 2295 4471") == "XXXX XXXX 4471"
    assert normalise("text", "PR-20?7") == "PR-20?7"
    assert normalise("date", "18 Dec 2026") == "2026-12-18"


@pytest.mark.parametrize("name,data,reason", [
    ("a.exe", b"MZ", "Unsupported"),
    ("a.pdf", b"MZ not a pdf", "do not match"),
    ("a.pdf", b"%PDF-1.7 /JavaScript", "scripts"),
    ("a.png", b"\x89PNG\r\n\x1a\ngarbage", "corrupt"),
    ("a.pdf", b"", "empty"),
])
def test_unsafe_uploads_are_rejected(name, data, reason):
    verdict = uploads.validate_upload(name, data)
    assert not verdict.ok and reason in verdict.reason


def test_seeded_queues(client):
    manager = client.get("/api/v1/claims?queue=approvals", headers=login(client, "manager")).json()
    rows = {c["id"]: c for c in manager}
    assert rows["CLM-000309"]["check_label"] == "Possible duplicate"
    assert rows["CLM-000313"]["check_label"] == "Vehicle number differs"
    assert rows["CLM-000312"]["assessed_amount"] == "12300.00"
    assert "CLM-000316" not in rows


def test_draft_flags_low_missing_and_conflicting_fields(client):
    claim = get(client, "verifier", "CLM-000318")
    fields = {f["name"]: f for f in claim["fields"]}
    assert len(fields) == 15
    assert {n: f["flag"] for n, f in fields.items() if f["flag"]} == {
        "police_reference": "low", "odometer": "missing", "claimed_amount": "conflict"}
    assert fields["id_number"]["value"] == "XXXX XXXX 4471"
    assert fields["odometer"]["value"] == ""
    assert fields["police_reference"]["bbox"]


def test_verify_check_and_manager_approval(client):
    verifier = login(client, "verifier")
    claim = get(client, "verifier", "CLM-000318")
    url = "/api/v1/claims/CLM-000318/verification"

    early = client.post(url, headers=verifier, json={"action": "submit", "version": claim["version"]})
    assert early.status_code == 422

    flagged_confirm = client.post(url, headers=verifier, json={
        "action": "save", "version": claim["version"],
        "updates": [{"name": "police_reference", "action": "confirm"}]})
    assert flagged_confirm.status_code == 422

    updates = [{"name": f["name"], "action": "confirm"} for f in claim["fields"] if not f["flag"]]
    updates += [
        {"name": "police_reference", "action": "edit", "value": "PR-2097", "reason": "Checked on form"},
        {"name": "odometer", "action": "edit", "value": "41,280", "reason": "Read from photos"},
        {"name": "claimed_amount", "action": "edit", "value": "17,105.00", "reason": "Matches estimate"}]
    done = client.post(url, headers=verifier, json={
        "action": "submit", "version": claim["version"], "updates": updates})
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["status"] == "PENDING_MANAGER"
    assert body["assessed_amount"] == "13835.00"
    assert [r["outcome"] for r in body["assessment"]["results"]] == [
        "pass", "pass", "pass", "review", "pass", "pass", "manager"]

    decide = "/api/v1/claims/CLM-000318/manager-decision"
    assert client.post(decide, headers=verifier, json={"decision": "approve", "version": 0}).status_code == 403
    manager = login(client, "manager")
    assert client.post(decide, headers=manager, json={"decision": "reject", "version": body["version"]}).status_code == 422
    stale = {"decision": "approve", "version": body["version"] - 1}
    assert client.post(decide, headers=manager, json=stale).status_code == 409
    approved = client.post(decide, headers=manager, json={
        "decision": "approve", "reason": "Accepted", "version": body["version"]})
    assert approved.json()["status"] == "APPROVED"
    assert client.post(decide, headers=manager, json={"decision": "approve", "version": body["version"]}).status_code == 409


def test_field_employee_intake_to_verification(client):
    field = login(client, "field")
    intake = {"claimant_name": "Test Person", "policy_number": "POL-999999", "incident_date": "2026-12-20",
              "location": "Test Road", "vehicle_registration": "kl01 tt 01"}
    headers = {**field, "Idempotency-Key": "abc-123"}
    first = client.post("/api/v1/claims", headers=headers, json=intake).json()
    again = client.post("/api/v1/claims", headers=headers, json=intake).json()
    assert first["id"] == again["id"]

    base = f"/api/v1/claims/{first['id']}"
    assert client.post(f"{base}/ingestion", headers=field).status_code == 422
    bundle = sample_docs.claim_bundle({
        "name": "Test Person", "policy": "POL-999999", "id": "1111 2222 3333", "date": "20 Dec 2026",
        "location": "Test Road", "cause": "Collision", "police": "PR-9999", "reg": "KL01 TT 01",
        "vehicle": "Van, 2020", "workshop": "Test Garage", "labour": "100.00", "parts": "200.00",
        "tax": "30.00", "total": "330.00"})
    files = [("files", (name, data)) for name, data in bundle.items()]
    files.append(("files", ("bad.pdf", b"not a pdf")))
    uploaded = client.post(f"{base}/files", headers=field, files=files).json()
    assert [d["status"] for d in uploaded].count("quarantined") == 1

    assert client.post(f"{base}/ingestion", headers=field).status_code == 202
    detail = client.get(base, headers=field).json()
    assert detail["status"] == "PENDING_VERIFICATION", detail
    categories = sorted(d["category"] for d in detail["documents"] if d["status"] == "processed")
    assert categories == ["claim_form", "damage_photo", "id_proof", "repair_estimate", "vehicle_document"]

    verifier = login(client, "verifier")
    returned = client.post(f"{base}/verification", headers=verifier, json={
        "action": "return", "version": detail["version"], "reason": "Clearer photo please"})
    assert returned.json()["status"] == "RETURNED_BY_VERIFIER"
    client.post(f"{base}/files", headers=field,
                files=[("files", ("second.png", sample_docs.photo("second")))])
    assert client.post(f"{base}/ingestion", headers=field).status_code == 202
    resubmitted = client.get(base, headers=field).json()
    assert resubmitted["status"] == "PENDING_VERIFICATION"
    assert resubmitted["extraction_version"] == 2


def test_access_is_restricted(client):
    admin, field = login(client, "admin"), login(client, "field")
    assert client.get("/api/v1/claims", headers=admin).status_code == 403
    assert client.get("/api/v1/activity", headers=field).status_code == 403
    assert client.get("/api/v1/claims").status_code == 401
    assert client.get("/api/v1/claims", headers={"Authorization": "Bearer a.b"}).status_code == 401


def test_activity_log_is_intact_and_append_only(client):
    head = login(client, "head")
    log = client.get("/api/v1/activity", headers=head).json()
    assert log["intact"] is True and log["shown"] > 20
    with pytest.raises(Exception, match="append-only"):
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM audit_events"))
    export = client.get("/api/v1/activity/export", headers=head)
    assert export.status_code == 200 and "what_happened" in export.text


def test_demo_mode_refuses_remote_clients(client):
    remote = TestClient(app, client=("203.0.113.9", 5000))
    assert remote.post("/api/v1/auth/demo", json={"role": "admin"}).status_code == 403


def test_uploads_need_a_sign_in_and_field_users_see_no_checks(client):
    assert client.post("/api/v1/claims/CLM-000318/files", files=[("files", ("a.pdf", b"x"))]).status_code == 401
    mine = get(client, "field", "CLM-000309")
    assert mine["assessment"] is None and mine["check_label"] == "" and mine["summary"] == ""


def test_repeated_bad_passwords_are_throttled(client):
    body = {"email": "nobody@example.com", "password": "wrong-password"}
    codes = [client.post("/api/v1/auth/login", json=body).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]


def test_huge_pages_render_within_the_pixel_limit():
    import pymupdf

    from app.services import docintel

    with pymupdf.open() as doc:
        doc.new_page(width=14400, height=14400)
        data = doc.tobytes()
    image = pymupdf.Pixmap(docintel.render_page(data, "application/pdf", 1))
    assert image.width * image.height <= 12_100_000


def test_duplicate_message_names_each_reused_file_once():
    from types import SimpleNamespace

    from app.services import rules

    data = SimpleNamespace(duplicates=[], reused_files=["a.pdf", "b.png", "a.pdf", "b.png"])
    assert rules._duplicate(data)["reason"] == (
        "Files already used on another claim: a.pdf, b.png. Not a fraud finding")


def search(client, role, query):
    response = client.get(f"/api/v1/claims?{query}", headers=login(client, role))
    assert response.status_code == 200, response.text
    return response.json()


def test_claim_search_filters_by_amount_date_assignee_and_exceptions(client):
    by_amount = search(client, "manager", "amount_min=12000&amount_max=13000")
    assert "CLM-000312" in {c["id"] for c in by_amount}
    assert all(12000 <= float(c["assessed_amount"]) <= 13000 for c in by_amount)

    flagged = search(client, "head", "exceptions=true")
    assert flagged and all(c["needs_look"] for c in flagged)

    day = by_amount[0]["incident_date"]
    on_day = search(client, "manager", f"date_from={day}&date_to={day}")
    assert on_day and all(c["incident_date"] == day for c in on_day)
    assert search(client, "manager", "date_from=2099-01-01") == []

    people = client.get("/api/v1/assignees", headers=login(client, "manager")).json()
    mine = search(client, "manager", f"assignee={people[0]['id']}")
    assert mine and all(c["assignee"] == people[0]["name"] for c in mine)
    assert search(client, "manager", "assignee=999999") == []

    bad = client.get("/api/v1/claims?date_from=soon", headers=login(client, "manager"))
    assert bad.status_code == 422


def test_field_users_cannot_probe_check_results_through_search(client):
    field = login(client, "field")
    assert client.get("/api/v1/claims?exceptions=true", headers=field).status_code == 403
    assert client.get("/api/v1/assignees", headers=field).status_code == 403


def test_verifier_reprocesses_documents_and_keeps_the_earlier_version(client):
    field, verifier = login(client, "field"), login(client, "verifier")
    intake = {"claimant_name": "Reread Person", "policy_number": "POL-888888", "incident_date": "2026-12-11",
              "location": "Test Road", "vehicle_registration": "KL02 RR 02"}
    claim_id = client.post("/api/v1/claims", headers=field, json=intake).json()["id"]
    base = f"/api/v1/claims/{claim_id}"
    client.post(f"{base}/files", headers=field, files=[("files", ("damage_photo.png", sample_docs.photo("reread")))])
    client.post(f"{base}/ingestion", headers=field)
    before = client.get(base, headers=verifier).json()

    after = client.post(f"{base}/verification", headers=verifier,
                        json={"action": "reprocess", "version": before["version"]})

    assert after.status_code == 200, after.text
    assert after.json()["status"] == "PENDING_VERIFICATION"
    assert after.json()["extraction_version"] == before["extraction_version"] + 1
    history = client.get(f"{base}/history", headers=verifier).json()
    assert any(e["summary"] == "Asked for the documents to be read again" and e["role"] == "verifier"
               for e in history)
    with engine.connect() as conn:
        versions = conn.execute(text("SELECT COUNT(DISTINCT extraction_version) FROM claim_fields "
                                     "WHERE claim_id = :id"), {"id": claim_id}).scalar()
    assert versions == 2
