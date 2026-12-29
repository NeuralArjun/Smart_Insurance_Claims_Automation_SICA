"""Run the processing worker on its own: `python -m app.worker` (set CLAIMS_WORKER=0 for the API)."""
import logging

from .db import init_db
from .jobs import recover, work_forever

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    init_db()
    recover()
    work_forever()
