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
_threads: list[threading.Thread] = []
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
            give_up = pipeline.without_analyst if kind == "analyse" else pipeline.to_manual
            give_up(submission_id, f"The agents could not finish. {reason}")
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
            try:
                run_job(job.id, job.submission_id, job.kind)
            except Exception:       # the database went away; the thread must outlive that
                log.exception("job %s was interrupted", job.id)
                _hand_back(job.id)
        else:
            _wake.wait(2)
            _wake.clear()


def requeue(job_id: int) -> None:
    with Session() as db:
        job = db.get(Job, job_id)
        if not job or job.state != "running":
            return
        if job.attempts < MAX_ATTEMPTS:
            job.state = "queued"
            db.commit()
            return
        job.state = "failed"
        kind, submission_id = job.kind, job.submission_id
        db.commit()
    # Give up in the same way a failed run does, so an interrupted email or re-analysis
    # never sends a file that is already prepared to a person as if it were unreadable.
    if kind == "email":
        pipeline._stage(submission_id, "")
    elif kind == "analyse":
        pipeline.without_analyst(submission_id, "The analyst was interrupted more than once.")
    else:
        pipeline.to_manual(submission_id, "Preparation was interrupted more than once.")


def _hand_back(job_id: int) -> None:
    """Keep trying until the database answers, so the submission is never left half prepared."""
    while not _stop.wait(5):
        try:
            return requeue(job_id)
        except Exception:
            log.exception("could not hand back job %s", job_id)


def healthy() -> bool:
    return all(t.is_alive() for t in _threads)


def recover() -> None:
    """After a restart, requeue interrupted jobs. Give up on one that keeps being interrupted."""
    with Session() as db:
        interrupted = db.scalars(select(Job.id).where(Job.state == "running")).all()
    for id in interrupted:
        requeue(id)


def start() -> None:
    recover()
    for n in range(THREADS):
        thread = threading.Thread(target=_loop, name=f"worker-{n}", daemon=True)
        thread.start()
        _threads.append(thread)
