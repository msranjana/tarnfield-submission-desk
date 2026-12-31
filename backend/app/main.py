"""The web API. Agents prepare; every state change below is made by a named person."""
import re
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from statistics import median

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, text

from . import audit, auth, config, documents, facts, inbox, record, rules, worker
from .agents import lyzr_client, pipeline
from .models import Document, PolicyRecord, Session, Submission, init_db, now


@asynccontextmanager
async def lifespan(_: FastAPI):
    if config.PRODUCTION and config.SESSION_SECRET == "dev-only-secret":
        raise RuntimeError("Set SESSION_SECRET")
    init_db()
    worker.start()
    inbox.seed()
    yield


app = FastAPI(title="Tarnfield submission desk", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "same-origin"
    if not request.url.path.endswith("/file"):      # the browser's own PDF viewer needs to load itself
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; font-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'")
    if config.PRODUCTION:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


def database():
    with Session() as db:
        yield db


def load(db, id: int, *statuses: str) -> Submission:
    """Fetch and lock a submission, and refuse if it has moved on since the page was opened."""
    s = db.scalars(select(Submission).where(Submission.id == id).with_for_update()).first()
    if not s:
        raise HTTPException(404, "Submission not found")
    if statuses and s.status not in statuses:
        raise HTTPException(409, "This submission has changed since you opened it. Refresh to see where it is now.")
    return s


# ---------- Access ----------

class SignIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)
    remember: bool = False


@app.post("/api/signin")
def sign_in(body: SignIn, response: Response):
    persona = auth.sign_in(body.email, body.password)
    if not persona:
        raise HTTPException(401, "That email and password do not match an account")
    auth.write(response, {"persona": persona["id"]}, body.remember)
    return persona


@app.post("/api/signout")
def sign_out(response: Response):
    response.delete_cookie(auth.COOKIE)
    return {"ok": True}


@app.get("/api/me")
def me(request: Request):
    return {"persona": auth.PERSONAS.get(auth.read(request).get("persona", "")),
            "personas": list(auth.PERSONAS.values()), "demo_password": config.DEMO_PASSWORD}


# ---------- Views ----------

TURN = {"assistant": ("needs_check", "manual"), "underwriter": ("ready", "awaiting_broker", "manual"), "senior": ("referred",), "compliance": ()}
DECIDABLE = {"underwriter": ("ready", "awaiting_broker", "manual"), "senior": ("ready", "awaiting_broker", "manual", "referred")}
WORKABLE = {"assistant": ("needs_check", "manual"), **DECIDABLE}
REMIND_AFTER, RESPONSE_TARGET = timedelta(days=3), timedelta(days=3)


def holder(s: Submission) -> dict | None:
    """Who is working on this. It lapses once the submission moves to a stage that person cannot act on."""
    return s.owner if s.owner and s.status in WORKABLE.get(s.owner["role"], ()) else None


def claim(s: Submission, persona: dict) -> None:
    """The first person to act on a submission holds it, so two people never do the same work."""
    held = holder(s)
    if held and held["id"] != persona["id"]:
        raise HTTPException(409, f"{held['name']} is working on this. Take it over first if you need to.")
    if not held:
        s.owner = {"id": persona["id"], "name": persona["name"], "role": persona["role"], "at": now().isoformat() + "Z"}


def last_sent(s: Submission) -> datetime | None:
    at = s.sent[-1]["sent_at"] if s.sent else (s.email or {}).get("sent_at")
    return datetime.fromisoformat(at.rstrip("Z")) if at else None


def overdue(s: Submission) -> bool:
    return s.status == "awaiting_broker" and bool(last_sent(s)) and now() - last_sent(s) > REMIND_AFTER


def untold(s: Submission) -> bool:
    """Decided, but the broker has not been sent the answer."""
    return s.status == "decided" and (s.email or {}).get("kind") == "reply" and not s.email["sent_at"]


def yours(s: Submission, persona: dict) -> bool:
    return (s.status in TURN[persona["role"]] or persona["role"] == "assistant" and overdue(s)
            or untold(s) and s.decision["by"] == persona["name"])


def why(s: Submission) -> str:
    n = sum(i["state"] == "open" for i in s.flags)
    if s.status == "processing":
        return s.stage
    if s.status == "manual":
        return "Agents could not prepare this"
    if s.status == "needs_check":
        return f"{n} item{'' if n == 1 else 's'} to settle" if n else "Nothing missing, confirm and pass on"
    if s.status == "awaiting_broker":
        days = (now() - last_sent(s)).days if last_sent(s) else 0
        return f"No reply from the broker for {days} days" if overdue(s) else "Waiting on broker, can be decided early"
    if s.status == "ready":
        if s.sent_back:
            return f"{ {'returned': 'Returned', 'reopened': 'Reopened'}[s.sent_back['kind']]} by {s.sent_back['by']}"
        return "Outside appetite, quick decision" if any(c["status"] == "decline" for c in s.checks) else "Ready for a decision"
    if s.status == "referred":
        return f"Referred by {s.decision['by']}"
    return f"{ {'quote': 'Quoted', 'decline': 'Declined'}[s.decision['decision']]} by {s.decision['by']}" + (", broker not told yet" if untold(s) else "")


def summary(s: Submission, persona: dict) -> dict:
    x = s.extraction
    return {"id": s.id, "status": s.status, "why": why(s), "subject": s.subject, "sender": s.sender,
            "insured": facts.value(x, s.corrections, "insured_name") if x else "",
            "broker": facts.value(x, s.corrections, "broker_company") if x else "",
            "effective_date": facts.value(x, s.corrections, "effective_date") if x else "",
            "tiv": facts.tiv(x, s.corrections) if x else None,
            "recommendation": (s.assessment or {}).get("recommendation"),
            "received_at": s.received_at.isoformat() + "Z",
            "first_response_at": s.first_response_at.isoformat() + "Z" if s.first_response_at else None,
            "policy_ref": s.policy_ref, "owner": holder(s), "yours": yours(s, persona),
            "outcome": s.decision["decision"] if s.status == "decided" else None,
            "differs": bool(s.decision and s.decision.get("differs"))}


@app.get("/api/queue")
def queue(db=Depends(database), persona: dict = Depends(auth.user)):
    rows = db.scalars(select(Submission).order_by(Submission.received_at, Submission.id)).all()
    return {"items": [summary(s, persona) for s in rows],
            "samples": [{"key": m["key"], "subject": m["subject"].removeprefix("New submission: "), "received": sum(s.sample_key == m["key"] for s in rows)}
                        for m in inbox.manifest()],
            "agents_ready": bool(config.LYZR_API_KEY), "runs_left": lyzr_client.runs_left()}


@app.get("/api/overview")
def overview(db=Depends(database), _: dict = Depends(auth.require("senior", "compliance"))):
    """How the desk is doing against the wait the client wants to cut."""
    rows = db.scalars(select(Submission)).all()
    hours = [(s.first_response_at - s.received_at).total_seconds() / 3600 for s in rows if s.first_response_at]
    waiting = [s for s in rows if not s.first_response_at and (s.status != "decided" or untold(s))]
    decided = [s for s in rows if s.status == "decided"]
    compared = [s for s in decided if s.decision.get("recommendation")]
    found = [f for s in rows if s.extraction for f in s.extraction["fields"].values() if f["value"]]
    return {
        "received": len(rows), "responded": len(hours), "median_response_hours": round(median(hours), 1) if hours else None,
        "target_hours": RESPONSE_TARGET.total_seconds() / 3600, "within_target": sum(h <= RESPONSE_TARGET.total_seconds() / 3600 for h in hours),
        "waiting": len(waiting), "waiting_over_a_day": sum(now() - s.received_at > timedelta(days=1) for s in waiting),
        "outcomes": {k: sum(s.decision["decision"] == k for s in decided) for k in ("quote", "decline")},
        "compared": len(compared), "differed": sum(bool(s.decision.get("differs")) for s in compared),
        "values_found": len(found), "values_matched": sum(f["verified"] for f in found),
        "values_corrected": sum(f in s.corrections and s.corrections[f]["value"] != s.extraction["fields"][f]["value"]
                                for s in rows if s.extraction for f in facts.FIELDS),
    }


def view(db, s: Submission, persona: dict) -> dict:
    x, role = s.extraction, persona["role"]
    fields = []
    for field, (label, required) in facts.FIELDS.items() if x else ():
        f, c = x["fields"][field], s.corrections.get(field)
        fields.append({"field": field, "label": label, "required": required, **f, "agent_value": f["value"],
                       "value": c["value"] if c else f["value"], "correction": c})
    sample = inbox.find_sample(s.sample_key)
    names = {d.filename for d in s.documents}
    held = holder(s)
    free = not held or held["id"] == persona["id"]
    can_work = free and role == "assistant" and s.status in ("needs_check", "manual")
    can_decide = free and s.status in DECIDABLE.get(role, ())
    can_add = role == "assistant" and (s.status in ("awaiting_broker", "ready", "referred") or can_work)
    return {
        **summary(s, persona), "stage": s.stage, "problem": s.problem, "fields": fields,
        "locations": facts.rows(x, s.corrections, "locations") if x else [],
        "losses": facts.rows(x, s.corrections, "losses") if x else [], "sent": s.sent or ([s.email] if last_sent(s) else []),
        "sent_back": s.sent_back, "by_hand": bool(x and x.get("by_hand")),
        "loss_history": facts.history(x, s.corrections) if x else None, "loss_summary": facts.losses(x, s.corrections) if x else None,
        "flags": s.flags, "checks": s.checks, "assessment": s.assessment, "email": s.email, "decision": s.decision,
        "documents": [{"id": d.id, "key": f"D{n}", "filename": d.filename, "kind": d.kind, "segments": d.segments,
                       "problem": d.problem} for n, d in enumerate(s.documents, 1)],
        "can": {"work": can_work, "decide": can_decide,
                "take": s.status in WORKABLE.get(role, ()), "add_documents": can_add,
                "sample_reply": bool(can_add and sample and sample.get("reply") and s.email and s.email.get("sent_at")
                                     and not names & set(sample["reply"])),
                "refer": can_decide and role == "underwriter",
                "edit": can_work and s.status == "needs_check", "enter": can_work and s.status == "manual",
                "send": sendable(s, persona) and (s.status != "needs_check" and s.status != "manual" or can_work),
                "remind": role == "assistant" and s.status == "awaiting_broker" and not sendable(s, persona),
                "ask": can_decide and s.status in ("ready", "awaiting_broker") and bool(x),
                "return": can_decide and role == "senior" and s.status == "referred", "reopen": can_reopen(s, persona),
                "quote_block": quote_block(s, persona) if can_decide else None},
    }


def sendable(s: Submission, persona: dict) -> bool:
    """Whether there is an unsent email this person may send at this stage."""
    if not s.email or s.email.get("sent_at") or s.stage:
        return False
    if s.status == "decided":
        return s.email.get("kind") == "reply" and persona["role"] in WORKABLE
    if s.status == "awaiting_broker":
        return s.email.get("kind") == "reminder" and persona["role"] == "assistant"
    return s.status in WORKABLE["assistant"] and persona["role"] == "assistant"


def can_reopen(s: Submission, persona: dict) -> bool:
    return s.status == "decided" and (persona["role"] == "senior" or
                                      persona["role"] == "underwriter" and s.decision["by"] == persona["name"])


def quote_block(s: Submission, persona: dict) -> str | None:
    runs = next((i for i in s.flags if i["id"] == "loss_runs"), None)
    if runs and runs["state"] != "resolved":
        return "Carrier loss runs are still outstanding. The guide requires them before a quote (4.2)"
    # An assistant can note why loss runs are missing, but only a senior underwriter can quote without them.
    enough = s.extraction and facts.losses(s.extraction, s.corrections)["years_covered"] >= rules.L["loss_run_years"]
    if runs and runs["kind"] == "missing" and not enough and persona["role"] != "senior":
        return "Loss runs were not provided. Only a senior underwriter can quote without them (guide 4.2)"
    return rules.quote_block(persona, s.extraction, s.corrections, s.checks)


@app.get("/api/submissions/{id}")
def detail(id: int, db=Depends(database), persona: dict = Depends(auth.user)):
    return view(db, load(db, id), persona)


@app.get("/api/documents/{id}/file")
def file(id: int, db=Depends(database), _: dict = Depends(auth.user)):
    d = db.get(Document, id)
    if not d:
        raise HTTPException(404, "Document not found")
    # Only real PDFs open in the browser. A mislabelled upload downloads instead, so it can never run as a page.
    safe = re.sub(r'[^\w. -]', "_", d.filename, flags=re.ASCII)
    is_pdf = d.kind == "pdf" and d.content.startswith(b"%PDF")
    return Response(d.content, media_type="application/pdf" if is_pdf else "application/octet-stream",
                    headers={"Content-Disposition": f'{"inline" if is_pdf else "attachment"}; filename="{safe}"'})


@app.get("/api/documents/{id}/pages/{page}.png")
def page_image(id: int, page: int, db=Depends(database), _: dict = Depends(auth.user)):
    d = db.get(Document, id)
    if not d or d.kind != "pdf" or not 1 <= page <= len(d.segments):
        raise HTTPException(404, "Page not found")
    return Response(documents.render_page(d.content, page), media_type="image/png",
                    headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/documents/{id}/highlight")
def highlight(id: int, page: int, quote: str, db=Depends(database), _: dict = Depends(auth.user)):
    d = db.get(Document, id)
    if not d or d.kind != "pdf" or not 1 <= page <= len(d.segments):
        raise HTTPException(404, "Page not found")
    return documents.highlight(d.content, page, quote[:2000])


# ---------- Intake ----------

def _uploads(files: list[UploadFile]) -> list[tuple[str, bytes]]:
    if not 1 <= len(files) <= 8:
        raise HTTPException(400, "Attach between one and eight files")
    out = []
    for f in files:
        name = re.split(r"[\\/]", f.filename or "file")[-1][:200]
        content = f.file.read(documents.MAX_BYTES + 1)
        try:
            documents.check(name, content)
        except documents.UnsupportedFile as e:
            raise HTTPException(400, str(e))
        out.append((name, content))
    return out


@app.post("/api/submissions")
def upload(subject: str = Form(min_length=3, max_length=200), sender: str = Form(min_length=3, max_length=200),
           note: str = Form("", max_length=10000), files: list[UploadFile] = File(...),
           db=Depends(database), persona: dict = Depends(auth.require("assistant", "underwriter", "senior"))):
    attached = _uploads(files)
    if note.strip():
        attached.append(("Covering note.txt", note.encode()))
    s = inbox.receive(db, subject, sender, attached, by=(persona["name"], persona["title"]))
    db.commit()
    return {"id": s.id}


class Sample(BaseModel):
    key: str = Field(max_length=60)


@app.post("/api/inbox/next")
def next_sample(body: Sample | None = None, db=Depends(database), _: dict = Depends(auth.require(*WORKABLE))):
    """A named sample arrives as a fresh copy, however often it has been used before."""
    sample = inbox.find_sample(body.key) if body else inbox.next_sample(db)
    if not sample:
        raise HTTPException(404, "There is no such sample. You can still upload your own files.")
    s = inbox.receive_sample(db, sample)
    db.commit()
    return {"id": s.id}


assistant = auth.require("assistant")


def _reprocess(db, s: Submission, files, persona) -> dict:
    if s.status not in WORKABLE["assistant"]:     # new files bring it back to assistants, whoever had it
        s.owner = s.decision = s.sent_back = None
    else:
        claim(s, persona)
    added = inbox.add_documents(db, s, files)
    # A question to the broker is open again until the new files answer it.
    s.flags = [{**i, "state": "open"} if i["state"] == "asked" else i for i in s.flags]
    s.sent = s.sent or ([s.email] if last_sent(s) else [])
    s.status, s.stage, s.problem, s.email = "processing", "Waiting to start", None, None
    audit.record(db, s.id, persona["name"], persona["title"], "documents_added",
                 f"Added {len(added)} file{'' if len(added) == 1 else 's'} from the broker", {"documents": added})
    worker.enqueue(db, s.id)
    db.commit()
    return {"ok": True}


@app.post("/api/submissions/{id}/documents")
def more_documents(id: int, files: list[UploadFile] = File(...), db=Depends(database), persona: dict = Depends(assistant)):
    attached = _uploads(files)
    return _reprocess(db, load(db, id, "needs_check", "manual", "awaiting_broker", "ready", "referred"), attached, persona)


@app.post("/api/submissions/{id}/sample-reply")
def sample_reply(id: int, db=Depends(database), persona: dict = Depends(assistant)):
    s = load(db, id, "needs_check", "manual", "awaiting_broker", "ready", "referred")
    sample = inbox.find_sample(s.sample_key)
    if not sample or not sample["reply"] or {d.filename for d in s.documents} & set(sample["reply"]):
        raise HTTPException(404, "There is no broker reply for this sample")
    return _reprocess(db, s, inbox.sample_files(sample["key"], sample["reply"]), persona)


@app.post("/api/submissions/{id}/retry")
def retry(id: int, db=Depends(database), persona: dict = Depends(assistant)):
    s = load(db, id, "manual")
    claim(s, persona)
    s.status, s.stage, s.problem = "processing", "Waiting to start", None
    audit.record(db, s.id, persona["name"], persona["title"], "retry", "Asked the agents to try again")
    worker.enqueue(db, s.id)
    db.commit()
    return {"ok": True}


# ---------- Who is working on it ----------

@app.post("/api/submissions/{id}/take")
def take(id: int, db=Depends(database), persona: dict = Depends(auth.require(*WORKABLE))):
    s = load(db, id, *WORKABLE[persona["role"]])
    held = holder(s)
    if not held or held["id"] != persona["id"]:
        s.owner = None
        claim(s, persona)
        audit.record(db, s.id, persona["name"], persona["title"], "taken",
                     f"Took over from {held['name']}" if held else "Started working on this")
        db.commit()
    return view(db, s, persona)


@app.post("/api/submissions/{id}/release")
def release(id: int, db=Depends(database), persona: dict = Depends(auth.require(*WORKABLE))):
    s = load(db, id, *WORKABLE[persona["role"]])
    held = holder(s)
    if held and held["id"] == persona["id"]:
        s.owner = None
        audit.record(db, s.id, persona["name"], persona["title"], "released", "Put this back for a colleague")
        db.commit()
    return view(db, s, persona)


# ---------- Assistant ----------

class Resolution(BaseModel):
    action: str = Field(pattern="^(set|accept|reopen)$")
    value: str = Field("", max_length=1000)
    note: str = Field("", max_length=1000)


def _person(persona: dict, note: str) -> dict:
    return {"by": persona["name"], "at": now().isoformat() + "Z", "note": note.strip()}


def _valid(field: str, value: str) -> str:
    """A value typed by a person, in the form the checks expect."""
    if not value:
        raise HTTPException(400, "Enter a value")
    if field in facts.MONEY:
        amount = facts.money(value)
        if amount is None:
            raise HTTPException(400, "Enter an amount, such as 1,250,000")
        return rules.usd(amount)
    if field == "effective_date":
        try:
            date.fromisoformat(value)
        except ValueError:
            raise HTTPException(400, "Enter the date as YYYY-MM-DD")
    return value


def _saw(s: Submission, key: str) -> str:
    return facts.tiv_saw(s.extraction, s.corrections) if key == "total_insured_value" else facts.saw(s.extraction, key)


def _refresh(s: Submission, by: dict) -> None:
    """Run the checks again and rebuild the list of open items after a correction."""
    docs = [{"id": d.id, "problem": d.problem, "filename": d.filename} for d in s.documents]
    s.flags = rules.after_correction(s.flags, pipeline.items(s.id, s.extraction, s.corrections, docs), by)
    s.checks = _recheck(s)


class Correction(BaseModel):
    value: str = Field("", max_length=1000)
    note: str = Field(min_length=5, max_length=1000)


@app.post("/api/submissions/{id}/facts/{field}")
def correct_fact(id: int, field: str, body: Correction, db=Depends(database), persona: dict = Depends(assistant)):
    """Change any value, whether or not the agents or the rules raised it."""
    if field not in facts.FIELDS:
        raise HTTPException(404, "Value not found")
    s = load(db, id, "needs_check")
    claim(s, persona)
    was, value, by = facts.value(s.extraction, s.corrections, field), _valid(field, body.value.strip()), _person(persona, body.note)
    s.corrections = {**s.corrections, field: {"value": value, "saw": _saw(s, field), **by}}
    _refresh(s, by)
    label = facts.FIELDS[field][0]
    audit.record(db, s.id, persona["name"], persona["title"], "corrected", f"{label}: changed from {was or 'nothing'} to {value}. {by['note']}",
                 {"field": field, "before": was, "after": value, "agent_value": s.extraction["fields"][field]["value"], "note": by["note"]})
    db.commit()
    return view(db, s, persona)


class RowChange(BaseModel):
    index: int | None = Field(None, ge=0)      # none adds a row
    row: dict[str, str] | None = None          # none removes it
    note: str = Field(min_length=5, max_length=1000)
    use_documents: bool = False                # drop every correction to this table


@app.post("/api/submissions/{id}/rows/{kind}")
def correct_row(id: int, kind: str, body: RowChange, db=Depends(database), persona: dict = Depends(assistant)):
    if kind not in facts.ROWS:
        raise HTTPException(404, "Table not found")
    s = load(db, id, "needs_check")
    claim(s, persona)
    name, by = {"locations": "location", "losses": "claim"}[kind], _person(persona, body.note)
    table, corrections = list(facts.rows(s.extraction, s.corrections, kind)), dict(s.corrections)
    before, after = None, None
    if body.use_documents:
        corrections.pop(kind, None)
        done = f"Went back to the {name}s in the documents"
    else:
        if body.index is not None:
            if body.index >= len(table):
                raise HTTPException(409, "This table has changed since you opened it. Refresh and try again.")
            before = table[body.index]
        elif body.row is None or len(table) >= 500:
            raise HTTPException(400, "Enter the details")
        if body.row is not None:
            after = {k: str(body.row.get(k, (before or {}).get(k, ""))).strip()[:300] for k in facts.ROWS[kind]}
            for k in facts.ROW_MONEY & after.keys():
                if after[k] and facts.money(after[k]) is None:
                    raise HTTPException(400, f"Enter an amount for {k.replace('_', ' ')}, such as 1,250,000")
            if kind == "locations" and (not after["city"] or not re.fullmatch(r"[A-Za-z]{2}", after["state"])):
                raise HTTPException(400, "Enter the city and the two-letter state")
            if kind == "locations" and after["year_built"] and not facts.year(after["year_built"]):
                raise HTTPException(400, "Enter the year built as four digits")
            if kind == "losses" and not after["date"]:
                raise HTTPException(400, "Enter the date of the claim")
            evidence = {k: (before or {}).get(k, "") for k in ("doc", "loc", "quote")}
            after = {**after, **evidence, "verified": False, "by": by["by"], "note": by["note"]}
        place = lambda r: ", ".join(p for p in ((r["address"], r["city"]) if kind == "locations" else (r["date"], r["cause"])) if p)
        if before and after:
            table[body.index] = after
            changes = [f"{k.replace('_', ' ')} from {before[k] or 'nothing'} to {after[k] or 'nothing'}" for k in facts.ROWS[kind] if before[k] != after[k]]
            if not changes:
                raise HTTPException(400, "Nothing was changed")
            done = f"Corrected {name} {place(before)}: {', '.join(changes)}"
        elif after:
            table.append(after)
            done = f"Added {name} {place(after)}"
        else:
            table.pop(body.index)
            done = f"Removed {name} {place(before)}"
        corrections[kind] = {"value": f"{len(table)} {name}{'' if len(table) == 1 else 's'}", "rows": table, "saw": facts.saw(s.extraction, kind), **by}
    s.corrections = corrections
    _refresh(s, by)
    audit.record(db, s.id, persona["name"], persona["title"], "corrected", f"{done}. {by['note']}", {"table": kind, "before": before, "after": after, "note": by["note"]})
    db.commit()
    return view(db, s, persona)


class LossRuns(BaseModel):
    years: int = Field(ge=1, le=20)
    note: str = Field(min_length=5, max_length=1000)


@app.post("/api/submissions/{id}/loss-runs")
def confirm_loss_runs(id: int, body: LossRuns, db=Depends(database), persona: dict = Depends(assistant)):
    """A person has read carrier loss runs the agents could not, such as a scan."""
    s = load(db, id, "needs_check")
    claim(s, persona)
    by = _person(persona, body.note)
    s.corrections = {**{k: c for k, c in s.corrections.items() if k != "loss_runs"},
                     "loss_history": {"value": f"{body.years} years seen", "years": str(body.years), "saw": facts.saw(s.extraction, "loss_history"), **by}}
    _refresh(s, by)
    audit.record(db, s.id, persona["name"], persona["title"], "corrected",
                 f"Confirmed carrier loss runs covering {body.years} years. {by['note']}", {"years": body.years, "note": by["note"]})
    db.commit()
    return view(db, s, persona)


@app.post("/api/submissions/{id}/enter")
def enter_by_hand(id: int, db=Depends(database), persona: dict = Depends(assistant)):
    """For files the agents could not prepare: a person fills in the facts, and the same checks apply."""
    s = load(db, id, "manual")
    claim(s, persona)
    s.extraction = s.extraction or facts.blank()
    s.assessment, s.status, s.stage, s.problem = None, "needs_check", "", None
    if s.email and not s.email["sent_at"] and not s.email["covers"]:
        s.email = None
    _refresh(s, _person(persona, "Entered by hand"))
    audit.record(db, s.id, persona["name"], persona["title"], "by_hand", "Started entering the details by hand", {"open_items": s.flags})
    db.commit()
    return view(db, s, persona)


@app.post("/api/submissions/{id}/flags/{flag_id}")
def resolve(id: int, flag_id: str, body: Resolution, db=Depends(database), persona: dict = Depends(assistant)):
    s = load(db, id, "needs_check")
    claim(s, persona)
    flags = [dict(i) for i in s.flags]
    flag = next((i for i in flags if i["id"] == flag_id), None)
    if not flag:
        raise HTTPException(404, "Item not found")
    field, corrections, value = flag["field"], dict(s.corrections), body.value.strip()
    is_fact = field in facts.FIELDS
    if body.action == "reopen":
        flag["state"], flag["resolution"] = "open", None
        corrections.pop(field, None)
        done = f"Reopened {flag['label']}"
    else:
        if body.action == "set":
            if not is_fact:
                raise HTTPException(400, "Enter a value")
            value = _valid(field, value)
        elif is_fact and flag["kind"] == "unverified":
            value = flag["options"][0]["value"]     # a person has compared it with the document
        elif len(body.note.strip()) < 5:
            raise HTTPException(400, "Say briefly why this can go ahead as it is")
        by = _person(persona, body.note)
        if value or (field == "loss_runs" and flag["kind"] == "unverified"):
            corrections[field] = {"value": value or "accepted", **({"saw": _saw(s, field)} if is_fact else {}), **by}
        elif flag_id.startswith("changed:") and field in corrections:      # the earlier correction still stands
            corrections[field] = {**corrections[field], "saw": _saw(s, field)}
        flag["state"] = "resolved"
        flag["resolution"] = {"value": value, **by}
        done = f"{flag['label']}: " + (f"set to {value}" if body.action == "set" else f"confirmed as {value}" if value else f"accepted. {body.note.strip()}")
    s.flags, s.corrections = flags, corrections
    if s.extraction:
        s.checks = _recheck(s)
    audit.record(db, s.id, persona["name"], persona["title"], "item_resolved", done,
                 {"item": flag, "agent_value": s.extraction["fields"][field]["value"] if is_fact and s.extraction else None})
    db.commit()
    return view(db, s, persona)


def _recheck(s: Submission) -> list[dict]:
    """Fixed checks on the facts as they stand, looking again for a duplicate that arrived at the same time."""
    return rules.appetite_checks(s.extraction, s.corrections, (s.assessment or {}).get("business_class")) + [
        pipeline.duplicate_check(s.id, s.extraction, s.corrections)]


class Email(BaseModel):
    subject: str = Field(min_length=3, max_length=300)
    body: str = Field(min_length=10, max_length=8000)


@app.post("/api/submissions/{id}/email/send")
def send_email(id: int, body: Email, db=Depends(database), persona: dict = Depends(auth.require(*WORKABLE))):
    """Stand-in for sending: the email is stored and shown, not delivered."""
    s = load(db, id)
    if not sendable(s, persona):
        raise HTTPException(409, "There is no email for you to send here")
    if s.status in WORKABLE["assistant"]:
        claim(s, persona)
    drafted = s.email
    edited = (body.subject, body.body) != (drafted["subject"], drafted["body"])
    s.email = {**drafted, "subject": body.subject, "body": body.body, "sent_by": persona["name"], "sent_at": now().isoformat() + "Z"}
    s.flags = [{**i, "state": "asked"} if i["state"] == "open" and i["id"] in drafted["covers"] else i for i in s.flags]
    s.sent = (s.sent or []) + [s.email]
    s.first_response_at = s.first_response_at or now()
    if s.status == "manual":
        s.status = "awaiting_broker"
    audit.record(db, s.id, persona["name"], persona["title"], "email_sent",
                 {"reply": "Sent the decision to ", "reminder": "Sent a reminder to "}.get(drafted.get("kind"), "Sent questions to ") + drafted["to"] + (" after editing the draft" if edited else ""), {"draft": drafted, "sent": s.email})
    db.commit()
    return view(db, s, persona)


@app.post("/api/submissions/{id}/email/reminder")
def reminder(id: int, db=Depends(database), persona: dict = Depends(assistant)):
    s = load(db, id, "awaiting_broker")
    asked = [i for i in s.flags if i["state"] == "asked"]
    listed = "\n".join(f"{n}. {i['label']}" for n, i in enumerate(asked, 1))
    s.sent = s.sent or ([s.email] if last_sent(s) else [])
    s.email = draft(s, "reminder", "Hello,\n\nWe are still waiting to hear from you about this submission."
                    + (f" We need:\n\n{listed}" if listed else "") + "\n\nPlease tell us if the business has been placed elsewhere.")
    audit.record(db, s.id, persona["name"], persona["title"], "reminder_drafted",
                 f"Drafted a reminder to {s.sender}", {"covers": [i["id"] for i in asked]})
    db.commit()
    return view(db, s, persona)


@app.post("/api/submissions/{id}/email/redraft")
def redraft(id: int, db=Depends(database), persona: dict = Depends(assistant)):
    s = load(db, id, "needs_check")
    claim(s, persona)
    if (s.email or {}).get("sent_at"):
        raise HTTPException(409, "This email has already been sent")
    s.stage = "Drafting questions for the broker"
    worker.enqueue(db, s.id, "email")
    db.commit()
    return view(db, s, persona)


REPLIES = {
    "quote": "Hello,\n\nThank you for sending us this business. We would like to offer a quotation, and our terms will follow "
             "separately.\n\nPlease tell us if anything in the submission changes in the meantime.",
    "decline": "Hello,\n\nThank you for sending us this business. We have reviewed the submission and are not able to offer terms "
               "on this occasion.\n\nWe are telling you now so you can look elsewhere without delay.",
}


def draft(s: Submission, kind: str, body: str, covers=()) -> dict:
    return {"to": s.sender, "subject": f"Re: {s.subject}"[:300], "body": body + "\n\nUnderwriting team, Tarnfield Commercial Insurance",
            "covers": list(covers), "sent_at": None, "kind": kind}


def _policy_entry(db, s: Submission, status: str) -> None:
    """Create or update the entry in the policy system stand-in, so nobody keys it twice."""
    entry = db.scalars(select(PolicyRecord).where(PolicyRecord.submission_id == s.id)).first()
    if not entry:
        entry = PolicyRecord(ref=f"TC-{now().year}-{90000 + s.id}", submission_id=s.id, insured_name="", status="")
        db.add(entry)
    v = lambda f: facts.value(s.extraction, s.corrections, f) if s.extraction else ""
    entry.insured_name, entry.broker, entry.status = v("insured_name") or s.subject, v("broker_company"), status
    entry.detail = {f: v(f) for f in facts.FIELDS}
    s.policy_ref = entry.ref


@app.post("/api/submissions/{id}/handoff")
def handoff(id: int, db=Depends(database), persona: dict = Depends(assistant)):
    s = load(db, id, "needs_check")
    claim(s, persona)
    if s.stage:
        raise HTTPException(409, "Wait for the email draft to finish")
    left = [i["label"] for i in s.flags if i["state"] == "open"]
    if left:
        raise HTTPException(409, f"Still open: {', '.join(left)}")
    _policy_entry(db, s, "Submission open")
    before, s.checks = s.checks, _recheck(s)
    duplicate = lambda checks: next((c["status"] for c in checks if c["id"] == "duplicate"), None)
    again = not s.assessment or duplicate(before) != duplicate(s.checks) or facts.material(s.corrections) != s.assessment["based_on"]
    if again:
        s.status, s.stage = "processing", "Checking appetite and risk"
        worker.enqueue(db, s.id, "analyse")
    else:
        s.status = "awaiting_broker" if any(i["state"] == "asked" for i in s.flags) else "ready"
    audit.record(db, s.id, persona["name"], persona["title"], "handoff",
                 f"Checked, entered in the policy system as {s.policy_ref} and passed to underwriting"
                 + (". The analyst agent looks at the facts first" if again else ""),
                 {"policy_ref": s.policy_ref, "corrections": s.corrections})
    db.commit()
    return view(db, s, persona)


# ---------- Decision ----------

class Decision(BaseModel):
    decision: str = Field(pattern="^(quote|decline|refer)$")
    reason: str = Field(max_length=4000)


@app.post("/api/submissions/{id}/decision")
def decide(id: int, body: Decision, db=Depends(database), persona: dict = Depends(auth.require("underwriter", "senior"))):
    s = load(db, id, *DECIDABLE[persona["role"]])
    claim(s, persona)
    reason = body.reason.strip()
    if len(reason) < 15:
        raise HTTPException(400, "Give a reason that someone else could follow later")
    if body.decision == "refer" and persona["role"] == "senior":
        raise HTTPException(403, "You hold the highest authority here, so please quote or decline")
    if s.extraction and (checks := _recheck(s)) != s.checks:
        s.checks = checks
        if any(c["id"] == "duplicate" and c["status"] == "refer" for c in checks):
            audit.record(db, s.id, *pipeline.SYSTEM, "rechecked", "Found that another broker had already sent this business", {"checks": checks})
            db.commit()
            raise HTTPException(409, "Another broker has already sent this business. Look at the duplicate check before you decide.")
    if body.decision == "quote" and (blocked := quote_block(s, persona)):
        raise HTTPException(403, blocked)
    recommended = (s.assessment or {}).get("recommendation")
    # Referring a file the agents wanted referred, or a senior deciding a referred file,
    # has followed the suggestion rather than gone against it.
    followed = recommended == "refer" and (body.decision == "refer" or s.status == "referred")
    differs = bool(recommended) and recommended != body.decision and not followed
    s.decision = {"decision": body.decision, "differs": differs, "reason": reason, "by": persona["name"], "title": persona["title"],
                  "at": now().isoformat() + "Z", "recommendation": recommended,
                  "referred_from": s.decision if s.status == "referred" else None}
    s.status = "referred" if body.decision == "refer" else "decided"
    s.sent_back = None
    s.sent = s.sent or ([s.email] if last_sent(s) else [])
    if s.status == "decided":       # the broker still has to be told, by a person
        s.email = draft(s, "reply", REPLIES[body.decision])
    _policy_entry(db, s, {"quote": "Approved to quote", "decline": "Declined", "refer": "Referred"}[body.decision])
    audit.record(db, s.id, persona["name"], persona["title"], "decision",
                 f"{ {'quote': 'Decided to quote', 'decline': 'Declined', 'refer': 'Referred to a senior underwriter'}[body.decision]}. {reason}",
                 {"decision": s.decision, "differs_from_recommendation": differs, "authority": persona["authority"],
                  "snapshot": record.snapshot(s)})
    db.commit()
    return view(db, s, persona)


class Questions(BaseModel):
    questions: list[str] = Field(min_length=1, max_length=6)


@app.post("/api/submissions/{id}/ask")
def ask(id: int, body: Questions, db=Depends(database), persona: dict = Depends(auth.require("underwriter", "senior"))):
    """The underwriter needs something first. The assistants get an email to the broker to check and send."""
    s = load(db, id, "ready", "awaiting_broker")
    claim(s, persona)
    questions = [q.strip()[:500] for q in body.questions if len(q.strip()) >= 5]
    if not questions or not s.extraction:
        raise HTTPException(400, "Write a question for the broker")
    n = sum(i["kind"] == "question" for i in s.flags)
    s.flags = s.flags + [{"id": f"question:{n + k}", "kind": "question", "field": None, "label": q, "detail": f"{persona['name']} asked for this",
                          "options": [], "state": "open", "resolution": None} for k, q in enumerate(questions, 1)]
    s.sent = s.sent or ([s.email] if last_sent(s) else [])
    s.owner = s.email = s.sent_back = None
    s.status, s.stage = "needs_check", "Drafting questions for the broker"
    worker.enqueue(db, s.id, "email")
    audit.record(db, s.id, persona["name"], persona["title"], "asked",
                 f"Asked for more before deciding: {'; '.join(questions)}", {"questions": questions})
    db.commit()
    return view(db, s, persona)


class Because(BaseModel):
    reason: str = Field(max_length=4000)


def _send_back(db, s: Submission, persona: dict, kind: str, reason: str, done: str) -> dict:
    if len(reason.strip()) < 15:
        raise HTTPException(400, "Give a reason that someone else could follow later")
    s.sent_back = {"kind": kind, **_person(persona, reason)}
    audit.record(db, s.id, persona["name"], persona["title"], kind, f"{done}. {reason.strip()}", {"decision_before": s.decision, "reason": reason.strip()})
    s.sent = s.sent or ([s.email] if last_sent(s) else [])
    s.status, s.decision, s.owner = "ready", None, None
    if (s.email or {}).get("kind") == "reply":
        s.email = None
    _policy_entry(db, s, "Submission open")
    db.commit()
    return view(db, s, persona)


@app.post("/api/submissions/{id}/return")
def return_referral(id: int, body: Because, db=Depends(database), persona: dict = Depends(auth.require("senior"))):
    s = load(db, id, "referred")
    claim(s, persona)
    return _send_back(db, s, persona, "returned", body.reason, f"Returned to {s.decision['by']}")


@app.post("/api/submissions/{id}/reopen")
def reopen(id: int, body: Because, db=Depends(database), persona: dict = Depends(auth.require("underwriter", "senior"))):
    s = load(db, id, "decided")
    if not can_reopen(s, persona):
        raise HTTPException(403, "Only the person who decided this, or a senior underwriter, can reopen it")
    return _send_back(db, s, persona, "reopened", body.reason, "Reopened")


# ---------- Record ----------

@app.get("/api/submissions/{id}/record")
def get_record(id: int, db=Depends(database), _: dict = Depends(auth.user)):
    return record.build(db, load(db, id))


@app.get("/api/submissions/{id}/record.{kind}")
def export(id: int, kind: str, db=Depends(database), persona: dict = Depends(auth.user)):
    if kind not in ("pdf", "json"):
        raise HTTPException(404, "Not found")
    s = load(db, id)
    audit.record(db, s.id, persona["name"], persona["title"], "exported", f"Exported the record as {kind.upper()}")
    data = record.build(db, s)
    content = record.pdf(data) if kind == "pdf" else record.json.dumps(data, indent=2).encode()
    db.commit()
    return Response(content, media_type=f"application/{kind}",
                    headers={"Content-Disposition": f'attachment; filename="submission-{id}-record.{kind}"'})


@app.get("/health")
def health(db=Depends(database)):
    db.execute(text("SELECT 1"))
    if not worker.healthy():
        raise HTTPException(503, "The agent worker has stopped")
    return {"ok": True}


@app.get("/{path:path}", include_in_schema=False)
def frontend(path: str):
    if path.startswith("api/"):
        raise HTTPException(404, "Not found")
    root = config.FRONTEND_DIR.resolve()
    target = (root / path).resolve()
    if path and target.is_file() and target.is_relative_to(root):
        return FileResponse(target)
    index = root / "index.html"
    if not index.exists():
        raise HTTPException(404, "The frontend has not been built")
    return FileResponse(index, headers={"Cache-Control": "no-cache"})
