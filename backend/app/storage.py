"""Private object storage: opaque keys, encrypted at rest.

Local disk implementation; swap these functions for S3/MinIO in production.
"""
import uuid

from cryptography.fernet import Fernet

from .config import DATA_DIR, STORAGE_KEY

_root = DATA_DIR / "objects"
_root.mkdir(parents=True, exist_ok=True)
_fernet = Fernet(STORAGE_KEY.encode())


def put(data: bytes) -> str:
    key = uuid.uuid4().hex
    (_root / key).write_bytes(_fernet.encrypt(data))
    return key


def delete(key: str) -> None:
    if not key.isalnum():
        raise ValueError("invalid object key")
    (_root / key).unlink(missing_ok=True)


def encrypt_text(value: str) -> str:
    return _fernet.encrypt(value.encode()).decode()


def decrypt_text(token: str) -> str:
    return _fernet.decrypt(token.encode()).decode()


def get(key: str) -> bytes:
    if not key.isalnum():
        raise ValueError("invalid object key")
    return _fernet.decrypt((_root / key).read_bytes())
