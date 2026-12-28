"""The only module that talks to Lyzr."""
import hashlib
import threading
import time
import uuid
from datetime import timedelta

from lyzr import Studio
from lyzr.structured import ResponseParser
from sqlalchemy import func, select

from .. import config
from ..models import AgentRun, AgentVersion, Session, now
from . import definitions

_lock = threading.Lock()
TIMEOUT_SECONDS = 240


class AgentsUnavailable(Exception):
    """Lyzr could not be reached, refused, or returned something unusable."""


def studio() -> Studio:
    if not config.LYZR_API_KEY:
        raise AgentsUnavailable("No Lyzr API key is configured")
    return Studio(api_key=config.LYZR_API_KEY, timeout=TIMEOUT_SECONDS)


def published(name: str, client: Studio) -> AgentVersion:
    """The Lyzr agent for the current definition. Creates it the first time a definition is used.
    Published agents are never edited, so past runs stay explainable."""
    digest = definitions.digest(name)
    with _lock, Session() as db:
        version = db.scalars(select(AgentVersion).where(
            AgentVersion.name == name, AgentVersion.digest == digest)).first()
        if version:
            return version
        d, a = definitions.definition(name), definitions.AGENTS[name]
        agent = client.create_agent(
            name=f"tarnfield-{name}-{digest[:8]}", provider=d["model"], role=d["role"], goal=d["goal"],
            instructions=d["instructions"], temperature=d["temperature"], response_model=a["output"],
            store_messages=False)       # submissions stay in our database, not in Lyzr's chat history
        version = AgentVersion(name=name, digest=digest, lyzr_agent_id=agent.id, definition=d)
        db.add(version)
        db.commit()
        return version


def runs_left() -> int:
    with Session() as db:
        used = db.scalar(select(func.count(AgentRun.id)).where(AgentRun.started_at > now() - timedelta(days=1)))
    return max(0, config.DAILY_RUN_CAP - used)


def run(name: str, message: str, submission_id: int, tools=None) -> tuple[dict, dict]:
    """Run one agent. Returns its validated answer and a record of the run for the audit trail."""
    if runs_left() == 0:
        raise AgentsUnavailable("The daily limit on agent runs has been reached")
    try:
        client = studio()
        version = published(name, client)
    except AgentsUnavailable:
        raise
    except Exception as e:
        raise AgentsUnavailable(f"Lyzr did not accept the {name} agent ({type(e).__name__}: {str(e)[:200]})") from e

    error = None
    for attempt in (1, 2):
        if tools:
            tools.log.clear()
        output, answer, error, started = None, None, None, time.monotonic()
        session_id = f"tarnfield-{submission_id}-{uuid.uuid4().hex[:12]}"
        try:
            agent = client.get_agent(version.lyzr_agent_id)
            for function in tools.functions() if tools else []:
                agent.add_tool(function)
            output = agent.run(message, session_id=session_id, user_id="tarnfield-desk").response
            answer = ResponseParser.parse(output, definitions.AGENTS[name]["output"]).model_dump()
        except Exception as e:
            error = f"{type(e).__name__}: {str(e)[:300]}"
        with Session() as db:
            row = AgentRun(submission_id=submission_id, agent=name, version_digest=version.digest,
                           lyzr_agent_id=version.lyzr_agent_id, model=version.definition["model"], session_id=session_id,
                           seconds=round(time.monotonic() - started, 1), input=message, output=output,
                           tool_calls=list(tools.log) if tools else [], error=error)
            db.add(row)
            db.commit()
            run_id = row.id
        if answer is not None:
            return answer, {
                "run_id": run_id, "agent": name, "definition_sha256": version.digest,
                "lyzr_agent_id": version.lyzr_agent_id, "model": row.model, "session_id": session_id,
                "seconds": row.seconds, "attempt": attempt,
                "input_sha256": hashlib.sha256(message.encode()).hexdigest(),
                "tool_calls": row.tool_calls, "output": answer}
        if attempt == 1:
            time.sleep(2)
    raise AgentsUnavailable(f"The {name} agent failed twice ({error})")
