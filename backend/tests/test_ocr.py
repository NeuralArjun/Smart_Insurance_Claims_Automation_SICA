"""Offline text recognition for photos and scanned pages."""
import io

import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import sample_docs
from app.main import app
from app.services import docintel
from app.services.fields import normalise

CASE = {
    "name": "Asha Menon", "policy": "POL-448201", "id": "5521 8804 0318", "date": "20 Dec 2026",
    "location": "Harbour Street", "cause": "Collision", "police": "PR-2318", "reg": "KL07 AB 1234",
    "vehicle": "Sedan, 2022", "workshop": "Northside Garage", "labour": "4,200.00",
    "parts": "11,350.00", "tax": "1,555.00", "total": "17,105.00",
}


def as_png(pdf: bytes) -> bytes:
    """A picture of the page, as a phone photo or scanner would give: no text layer."""
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        return doc[0].get_pixmap(dpi=150).tobytes("png")


def as_scanned_pdf(pdf: bytes) -> bytes:
    with pymupdf.open() as out:
        page = out.new_page()
        page.insert_image(page.rect, stream=as_png(pdf))
        return out.tobytes()


def values(reading) -> dict:
    return {c.name: c.value for c in reading.candidates}


def plain(value: str) -> str:
    """Recognition may lose a space inside a value; the letters and digits must be right."""
    return value.replace(" ", "").casefold()


@pytest.fixture(scope="module")
def bundle():
    return sample_docs.claim_bundle(CASE)


def test_a_photographed_claim_form_is_read(bundle):
    reading = docintel.read_document(as_png(bundle["claim_form.pdf"]), "image/png", "IMG_0001.png")

    found = values(reading)
    assert reading.category == "claim_form"
    assert reading.method == "ocr"
    assert plain(found["claimant_name"]) == "ashamenon"
    assert plain(found["policy_number"]) == "pol-448201"
    assert found["incident_date"] == normalise("date", CASE["date"])
    assert found["claimed_amount"] == normalise("money", CASE["total"])


def test_a_scanned_repair_estimate_is_read(bundle):
    reading = docintel.read_document(as_scanned_pdf(bundle["repair_estimate.pdf"]),
                                     "application/pdf", "scan.pdf")

    found = values(reading)
    assert reading.category == "repair_estimate"
    assert plain(found["vehicle_registration"]) == "kl07ab1234"
    assert {"labour", "parts", "tax"} <= set(found)


@pytest.mark.parametrize("angle", [90, 270])
def test_a_sideways_photo_is_turned_and_read(bundle, angle):
    """A photo taken with the phone on its side, with no orientation tag to say so."""
    with Image.open(io.BytesIO(as_png(bundle["claim_form.pdf"]))) as upright:
        turned = io.BytesIO()
        upright.rotate(angle, expand=True).save(turned, "PNG")

    found = values(docintel.read_document(turned.getvalue(), "image/png", "IMG_0003.png"))

    assert plain(found["policy_number"]) == "pol-448201"
    assert found["claimed_amount"] == normalise("money", CASE["total"])


def test_a_claim_made_only_of_photos_reaches_the_verifier_filled_in(bundle):
    photos = {name.replace(".pdf", ".png"): as_png(data) if name.endswith(".pdf") else data
              for name, data in bundle.items()}
    with TestClient(app) as client:
        def login(role):
            token = client.post("/api/v1/auth/demo", json={"role": role}).json()["token"]
            return {"Authorization": f"Bearer {token}"}

        field = login("field")
        intake = {"claimant_name": CASE["name"], "policy_number": CASE["policy"],
                  "incident_date": "2026-12-20", "location": CASE["location"],
                  "vehicle_registration": CASE["reg"]}
        base = "/api/v1/claims/" + client.post("/api/v1/claims", headers=field, json=intake).json()["id"]
        client.post(f"{base}/files", headers=field, files=[("files", item) for item in photos.items()])
        assert client.post(f"{base}/ingestion", headers=field).status_code == 202

        claim = client.get(base, headers=login("verifier")).json()

    assert claim["status"] == "PENDING_VERIFICATION"
    filled = {f["name"]: f["value"] for f in claim["fields"] if f["value"]}
    assert {"claimant_name", "policy_number", "id_number", "vehicle_registration",
            "labour", "parts", "tax", "claimed_amount"} <= set(filled)
    assert sorted(d["category"] for d in claim["documents"]) == [
        "claim_form", "damage_photo", "id_proof", "repair_estimate", "vehicle_document"]


def test_a_picture_with_no_labels_stays_a_damage_photo(bundle):
    reading = docintel.read_document(bundle["damage_photo.png"], "image/png", "IMG_0002.png")

    assert reading.category == "damage_photo"
    assert not reading.candidates
