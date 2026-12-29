"""Policy register, password reset and removing a wrong upload."""
import pytest
from fastapi.testclient import TestClient

from app import sample_docs
from app.main import app
from app.seed import DEMO_PASSWORD

API = "/api/v1"
POLICY = {
    "number": "pol-777001", "holder": "Asha Test", "vehicle_registration": "kl02 as 77",
    "start_date": "2026-01-01", "end_date": "2027-01-01", "covered_causes": ["Collision", "theft"],
    "deductible": "500", "depreciation_percent": "10", "limit": "50000", "clause": "4.2 Own damage",
}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


def login(client, role):
    token = client.post(f"{API}/auth/demo", json={"role": role}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_administrator_adds_a_policy_to_the_register(client):
    admin = login(client, "admin")

    created = client.post(f"{API}/admin/policies", headers=admin, json=POLICY)

    assert created.status_code == 201, created.text
    stored = next(p for p in client.get(f"{API}/admin/policies", headers=admin).json()
                  if p["number"] == "POL-777001")
    assert stored["vehicle_registration"] == "KL02 AS 77"
    assert stored["covered_causes"] == ["collision", "theft"]
    assert stored["deductible"] == "500.00"
    assert stored["depreciation_percent"] == "10"
    assert stored["limit"] == "50000.00"


@pytest.mark.parametrize("change, status", [
    ({}, 409),
    ({"number": "POL-777002", "end_date": "2025-01-01"}, 422),
    ({"number": "POL-777003", "deductible": "-1"}, 422),
    ({"number": "POL-777004", "covered_causes": []}, 422),
    ({"number": "POL-777005", "start_date": "2026-02-30"}, 422),
])
def test_bad_or_repeated_policies_are_refused(client, change, status):
    admin = login(client, "admin")
    client.post(f"{API}/admin/policies", headers=admin, json=POLICY)

    response = client.post(f"{API}/admin/policies", headers=admin, json={**POLICY, **change})

    assert response.status_code == status, response.text


def test_only_an_administrator_sees_the_register(client):
    assert client.get(f"{API}/admin/policies", headers=login(client, "field")).status_code == 403


def test_password_reset_signs_the_person_out_and_sets_the_new_password(client):
    admin = login(client, "admin")
    person = {"name": "Reset Me", "email": "reset.me@example.com", "role": "verifier",
              "password": DEMO_PASSWORD}
    user_id = client.post(f"{API}/admin/users", headers=admin, json=person).json()["id"]
    signed_in = client.post(f"{API}/auth/login",
                            json={"email": person["email"], "password": DEMO_PASSWORD}).json()
    old_session = {"Authorization": f"Bearer {signed_in['token']}"}
    new_password = DEMO_PASSWORD + "-changed"

    done = client.post(f"{API}/admin/users/{user_id}/password", headers=admin,
                       json={"password": new_password})

    assert done.status_code == 200, done.text
    assert client.get(f"{API}/auth/me", headers=old_session).status_code == 401
    again = client.post(f"{API}/auth/login", json={"email": person["email"], "password": new_password})
    fresh = {"Authorization": f"Bearer {again.json()['token']}"}
    assert client.get(f"{API}/auth/me", headers=fresh).status_code == 200


def test_administrator_cannot_reset_their_own_password_here(client):
    admin = login(client, "admin")
    own_id = client.get(f"{API}/auth/me", headers=admin).json()["id"]

    response = client.post(f"{API}/admin/users/{own_id}/password", headers=admin,
                           json={"password": DEMO_PASSWORD + "-changed"})

    assert response.status_code == 422


def draft_with_file(client):
    field = login(client, "field")
    body = {"claimant_name": "Wrong Upload", "policy_number": "POL-777001",
            "incident_date": "2026-12-20", "location": "Test Road", "vehicle_registration": "KL02 AS 77"}
    claim_id = client.post(f"{API}/claims", headers=field, json=body).json()["id"]
    name, data = next(iter(sample_docs.claim_bundle({
        "name": "Wrong Upload", "policy": "POL-777001", "id": "1111 2222 3333", "date": "20 Dec 2026",
        "location": "Test Road", "cause": "Collision", "police": "PR-9", "reg": "KL02 AS 77",
        "vehicle": "Sedan", "workshop": "Test Garage", "labour": "1.00", "parts": "2.00",
        "tax": "0.30", "total": "3.30"}).items()))
    files = [("files", (name, data))]
    stored = client.post(f"{API}/claims/{claim_id}/files", headers=field, files=files).json()
    return field, f"{API}/claims/{claim_id}", stored[0]["id"], files


def test_field_employee_removes_a_wrong_file_and_can_add_it_again(client):
    field, base, file_id, files = draft_with_file(client)

    removed = client.delete(f"{base}/files/{file_id}", headers=field)

    assert removed.status_code == 200, removed.text
    claim = client.get(base, headers=field).json()
    assert claim["documents"] == []
    assert claim["status"] == "DRAFT"
    assert client.get(f"{API}/documents/{file_id}/pages/1", headers=field).status_code == 404
    assert client.post(f"{base}/ingestion", headers=field).status_code == 422
    again = client.post(f"{base}/files", headers=field, files=files).json()
    assert again[0]["status"] == "stored"
    assert again[0]["id"] != file_id


def test_a_file_cannot_be_removed_once_the_claim_is_submitted(client):
    field, base, file_id, _ = draft_with_file(client)
    assert client.post(f"{base}/ingestion", headers=field).status_code == 202

    response = client.delete(f"{base}/files/{file_id}", headers=field)

    assert response.status_code == 409


def test_a_file_cannot_be_removed_through_another_claim(client):
    field, base, _, _ = draft_with_file(client)
    _, _, other_file, _ = draft_with_file(client)

    assert client.delete(f"{base}/files/{other_file}", headers=field).status_code == 404
