"""The audit record: append-only, with each entry chained to the one before it."""
import hashlib
import json
from datetime import datetime, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .models import AuditEvent

GENESIS = "0" * 64


def _digest(event: dict) -> str:
    return hashlib.sha256(json.dumps(event, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _body(e: AuditEvent) -> dict:
    return {k: getattr(e, k) for k in
            ("submission_id", "seq", "at", "actor", "role", "type", "summary", "data", "prev_hash")}


def record(db: Session, submission_id: int, actor: str, role: str, type: str, summary: str,
           data: dict | None = None) -> AuditEvent:
    """Add one entry in the caller's transaction, so an action and its record succeed or fail together."""
    if db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": submission_id})
    db.flush()
    last = db.scalars(select(AuditEvent).where(AuditEvent.submission_id == submission_id)
                      .order_by(AuditEvent.seq.desc()).limit(1)).first()
    event = AuditEvent(
        submission_id=submission_id, seq=last.seq + 1 if last else 1,
        at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        actor=actor, role=role, type=type, summary=summary,
        # Round-trip so what we hash is exactly what the database gives back.
        data=json.loads(json.dumps(data or {}, default=str)),
        prev_hash=last.hash if last else GENESIS)
    event.hash = _digest(_body(event))
    db.add(event)
    db.flush()
    return event


def events(db: Session, submission_id: int) -> list[AuditEvent]:
    return list(db.scalars(select(AuditEvent).where(AuditEvent.submission_id == submission_id)
                           .order_by(AuditEvent.seq)))


def verify(chain: list[AuditEvent]) -> dict:
    """Recompute every hash. Reports the first entry that does not match."""
    previous = GENESIS
    for position, e in enumerate(chain, 1):
        if e.seq != position or e.prev_hash != previous or e.hash != _digest(_body(e)):
            return {"intact": False, "entries": len(chain), "broken_at": position}
        previous = e.hash
    return {"intact": True, "entries": len(chain), "last_hash": previous}
