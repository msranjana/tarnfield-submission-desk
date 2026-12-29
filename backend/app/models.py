"""Database tables. Postgres in production, SQLite for local work and tests."""
from datetime import datetime, timezone

from sqlalchemy import (JSON, DateTime, ForeignKey, Integer, LargeBinary, String, Text,
                        UniqueConstraint, create_engine, event, inspect, text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from . import config


def now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    type_annotation_map = {dict: JSON, list: JSON}


class Submission(Base):
    """One broker submission.

    status: processing    agents are working on it
            needs_check   an assistant has items to resolve
            awaiting_broker  we asked the broker for something (can still be decided)
            ready         an underwriter can decide
            referred      a senior underwriter must decide
            manual        the agents could not prepare it; a person must
            decided       closed
    """
    __tablename__ = "submissions"
    id: Mapped[int] = mapped_column(primary_key=True)
    sample_key: Mapped[str | None] = mapped_column(String(60))
    subject: Mapped[str] = mapped_column(String(300))
    sender: Mapped[str] = mapped_column(String(200), default="")
    received_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    status: Mapped[str] = mapped_column(String(30), default="processing", index=True)
    stage: Mapped[str] = mapped_column(String(60), default="Waiting to start")
    problem: Mapped[str | None] = mapped_column(Text)
    extraction: Mapped[dict | None]          # reader output after evidence checks
    corrections: Mapped[dict] = mapped_column(default=dict)   # field -> human value
    checks: Mapped[list] = mapped_column(default=list)        # appetite rule results
    flags: Mapped[list] = mapped_column(default=list)         # items for the assistant
    assessment: Mapped[dict | None]          # analyst output plus rule guardrail
    email: Mapped[dict | None]               # draft or sent broker email
    policy_ref: Mapped[str | None] = mapped_column(String(40))
    first_response_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision: Mapped[dict | None]            # latest human decision
    owner: Mapped[dict | None]               # who is working on it: id, name, role, at
    sent: Mapped[list | None]                # every email sent to the broker, oldest first
    sent_back: Mapped[dict | None]           # why a senior returned this, or why it was reopened
    documents: Mapped[list["Document"]] = relationship(order_by="Document.id")


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("submissions.id"), index=True)
    filename: Mapped[str] = mapped_column(String(300))
    sha256: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(10))
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    segments: Mapped[list] = mapped_column(default=list)
    problem: Mapped[str | None] = mapped_column(Text)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("submissions.id"))
    kind: Mapped[str] = mapped_column(String(20))            # full | analyse | email
    state: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class AgentVersion(Base):
    """A published agent definition. A changed definition makes a new Lyzr agent,
    so an old run always points at the exact prompt and model that produced it."""
    __tablename__ = "agent_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40))
    digest: Mapped[str] = mapped_column(String(64))
    lyzr_agent_id: Mapped[str] = mapped_column(String(80))
    definition: Mapped[dict]
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    __table_args__ = (UniqueConstraint("name", "digest"),)


class AgentRun(Base):
    __tablename__ = "agent_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("submissions.id"), index=True)
    agent: Mapped[str] = mapped_column(String(40))
    version_digest: Mapped[str] = mapped_column(String(64))
    lyzr_agent_id: Mapped[str] = mapped_column(String(80))
    model: Mapped[str] = mapped_column(String(80))
    session_id: Mapped[str] = mapped_column(String(80))
    started_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    seconds: Mapped[float | None]
    input: Mapped[str] = mapped_column(Text)
    output: Mapped[str | None] = mapped_column(Text)
    tool_calls: Mapped[list] = mapped_column(default=list)
    error: Mapped[str | None] = mapped_column(Text)


class AuditEvent(Base):
    """Append-only. A database trigger rejects updates and deletes."""
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("submissions.id"), index=True)
    seq: Mapped[int]
    at: Mapped[str] = mapped_column(String(40))
    actor: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(40))
    type: Mapped[str] = mapped_column(String(40))
    summary: Mapped[str] = mapped_column(Text)
    data: Mapped[dict]
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))
    __table_args__ = (UniqueConstraint("submission_id", "seq"),)


class PolicyRecord(Base):
    """Stand-in for Tarnfield's policy administration system."""
    __tablename__ = "policy_system_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    ref: Mapped[str] = mapped_column(String(40), unique=True)
    submission_id: Mapped[int | None]
    insured_name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(60))
    broker: Mapped[str] = mapped_column(String(200), default="")
    detail: Mapped[dict] = mapped_column(default=dict)


connect_args = {"check_same_thread": False, "timeout": 30} if config.DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(config.DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
Session = sessionmaker(engine, expire_on_commit=False)

if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def _pragmas(conn, _):
        conn.execute("PRAGMA journal_mode=WAL")

TRIGGERS = {
    "sqlite": [
        f"""CREATE TRIGGER IF NOT EXISTS audit_no_{op} BEFORE {op.upper()} ON audit_events
            BEGIN SELECT RAISE(ABORT, 'audit_events is append-only'); END""" for op in ("update", "delete")],
    "postgresql": [
        """CREATE OR REPLACE FUNCTION audit_append_only() RETURNS trigger AS $$
           BEGIN RAISE EXCEPTION 'audit_events is append-only'; END; $$ LANGUAGE plpgsql""",
        """CREATE OR REPLACE TRIGGER audit_append_only BEFORE UPDATE OR DELETE ON audit_events
           FOR EACH ROW EXECUTE FUNCTION audit_append_only()""",
        """CREATE OR REPLACE TRIGGER audit_no_truncate BEFORE TRUNCATE ON audit_events
           FOR EACH STATEMENT EXECUTE FUNCTION audit_append_only()"""],
}


def init_db() -> None:
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        have = {c["name"] for c in inspect(conn).get_columns("submissions")}
        for name in ("owner", "sent", "sent_back"):     # added after the first release
            if name not in have:
                conn.execute(text(f"ALTER TABLE submissions ADD COLUMN {name} JSON"))
        for statement in TRIGGERS[engine.dialect.name]:
            conn.execute(text(statement))
