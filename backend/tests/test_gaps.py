"""Requirements-document gaps: tools, new fields, rules, jobs, sign-in, retention and reports."""
import time
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text

from app import sample_docs
from app.agents import tools
from app.db import Base, add_missing_columns, session_scope
from app.main import app
from app.models import Job, User
from app.services import docintel, mfa, sso, summary

AUTH = "/api/v1/auth"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


def login(client, role):
    token = client.post(f"{AUTH}/demo", json={"role": role}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def bundle(name, policy, reg, **extra):
    return sample_docs.claim_bundle({
        "name": name, "policy": policy, "id": "2222 3333 4444", "date": "20 Dec 2026",
        "location": "Test Road", "cause": "Collision", "police": "PR-1234", "reg": reg,
        "vehicle": "Sedan, 2022", "workshop": "Test Garage", "labour": "100.00", "parts": "200.00",
        "tax": "30.00", "total": "330.00", **extra})


def submit(client, files, name, policy, reg, **intake):
    field = login(client, "field")
    body = {"claimant_name": name, "policy_number": policy, "incident_date": "2026-12-20",
            "location": "Test Road", "vehicle_registration": reg, **intake}
    claim_id = client.post("/api/v1/claims", headers=field, json=body).json()["id"]
    base = f"/api/v1/claims/{claim_id}"
    client.post(f"{base}/files", headers=field, files=[("files", item) for item in files.items()])
    assert client.post(f"{base}/ingestion", headers=field).status_code == 202
    return claim_id


def detail(client, role, claim_id):
    return client.get(f"/api/v1/claims/{claim_id}", headers=login(client, role)).json()


def settle_and_submit(client, claim_id):
    verifier = login(client, "verifier")
    claim = detail(client, "verifier", claim_id)
    updates = [{"name": f["name"], "action": "confirm"} for f in claim["fields"] if not f["flag"]]
    updates += [{"name": f["name"], "action": "na"} for f in claim["fields"] if f["flag"]]
    done = client.post(f"/api/v1/claims/{claim_id}/verification", headers=verifier,
                       json={"action": "submit", "version": claim["version"], "updates": updates})
    assert done.status_code == 200, done.text
    return done.json()


def active_config(client, admin):
    rules = client.get("/api/v1/admin/rules", headers=admin).json()
    return next(v for v in rules["versions"] if v["active"])["config"]


def test_every_tool_is_used_by_the_application(client):
    claim_id = submit(client, bundle("Tool Person", "POL-101010", "KL04 TL 04"), "Tool Person",
                      "POL-101010", "KL04 TL 04")
    body = settle_and_submit(client, claim_id)
    assert body["status"] == "SPECIALIST_REVIEW"
    verifier, assessor = login(client, "verifier"), login(client, "assessor")
    assert client.get(f"/api/v1/claims/{claim_id}/fields/claimant_name/sources", headers=verifier).json()
    client.post(f"/api/v1/claims/{claim_id}/decision", headers=assessor,
                json={"decision": "return", "reason": "Check again", "version": body["version"]})
    client.get(f"/api/v1/claims/{claim_id}/history", headers=verifier)

    unused = {t.name for t in tools.ALL_TOOLS} - tools.used_names()

    assert unused == set()


def test_older_databases_gain_the_new_columns(tmp_path):
    old = create_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    with old.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(200))"))
        conn.execute(text("INSERT INTO users (email) VALUES ('a@example.com')"))
    Base.metadata.create_all(old)

    add_missing_columns(old)

    assert "totp_enabled" in {c["name"] for c in inspect(old).get_columns("users")}
    with old.connect() as conn:
        assert conn.execute(text("SELECT email, totp_enabled FROM users")).one() == ("a@example.com", 0)


def test_new_fields_are_captured_only_when_present(client):
    files = bundle("Field Person", "POL-202020", "KL06 FP 06", make="Toyota", model="Camry",
                   year="2022", vin="JT2BF22K1W0000001", id_expiry="01 Jan 2020")
    claim_id = submit(client, files, "Field Person", "POL-202020", "KL06 FP 06", branch="North")
    claim = detail(client, "verifier", claim_id)
    fields = {f["name"]: f["value"] for f in claim["fields"]}

    assert fields["vehicle_make"] == "Toyota" and fields["vehicle_model"] == "Camry"
    assert fields["vehicle_year"] == "2022" and fields["vin"] == "JT2BF22K1W0000001"
    assert fields["id_expiry"] == "2020-01-01"
    assert claim["reported_date"] and claim["branch"] == "North"

    checked = settle_and_submit(client, claim_id)
    identity = next(r for r in checked["assessment"]["results"] if r["id"] == "R-ID")
    assert identity["outcome"] == "review" and checked["status"] == "SPECIALIST_REVIEW"


def test_administrator_adds_document_types_and_chooses_specialist_routing(client):
    admin = login(client, "admin")
    active = active_config(client, admin)
    change = {**active, "custom_documents": [
        {"key": "police_report", "label": "Police report", "keywords": ["station diary"]}],
        "required_documents": [*active["required_documents"], "police_report"],
        "specialist_checks": []}
    assert client.post("/api/v1/admin/rules", headers=admin, json=change).status_code == 201
    try:
        files = bundle("Route Person", "POL-303030", "KL07 RP 07")
        files["report.pdf"] = sample_docs.pdf("Station diary extract", ["Entry: 14"])
        claim_id = submit(client, files, "Route Person", "POL-303030", "KL07 RP 07")
        claim = detail(client, "verifier", claim_id)
        assert "Police report" in {d["label"] for d in claim["documents"]}
        assert settle_and_submit(client, claim_id)["status"] != "SPECIALIST_REVIEW"
    finally:
        client.post("/api/v1/admin/rules", headers=admin, json=active)


def test_summary_is_written_by_ai_when_enabled_and_falls_back(monkeypatch):
    facts = {"cause": "Collision", "checks": []}
    monkeypatch.setattr(summary, "LLM_ENABLED", True)
    monkeypatch.setattr(summary, "_ask_model", lambda _: ("A short summary.", 100, 20))
    assert summary.write(facts, "Rule text.") == ("A short summary.", "ai")

    monkeypatch.setattr(summary, "_ask_model", lambda _: None)
    assert summary.write(facts, "Rule text.") == ("Rule text.", "rules")


def test_unreadable_evidence_goes_back_to_the_field_employee(client, monkeypatch):
    def broken(*_):
        raise ValueError("unreadable")

    monkeypatch.setattr(docintel, "read_document", broken)
    claim_id = submit(client, {"damage.png": sample_docs.photo("broken")}, "Blur Person",
                      "POL-404040", "KL08 BP 08")

    claim = detail(client, "field", claim_id)

    assert claim["status"] == "NEEDS_FIELD_ACTION" and claim["return_reason"]


def test_decided_claims_can_be_closed_and_purged_after_retention(client):
    manager, admin = login(client, "manager"), login(client, "admin")
    assert client.post("/api/v1/claims/CLM-000312/close", headers=manager).status_code == 409
    closed = client.post("/api/v1/claims/CLM-000301/close", headers=manager)
    assert closed.json()["status"] == "CLOSED" and closed.json()["outcome"] == "APPROVED"

    assert client.get("/api/v1/admin/retention", headers=admin).json()["claims"] == []
    with session_scope() as s:
        s.execute(text("UPDATE claims SET closed_at = '2000-01-01 00:00:00' WHERE id = 'CLM-000301'"))
    active = active_config(client, admin)
    client.post("/api/v1/admin/rules", headers=admin, json={**active, "retention_days": 30})
    due = client.get("/api/v1/admin/retention", headers=admin).json()["claims"]
    assert [c["id"] for c in due] == ["CLM-000301"]

    purged = client.post("/api/v1/admin/retention/purge", headers=admin,
                         json={"claim_ids": ["CLM-000301", "CLM-000312"]})

    assert purged.json() == {"purged": ["CLM-000301"]}
    after = detail(client, "manager", "CLM-000301")
    assert {d["status"] for d in after["documents"]} == {"deleted"}
    assert not any(f["value"] for f in after["fields"])
    page = client.get(f"/api/v1/documents/{after['documents'][0]['id']}/pages/1", headers=manager)
    assert page.status_code == 404
    client.post("/api/v1/admin/rules", headers=admin, json=active)


def test_processing_runs_as_a_queued_job(client):
    claim_id = submit(client, bundle("Job Person", "POL-505050", "KL09 JP 09"), "Job Person",
                      "POL-505050", "KL09 JP 09")
    with session_scope() as s:
        job = s.scalars(select(Job).where(Job.claim_id == claim_id)).one()
    assert (job.status, job.attempts) == ("done", 1)


def test_authenticator_codes_match_the_published_test_vector():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    assert mfa.code_at(secret, 59 // 30) == "287082"


def test_two_step_sign_in(client):
    admin = login(client, "admin")
    email = "mfa.user@example.com"
    client.post("/api/v1/admin/users", headers=admin, json={
        "email": email, "name": "Mfa User", "role": "verifier", "password": "a-long-test-password"})
    credentials = {"email": email, "password": "a-long-test-password"}
    token = client.post(f"{AUTH}/login", json=credentials).json()["token"]
    mine = {"Authorization": f"Bearer {token}"}
    secret = client.post(f"{AUTH}/mfa/setup", headers=mine).json()["secret"]
    step = int(time.time() // 30)
    enabled = client.post(f"{AUTH}/mfa/enable", headers=mine, json={"code": mfa.code_at(secret, step - 1)})
    assert enabled.status_code == 200, enabled.text

    without = client.post(f"{AUTH}/login", json=credentials)
    with_code = client.post(f"{AUTH}/login", json={**credentials, "code": mfa.code_at(secret, step)})
    replayed = client.post(f"{AUTH}/login", json={**credentials, "code": mfa.code_at(secret, step)})

    assert without.status_code == 401 and without.json()["mfa_required"] is True
    assert with_code.status_code == 200
    assert replayed.status_code == 401


def test_company_single_sign_on_only_admits_known_accounts(client, monkeypatch):
    monkeypatch.setattr(sso, "SETTINGS", sso.Settings(
        issuer="https://id.example.com", client_id="claims", client_secret="test-only",
        redirect_uri="http://testserver/api/v1/auth/sso/callback"))
    monkeypatch.setattr(sso, "discover", lambda: {
        "authorization_endpoint": "https://id.example.com/authorize",
        "token_endpoint": "https://id.example.com/token"})
    returned = {}
    monkeypatch.setattr(sso, "exchange", lambda code, verifier: returned[code])

    def attempt(email, verified=True, nonce=None):
        started = client.get(f"{AUTH}/sso/start", follow_redirects=False)
        query = parse_qs(urlparse(started.headers["location"]).query)
        returned["c1"] = {"iss": "https://id.example.com", "aud": "claims", "email": email,
                          "email_verified": verified, "exp": time.time() + 60,
                          "nonce": nonce or query["nonce"][0]}
        back = client.get(f"{AUTH}/sso/callback?code=c1&state={query['state'][0]}", follow_redirects=False)
        return back.headers["location"]

    with session_scope() as s:
        known = s.scalars(select(User).where(User.role == "manager")).first().email

    assert "#sso=" in attempt(known)
    assert "#sso_error=" in attempt("stranger@example.com")
    assert "#sso_error=" in attempt(known, verified=False)
    assert "#sso_error=" in attempt(known, nonce="wrong")
    forged = client.get(f"{AUTH}/sso/callback?code=c1&state=forged", follow_redirects=False)
    assert "#sso_error=" in forged.headers["location"]


def test_reports_break_down_by_date_branch_people_and_time(client):
    head = login(client, "head")
    report = client.get("/api/v1/dashboard", headers=head).json()

    assert report["by_branch"]["North"] >= 1
    assert any(row["name"] == "Nisha Menon" and row["claims"] > 0 for row in report["by_verifier"])
    assert report["by_field_employee"]
    assert any(row["stage"] == "Pending verification" for row in report["stage_hours"])
    assert {"breaches", "hours"} <= set(report["sla"])
    assert {"calls", "input_tokens", "output_tokens", "estimated_cost_usd"} <= set(report["ai"])
    assert client.get("/api/v1/dashboard?date_from=2099-01-01", headers=head).json()["total"] == 0
    assert client.get("/api/v1/dashboard?branch=North", headers=head).json()["total"] >= 1


def test_added_document_type_wins_a_tie_with_a_built_in_one():
    custom = (("doc_driving_licence", ("Driving licence",)),)

    category, _ = docintel.classify("Driving licence\nName: A Person", "licence.pdf", "application/pdf", custom)

    assert category == "doc_driving_licence"
