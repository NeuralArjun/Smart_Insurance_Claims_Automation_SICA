"""Time-based one-time codes (RFC 6238), as used by authenticator apps."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from .. import storage

_PERIOD, _DIGITS, _WINDOW = 30, 6, 1
ISSUER = "Insurance Claims"


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def seal(secret: str) -> str:
    """Encrypt the secret before it is stored."""
    return storage.encrypt_text(secret)


def open_sealed(sealed: str) -> str:
    return storage.decrypt_text(sealed)


def setup_uri(secret: str, account: str) -> str:
    return f"otpauth://totp/{quote(ISSUER)}:{quote(account)}?secret={secret}&issuer={quote(ISSUER)}"


def code_at(secret: str, step: int) -> str:
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10 ** _DIGITS).zfill(_DIGITS)


def matching_step(secret: str, code: str, last_step: int) -> int | None:
    """The time step this code belongs to; None if wrong or already used."""
    current = int(time.time() // _PERIOD)
    for step in range(current - _WINDOW, current + _WINDOW + 1):
        if step > last_step and hmac.compare_digest(code_at(secret, step).encode(), code.encode()):
            return step
    return None
