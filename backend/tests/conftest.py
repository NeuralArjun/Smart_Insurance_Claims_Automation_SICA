"""Point every test at a throwaway data directory before the app is imported."""
import os
import sys
import tempfile
from pathlib import Path

os.environ["CLAIMS_DATA_DIR"] = tempfile.mkdtemp(prefix="claims-test-")
os.environ["CLAIMS_DEMO_MODE"] = "1"
os.environ["CLAIMS_INLINE_JOBS"] = "1"
os.environ["CLAIMS_WORKER"] = "0"
for name in ("DATABASE_URL", "ANTHROPIC_API_KEY", "CLAIMS_USE_LLM", "CLAMAV_HOST", "SMTP_HOST"):
    os.environ.pop(name, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
