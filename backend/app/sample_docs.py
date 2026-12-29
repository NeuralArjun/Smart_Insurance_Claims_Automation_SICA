"""Synthetic evidence files for demos and tests. All people and numbers are invented."""
import io

import pymupdf
from PIL import Image, ImageDraw


def pdf(title: str, lines: list[str]) -> bytes:
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((60, 80), title, fontsize=16)
        for index, line in enumerate(lines):
            page.insert_text((60, 130 + index * 34), line, fontsize=12, fontname="cour")
        return doc.tobytes(no_new_id=True)


def photo(caption: str) -> bytes:
    image = Image.new("RGB", (900, 600), (214, 218, 224))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((120, 220, 780, 430), radius=60, fill=(90, 104, 128))
    draw.polygon([(260, 230), (340, 130), (580, 130), (680, 230)], fill=(110, 124, 148))
    for x in (260, 640):
        draw.ellipse((x - 70, 380, x + 70, 520), fill=(40, 44, 52))
    draw.line([(700, 250), (760, 300), (720, 330), (775, 390)], fill=(200, 80, 40), width=8)
    draw.text((30, 560), caption, fill=(30, 30, 30))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def claim_bundle(data: dict) -> dict[str, bytes]:
    """The five standard documents for one motor claim.

    Keys: name, policy, id, date, location, cause, police, reg, vehicle, workshop,
    labour, parts, tax, total; optional form_total, estimate_reg, make, model, year, vin, id_expiry.
    """
    identity = [f"Name: {data['name']}", f"ID number: {data['id']}"]
    identity += [f"Expiry date: {data['id_expiry']}"] if "id_expiry" in data else []
    registration = [f"Registration number: {data['reg']}", f"Type and year: {data['vehicle']}"]
    registration += [f"{label}: {data[key]}" for key, label in
                     (("make", "Make"), ("model", "Model"), ("year", "Model year"), ("vin", "VIN"))
                     if key in data]
    return {
        "claim_form.pdf": pdf("Motor claim form (handwritten)", [
            f"Claimant name: {data['name']}", f"Policy number: {data['policy']}",
            f"Incident date: {data['date']}", f"Location: {data['location']}", f"Cause: {data['cause']}",
            f"Police reference: {data['police']}", f"Claimed amount: {data.get('form_total', data['total'])}"]),
        "id_proof.pdf": pdf("Identity card", identity),
        "repair_estimate.pdf": pdf("Repair estimate", [
            f"Workshop: {data['workshop']}", f"Registration number: {data.get('estimate_reg', data['reg'])}",
            f"Labour: {data['labour']}", f"Parts: {data['parts']}", f"Tax: {data['tax']}",
            f"Estimate total: {data['total']}"]),
        "vehicle_registration.pdf": pdf("Certificate of registration", registration),
        "damage_photo.png": photo(f"Damage photo {data['reg']}"),
    }
