"""Processing queue kept in the database, worked by a thread or by `python -m app.worker`."""
import logging
import threading

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .agents import graph
from .db import session_scope
from .models import Job
from .services import audit, claims

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
_wake = threading.Event()
_stop = threading.Event()


def enqueue(session: Session, claim_id: str) -> None:
    session.add(Job(claim_id=claim_id))


def wake() -> None:
    _wake.set()


def _process(claim_id: str) -> None:
    """A failure leaves the checkpoint in place, so a retry resumes rather than restarts."""
    if "field_action" in graph.waiting_at(claim_id):
        graph.resume(claim_id, "field_action", {"action": "resubmit"})
    else:
        graph.start(claim_id)


def _take() -> tuple[int, str] | None:
    with session_scope() as s:
        job = s.scalars(select(Job).where(Job.status == "queued").order_by(Job.id).limit(1)).first()
        if job is None:
            return None
        # Only one worker can move a job from queued to running.
        taken = s.execute(update(Job).where(Job.id == job.id, Job.status == "queued")
                          .values(status="running", attempts=Job.attempts + 1))
        return (job.id, job.claim_id) if taken.rowcount else None


def _finish(job_id: int, claim_id: str, error: Exception | None) -> None:
    with session_scope() as s:
        job = s.get(Job, job_id)
        if error is None:
            job.status, job.error = "done", ""
            return
        job.error = type(error).__name__
        job.status = "queued" if job.attempts < MAX_ATTEMPTS else "failed"
        if job.status == "failed":
            claims.set_status(claims.get_claim(s, claim_id), "UPLOADED")
            audit.record(s, category="workflow", claim_id=claim_id,
                         summary="Processing failed; waiting for retry")


def run_pending() -> None:
    while taken := _take():
        job_id, claim_id = taken
        try:
            _process(claim_id)
        except Exception as error:  # record it and keep the worker alive
            log.exception("Processing failed for %s", claim_id)
            _finish(job_id, claim_id, error)
        else:
            _finish(job_id, claim_id, None)


def recover() -> None:
    """Jobs left running by a stopped server go back in the queue."""
    with session_scope() as s:
        s.execute(update(Job).where(Job.status == "running").values(status="queued"))


def work_forever() -> None:
    while not _stop.is_set():
        _wake.clear()
        try:
            run_pending()
        except Exception:
            log.exception("Job worker error")
        _wake.wait(2)


def start_worker() -> None:
    _stop.clear()
    threading.Thread(target=work_forever, name="claims-jobs", daemon=True).start()


def stop_worker() -> None:
    _stop.set()
    _wake.set()
