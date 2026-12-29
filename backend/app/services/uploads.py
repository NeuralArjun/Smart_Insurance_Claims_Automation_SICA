"""Uploads are untrusted: check signature, size, pages and malware before storing."""
import io
import socket
import struct
import zipfile
from dataclasses import dataclass

import pymupdf
from PIL import Image

from ..config import CLAMAV_HOST

MIME = {
    "pdf": "application/pdf",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
_MAGIC = {"pdf": b"%PDF-", "jpg": b"\xff\xd8\xff", "jpeg": b"\xff\xd8\xff",
          "png": b"\x89PNG\r\n\x1a\n", "docx": b"PK\x03\x04"}
# Split so this source file is not itself detected as the EICAR test file.
_EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR" + b"-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
_PDF_ACTIVE = (b"/JavaScript", b"/JS ", b"/Launch", b"/EmbeddedFile")


@dataclass(frozen=True)
class Verdict:
    ok: bool
    mime: str
    pages: int = 1
    reason: str = ""


def _clamav_clean(data: bytes) -> bool:
    """clamd INSTREAM; raises OSError if the configured scanner is unreachable."""
    host, _, port = CLAMAV_HOST.partition(":")
    with socket.create_connection((host, int(port or 3310)), timeout=20) as conn:
        conn.sendall(b"zINSTREAM\0" + struct.pack(">I", len(data)) + data + struct.pack(">I", 0))
        return conn.recv(1024).rstrip(b"\0\n").endswith(b"OK")


def _inspect(ext: str, data: bytes, max_pages: int) -> tuple[int, str]:
    """Return (page count, rejection reason)."""
    if ext == "pdf":
        if any(marker in data for marker in _PDF_ACTIVE):
            return 0, "PDF contains scripts or embedded files"
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass:
                return 0, "PDF is password protected"
            if doc.page_count < 1 or doc.page_count > max_pages:
                return 0, f"PDF must have between 1 and {max_pages} pages"
            return doc.page_count, ""
    if ext == "docx":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            if "word/document.xml" not in names:
                return 0, "Not a Word document"
            if any("vbaProject" in n for n in names):
                return 0, "Macros are not allowed"
            if sum(i.file_size for i in z.infolist()) > 20 * 1024 * 1024:
                return 0, "File expands to an unsafe size"
        return 1, ""
    with Image.open(io.BytesIO(data)) as image:
        if image.width * image.height > 40_000_000:
            return 0, "Image dimensions are too large"
        image.verify()
    return 1, ""


def validate_upload(filename: str, data: bytes, max_mb: int = 15, max_pages: int = 30) -> Verdict:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in MIME:
        return Verdict(False, "", reason="Unsupported file type. Use PDF, JPG, PNG or DOCX")
    mime = MIME[ext]
    if not data:
        return Verdict(False, mime, reason="File is empty")
    if len(data) > max_mb * 1024 * 1024:
        return Verdict(False, mime, reason=f"File is larger than {max_mb} MB")
    if _EICAR in data:
        return Verdict(False, mime, reason="Malware detected")
    if not data.startswith(_MAGIC[ext]):
        return Verdict(False, mime, reason="File contents do not match its extension")
    try:
        if CLAMAV_HOST and not _clamav_clean(data):
            return Verdict(False, mime, reason="Malware detected")
        pages, reason = _inspect(ext, data, max_pages)
    except OSError as error:
        if CLAMAV_HOST:
            return Verdict(False, mime, reason="Malware scanner unavailable; try again")
        return Verdict(False, mime, reason=f"File is corrupt or unreadable ({type(error).__name__})")
    except Exception as error:  # parsers raise many types on hostile input
        return Verdict(False, mime, reason=f"File is corrupt or unreadable ({type(error).__name__})")
    return Verdict(not reason, mime, pages, reason)
