"""Background jobs. The queue is a database table, so a restart loses nothing."""
import logging
import threading

from sqlalchemy import select, update

from .agents import pipeline
from .agents.lyzr_client import AgentsUnavailable
from .models import Job, Session, Submission

log = logging.getLogger("worker")
_wake = threading.Event()
_stop = threading.Event()
THREADS, MAX_ATTEMPTS = 2, 2


def enqueue(db, submission_id: int, kind: str = "full") -> None:
    db.add(Job(submission_id=submission_id, kind=kind))
    _wake.set()


def _claim() -> Job | None:
    with Session() as db:
        # Oldest first, one job per submission at a time.
        busy = select(Job.submission_id).where(Job.state == "running")
        job = db.scalars(select(Job).where(Job.state == "queued", Job.submission_id.not_in(busy))
                         .order_by(Job.id).limit(1)).first()
        if not job:
            return None
        won = db.execute(update(Job).where(Job.id == job.id, Job.state == "queued")
                         .values(state="running", attempts=Job.attempts + 1)).rowcount
        db.commit()
        return job if won else None


def run_job(job_id: int, submission_id: int, kind: str) -> None:
    state = "done"
    try:
        if kind == "full":
            pipeline.prepare(submission_id)
        elif kind == "analyse":
            pipeline.analyse(submission_id)
            pipeline.finish_reanalysis(submission_id)
        elif kind == "email":
            pipeline.draft_email(submission_id)
            pipeline._stage(submission_id, "")
    except Exception as e:
        state = "failed"
        log.exception("job %s failed", job_id)
        if kind == "email":         # the submission itself is fine; the assistant can write the email
            pipeline._stage(submission_id, "")
        else:
            reason = str(e) if isinstance(e, AgentsUnavailable) else f"Unexpected error ({type(e).__name__})"
            pipeline.to_manual(submission_id, f"The agents could not finish. {reason}")
    with Session() as db:
        db.get(Job, job_id).state = state
        db.commit()


def _loop() -> None:
    while not _stop.is_set():
        try:
            job = _claim()
        except Exception:
            log.exception("could not read the job queue")
            job = None
        if job:
            run_job(job.id, job.submission_id, job.kind)
        else:
            _wake.wait(2)
            _wake.clear()


def recover() -> None:
    """After a restart, requeue interrupted jobs. Give up on one that keeps being interrupted."""
    with Session() as db:
        for job in db.scalars(select(Job).where(Job.state == "running")).all():
            if job.attempts >= MAX_ATTEMPTS:
                job.state = "failed"
                db.commit()
                pipeline.to_manual(job.submission_id, "Preparation was interrupted more than once.")
            else:
                job.state = "queued"
        db.commit()


def start() -> None:
    recover()
    for n in range(THREADS):
        threading.Thread(target=_loop, name=f"worker-{n}", daemon=True).start()
