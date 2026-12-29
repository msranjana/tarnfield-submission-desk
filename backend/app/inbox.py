"""Stand-in for the shared inbox: samples from disk, and uploads."""
import json

from sqlalchemy import select

from standins.data import POLICY_SEED

from . import audit, config, documents, worker
from .models import Document, PolicyRecord, Session, Submission


def manifest() -> list[dict]:
    path = config.SAMPLES_DIR / "manifest.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def add_documents(db, submission: Submission, files: list[tuple[str, bytes]]) -> list[dict]:
    added = []
    for filename, content in files:
        parsed = documents.parse(filename, content)
        db.add(Document(submission_id=submission.id, filename=filename, content=content, **parsed))
        added.append({"filename": filename, "sha256": parsed["sha256"], "problem": parsed["problem"]})
    db.flush()
    return added


def receive(db, subject: str, sender: str, files: list[tuple[str, bytes]], sample_key: str | None = None,
            by: tuple[str, str] = ("Shared inbox", "system")) -> Submission:
    s = Submission(subject=subject, sender=sender, sample_key=sample_key, corrections={}, checks=[], flags=[], sent=[])
    db.add(s)
    db.flush()
    added = add_documents(db, s, files)
    audit.record(db, s.id, *by, "received", f"Received from {sender} with {len(added)} files",
                 {"subject": subject, "sender": sender, "documents": added})
    worker.enqueue(db, s.id)
    return s


def sample_files(key: str, names: list[str]) -> list[tuple[str, bytes]]:
    return [(n, (config.SAMPLES_DIR / key / n).read_bytes()) for n in names]


def receive_sample(db, sample: dict) -> Submission:
    return receive(db, sample["subject"], sample["sender"], sample_files(sample["key"], sample["files"]), sample["key"])


def find_sample(key: str) -> dict | None:
    return next((m for m in manifest() if m["key"] == key), None)


def next_sample(db) -> dict | None:
    seen = set(db.scalars(select(Submission.sample_key)))
    return next((m for m in manifest() if m["key"] not in seen), None)


def seed() -> None:
    """First start only: fill the policy system and put the first samples through the real agents."""
    with Session() as db:
        if not db.scalars(select(PolicyRecord).limit(1)).first():
            db.add_all(PolicyRecord(**r) for r in POLICY_SEED)
        if config.SEED_ON_START and config.LYZR_API_KEY and not db.scalars(select(Submission).limit(1)).first():
            for sample in manifest():
                if sample["preload"]:
                    receive_sample(db, sample)
        db.commit()
