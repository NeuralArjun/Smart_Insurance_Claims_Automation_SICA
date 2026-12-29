"""Runtime settings, read once from the environment."""
import os
import secrets
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("CLAIMS_DATA_DIR", BACKEND_DIR / "data"))
FRONTEND_DIST = Path(os.getenv("CLAIMS_FRONTEND_DIST", BACKEND_DIR.parent / "frontend" / "dist"))

DATA_DIR.mkdir(parents=True, exist_ok=True)


def _persisted_secret(name: str, env: str, factory) -> str:
    """Use the env secret; otherwise generate one once and keep it in the data dir (local use only)."""
    value = os.getenv(env)
    if value:
        return value
    path = DATA_DIR / name
    if not path.exists():
        path.write_text(factory(), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip()


def _fernet_key() -> str:
    from cryptography.fernet import Fernet

    return Fernet.generate_key().decode()


DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(DATA_DIR / 'claims.db').as_posix()}")
TOKEN_SECRET = _persisted_secret("token.secret", "CLAIMS_TOKEN_SECRET", lambda: secrets.token_urlsafe(48))
STORAGE_KEY = _persisted_secret("storage.key", "CLAIMS_STORAGE_KEY", _fernet_key)
TOKEN_TTL_SECONDS = int(os.getenv("CLAIMS_TOKEN_TTL", str(8 * 3600)))
DEMO_MODE = os.getenv("CLAIMS_DEMO_MODE", "1") == "1"
# Demo mode signs anyone in without a password, so by default only this machine may reach it.
DEMO_REMOTE = os.getenv("CLAIMS_DEMO_REMOTE", "0") == "1"
if not DEMO_MODE and not (os.getenv("CLAIMS_TOKEN_SECRET") and os.getenv("CLAIMS_STORAGE_KEY")):
    raise RuntimeError("Set CLAIMS_TOKEN_SECRET and CLAIMS_STORAGE_KEY when demo mode is off")
MAX_UPLOAD_BYTES = int(os.getenv("CLAIMS_MAX_UPLOAD_MB", "120")) * 1024 * 1024
TENANT = os.getenv("CLAIMS_TENANT", "default")

LLM_ENABLED = bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("CLAIMS_USE_LLM") == "1")
LLM_MODEL = os.getenv("CLAIMS_LLM_MODEL", "claude-opus-5-6")
# Published per-million-token prices of the default model, used only for the cost estimate in reports.
LLM_INPUT_PRICE = float(os.getenv("CLAIMS_LLM_INPUT_PRICE", "4"))
LLM_OUTPUT_PRICE = float(os.getenv("CLAIMS_LLM_OUTPUT_PRICE", "20"))
# Processing jobs: run by a worker thread, by `python -m app.worker`, or inline (tests).
JOB_WORKER = os.getenv("CLAIMS_WORKER", "1") == "1"
INLINE_JOBS = os.getenv("CLAIMS_INLINE_JOBS", "0") == "1"
CLAMAV_HOST = os.getenv("CLAMAV_HOST", "")
SMTP_HOST = os.getenv("SMTP_HOST", "")
