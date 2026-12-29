"""Document intelligence: read text, classify, extract candidate fields with provenance."""
import io
import re
from dataclasses import dataclass, field, replace
from functools import lru_cache

import pymupdf

from ..config import LLM_ENABLED
from . import llm, ocr, usage
from .fields import BY_NAME, FIELDS, normalise

_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

_KEYWORDS = {
    "claim_form": ("claim form", "claimant name", "police reference"),
    "id_proof": ("identity card", "identity proof", "id number", "driving licence", "passport"),
    "vehicle_document": ("certificate of registration", "vehicle registration", "chassis", "type and year"),
    "repair_estimate": ("repair estimate", "estimate total", "quotation"),
    "invoice": ("tax invoice", "invoice number", "invoice total"),
    "workshop_document": ("workshop certificate", "job card", "work order"),
    "damage_photo": ("damage photo",),
}


@dataclass(frozen=True)
class Candidate:
    name: str
    value: str
    confidence: float
    page: int
    method: str
    bbox: list | None = None


@dataclass(frozen=True)
class DocumentReading:
    category: str
    category_confidence: float
    method: str
    candidates: list = field(default_factory=list)
    note: str = ""


def _recognised(images: list[bytes]) -> tuple[list[str], str, float, dict[str, float]]:
    """Text per page image, with the score of every line so weak ones can be flagged."""
    pages = [ocr.read(image) for image in images]
    scores = {line: score for page in pages for line, score in page}
    base = sum(scores.values()) / len(scores) if scores else 0.0
    return ["\n".join(line for line, _ in page) for page in pages], "ocr", base, scores


_MAX_PIXELS = 12_000_000


def _bounded_png(page, zoom: float) -> bytes:
    """Render a page, shrinking the zoom so a huge page cannot exhaust memory."""
    area = max(page.rect.width * page.rect.height, 1)
    zoom = min(zoom, (_MAX_PIXELS / area) ** 0.5)
    return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png")


@lru_cache(maxsize=8)
def _read(data: bytes, mime: str) -> tuple[list[str], str, float, dict[str, float]]:
    """(text per page, method, base confidence, score per recognised line)."""
    if mime == "application/pdf":
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            pages = [p.get_text() for p in doc]
            if any(t.strip() for t in pages):
                return pages, "pdf_text", 0.96, {}
            return _recognised([_bounded_png(p, 200 / 72) for p in doc])
    if mime == _DOCX:
        from docx import Document as Docx

        doc = Docx(io.BytesIO(data))
        lines = [p.text for p in doc.paragraphs]
        lines += [": ".join(c.text.strip() for c in row.cells) for t in doc.tables for row in t.rows]
        return ["\n".join(lines)], "docx_text", 0.95, {}
    return _recognised([data])


def read_pages(data: bytes, mime: str) -> tuple[list[str], str, float]:
    """Return (text per page, method, base confidence)."""
    return _read(data, mime)[:3]


def classify(text: str, filename: str, mime: str, custom: tuple = ()) -> tuple[str, float]:
    """`custom` is ((type key, keywords), ...) for document types an administrator added."""
    # Administrator types go first: on an equal score the more specific, added type wins.
    keywords = {**{key: tuple(w.lower() for w in words) for key, words in custom}, **_KEYWORDS}
    haystack = f"{filename.replace('_', ' ').replace('-', ' ')}\n{text}".lower()
    scores = {cat: sum(1 for k in words if k in haystack) for cat, words in keywords.items()}
    heading = text.strip().split("\n", 1)[0].lower() if text.strip() else filename.lower()
    for category, words in keywords.items():
        if any(k in heading for k in words):
            scores[category] += 3
    best = max(scores, key=scores.get)
    if scores[best]:
        return best, min(0.6 + 0.1 * scores[best], 0.98)
    if mime.startswith("image/"):
        return "damage_photo", 0.6
    return "unknown", 0.0


def _match(spec, pages: list[str]) -> tuple[str, int, str, str] | None:
    """First 'Label: value' line for this field, trying labels in order: (raw, page, page text, line)."""
    for label in spec.labels:
        pattern = re.compile(rf"^[ \t]*{re.escape(label)}[ \t]*[:\-–][ \t]*(.+?)[ \t]*$",
                             re.IGNORECASE | re.MULTILINE)
        for number, text in enumerate(pages, 1):
            found = pattern.search(text)
            if found:
                return found.group(1), number, text, found.group(0).strip()
    return None


def extract_from_text(pages: list[str], category: str, method: str, base: float,
                      scores: dict[str, float] | None = None) -> list[Candidate]:
    """A field is only produced when its label is actually present.

    A recognised line carries its own score, which replaces the document's average.
    """
    candidates = []
    for spec in FIELDS:
        match = _match(spec, pages) if category in spec.sources else None
        if not match:
            continue
        raw, number, text, line = match
        line_score = (scores or {}).get(line, base)
        confidence = 0.54 if "?" in raw else line_score
        if category == "claim_form" and "?" not in raw and "handwritten" in text.lower():
            confidence = line_score - 0.04
        try:
            value = normalise(spec.kind, raw)
        except ValueError:
            value, confidence = raw, 0.3
        candidates.append(Candidate(spec.name, value, round(confidence, 2), number, method))
    return candidates


def _locate(data: bytes, candidates: list[Candidate]) -> list[Candidate]:
    """Attach the normalised bounding box of the line each value was read from."""
    located = []
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        for c in candidates:
            page = doc[c.page - 1]
            box = None
            for label in BY_NAME[c.name].labels:
                hits = page.search_for(f"{label}:")
                if hits:
                    r, height = hits[0], page.rect.height
                    box = [0.06, round(r.y0 / height, 4), 0.94, round(r.y1 / height, 4)]
                    break
            located.append(replace(c, bbox=box))
    return located


def _from_model(data: bytes, mime: str, custom: tuple = ()) -> DocumentReading | None:
    result = llm.read_document(data, mime, tuple(key for key, _ in custom))
    if result is None:
        return None
    usage.record("document", *result["usage"])
    candidates = []
    for item in result["fields"]:
        spec = BY_NAME.get(item["name"])
        if spec is None or result["category"] not in spec.sources or not item["value"].strip():
            continue
        confidence = min(max(float(item["confidence"]), 0.0), 1.0)
        try:
            value = normalise(spec.kind, item["value"])
        except ValueError:
            value, confidence = item["value"], 0.3
        candidates.append(Candidate(spec.name, value, confidence, max(item["page"], 1), "claude_vision"))
    return DocumentReading(result["category"], result["category_confidence"], "claude_vision", candidates)


@lru_cache(maxsize=8)
def read_document(data: bytes, mime: str, filename: str, custom: tuple = ()) -> DocumentReading:
    """Cached so the classify and extract tools read (and pay for) a file only once per run."""
    pages, method, base, scores = _read(data, mime)
    text = "\n".join(pages)
    if method == "ocr" and LLM_ENABLED:
        reading = _from_model(data, mime, custom)
        if reading:
            return reading
    category, confidence = classify(text, filename, mime, custom)
    candidates = extract_from_text(pages, category, method, base, scores)
    if mime == "application/pdf" and method == "pdf_text":
        candidates = _locate(data, candidates)
    note = "" if text.strip() else "No readable text. Check the original and enter values by hand."
    return DocumentReading(category, confidence, method, candidates, note)


_CACHES = (_read, read_document)


def clear_cache() -> None:
    """Forget earlier readings, so processing a claim again really reads the files again."""
    for cached in _CACHES:
        cached.cache_clear()


def render_page(data: bytes, mime: str, page_number: int) -> bytes:
    """PNG preview of one page, for any supported type."""
    if mime == _DOCX:
        pages, _, _ = read_pages(data, mime)
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_textbox(pymupdf.Rect(50, 50, 545, 790), pages[0], fontsize=10)
            return page.get_pixmap(dpi=110).tobytes("png")
    kind = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}[mime]
    with pymupdf.open(stream=data, filetype=kind) as doc:
        if not 1 <= page_number <= doc.page_count:
            raise ValueError("page out of range")
        page = doc[page_number - 1]
        return _bounded_png(page, min(1100 / max(page.rect.width, 1), 2.0))
