"""The web API. Agents prepare; every state change below is made by a named person."""
import re
import time
from contextlib import asynccontextmanager
from datetime import date

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, text

from . import audit, auth, config, documents, facts, inbox, record, rules, worker
from .agents import lyzr_client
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


def why(s: Submission) -> str:
    n = sum(i["state"] == "open" for i in s.flags)
    if s.status == "processing":
        return s.stage
    if s.status == "manual":
        return "Agents could not prepare this"
    if s.status == "needs_check":
        return f"{n} item{'' if n == 1 else 's'} to settle" if n else "Nothing missing, confirm and pass on"
    if s.status == "awaiting_broker":
        return "Waiting on broker, can be decided early"
    if s.status == "ready":
        return "Outside appetite, quick decision" if any(c["status"] == "decline" for c in s.checks) else "Ready for a decision"
    if s.status == "referred":
        return f"Referred by {s.decision['by']}"
    return f"{ {'quote': 'Quoted', 'decline': 'Declined'}[s.decision['decision']]} by {s.decision['by']}"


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
            "policy_ref": s.policy_ref, "owner": holder(s),
            "yours": s.status in TURN[persona["role"]]}


@app.get("/api/queue")
def queue(db=Depends(database), persona: dict = Depends(auth.user)):
    rows = db.scalars(select(Submission).order_by(Submission.received_at, Submission.id)).all()
    return {"items": [summary(s, persona) for s in rows], "more_samples": inbox.next_sample(db) is not None,
            "agents_ready": bool(config.LYZR_API_KEY), "runs_left": lyzr_client.runs_left()}


def view(db, s: Submission, persona: dict) -> dict:
    x, role = s.extraction, persona["role"]
    fields = []
    for field, (label, required) in facts.FIELDS.items() if x else ():
        f, c = x["fields"][field], s.corrections.get(field)
        fields.append({"field": field, "label": label, "required": required, **f, "agent_value": f["value"],
                       "value": c["value"] if c else f["value"], "correction": c})
    sample = next((m for m in inbox.manifest() if m["key"] == s.sample_key), None)
    names = {d.filename for d in s.documents}
    held = holder(s)
    free = not held or held["id"] == persona["id"]
    can_work = free and role == "assistant" and s.status in ("needs_check", "manual")
    can_decide = free and s.status in DECIDABLE.get(role, ())
    can_add = role == "assistant" and (s.status == "awaiting_broker" or can_work)
    return {
        **summary(s, persona), "stage": s.stage, "problem": s.problem, "fields": fields,
        "locations": x["locations"] if x else [], "losses": x["losses"] if x else [],
        "loss_history": x["loss_history"] if x else None, "loss_summary": facts.losses(x, s.corrections) if x else None,
        "flags": s.flags, "checks": s.checks, "assessment": s.assessment, "email": s.email, "decision": s.decision,
        "documents": [{"id": d.id, "key": f"D{n}", "filename": d.filename, "kind": d.kind, "segments": d.segments,
                       "problem": d.problem} for n, d in enumerate(s.documents, 1)],
        "can": {"work": can_work, "decide": can_decide,
                "take": s.status in WORKABLE.get(role, ()), "add_documents": can_add,
                "sample_reply": bool(can_add and sample and sample.get("reply") and s.email and s.email.get("sent_at")
                                     and not names & set(sample["reply"])),
                "refer": can_decide and role == "underwriter",
                "quote_block": quote_block(s, persona) if can_decide else None},
    }


def quote_block(s: Submission, persona: dict) -> str | None:
    runs = next((i for i in s.flags if i["id"] == "loss_runs"), None)
    if runs and runs["state"] != "resolved":
        return "Carrier loss runs are still outstanding. The guide requires them before a quote (4.2)"
    # An assistant can note why loss runs are missing, but only a senior underwriter can quote without them.
    if runs and runs["kind"] == "missing" and persona["role"] != "senior":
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
    # Only PDFs open in the browser. Everything else downloads, so an upload can never run as a page.
    safe = re.sub(r'[^\w. -]', "_", d.filename, flags=re.ASCII)
    return Response(d.content, media_type="application/pdf" if d.kind == "pdf" else "application/octet-stream",
                    headers={"Content-Disposition": f'{"inline" if d.kind == "pdf" else "attachment"}; filename="{safe}"'})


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


@app.post("/api/inbox/next")
def next_sample(db=Depends(database), _: dict = Depends(auth.user)):
    sample = inbox.next_sample(db)
    if not sample:
        raise HTTPException(404, "All sample submissions have arrived. You can still upload your own.")
    s = inbox.receive_sample(db, sample)
    db.commit()
    return {"id": s.id}


assistant = auth.require("assistant")


def _reprocess(db, s: Submission, files, persona) -> dict:
    if s.status == "awaiting_broker":     # a broker reply brings it back to assistants, whoever had it
        s.owner = None
    else:
        claim(s, persona)
    added = inbox.add_documents(db, s, files)
    # A question to the broker is open again until the new files answer it.
    s.flags = [{**i, "state": "open"} if i["state"] == "asked" else i for i in s.flags]
    s.status, s.stage, s.problem, s.email = "processing", "Waiting to start", None, None
    audit.record(db, s.id, persona["name"], persona["title"], "documents_added",
                 f"Added {len(added)} file{'' if len(added) == 1 else 's'} from the broker", {"documents": added})
    worker.enqueue(db, s.id)
    db.commit()
    return {"ok": True}


@app.post("/api/submissions/{id}/documents")
def more_documents(id: int, files: list[UploadFile] = File(...), db=Depends(database), persona: dict = Depends(assistant)):
    attached = _uploads(files)
    return _reprocess(db, load(db, id, "needs_check", "manual", "awaiting_broker"), attached, persona)


@app.post("/api/submissions/{id}/sample-reply")
def sample_reply(id: int, db=Depends(database), persona: dict = Depends(assistant)):
    s = load(db, id, "needs_check", "manual", "awaiting_broker")
    sample = next((m for m in inbox.manifest() if m["key"] == s.sample_key and m.get("reply")), None)
    if not sample or {d.filename for d in s.documents} & set(sample["reply"]):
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
            if not is_fact or not value:
                raise HTTPException(400, "Enter a value")
            if field in facts.MONEY:
                amount = facts.money(value)
                if amount is None:
                    raise HTTPException(400, "Enter an amount, such as 1,250,000")
                value = rules.usd(amount)
            if field == "effective_date":
                try:
                    date.fromisoformat(value)
                except ValueError:
                    raise HTTPException(400, "Enter the date as YYYY-MM-DD")
        elif is_fact and flag["kind"] == "unverified":
            value = flag["options"][0]["value"]     # a person has compared it with the document
        elif len(body.note.strip()) < 5:
            raise HTTPException(400, "Say briefly why this can go ahead as it is")
        by = {"by": persona["name"], "at": now().isoformat() + "Z", "note": body.note.strip()}
        if value or (field == "loss_runs" and flag["kind"] == "unverified"):
            corrections[field] = {"value": value or "accepted", **by}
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
    kept = [c for c in s.checks if c["id"] == "duplicate"]
    return rules.appetite_checks(s.extraction, s.corrections, (s.assessment or {}).get("business_class")) + kept


class Email(BaseModel):
    subject: str = Field(min_length=3, max_length=300)
    body: str = Field(min_length=10, max_length=8000)


@app.post("/api/submissions/{id}/email/send")
def send_email(id: int, body: Email, db=Depends(database), persona: dict = Depends(assistant)):
    """Stand-in for sending: the email is stored and shown, not delivered."""
    s = load(db, id, "needs_check", "manual")
    claim(s, persona)
    if not s.email or s.email.get("sent_at"):
        raise HTTPException(409, "There is no unsent email")
    drafted = s.email
    edited = (body.subject, body.body) != (drafted["subject"], drafted["body"])
    s.email = {**drafted, "subject": body.subject, "body": body.body, "sent_by": persona["name"], "sent_at": now().isoformat() + "Z"}
    s.flags = [{**i, "state": "asked"} if i["state"] == "open" and i["id"] in drafted["covers"] else i for i in s.flags]
    s.first_response_at = s.first_response_at or now()
    if s.status == "manual":
        s.status = "awaiting_broker"
    audit.record(db, s.id, persona["name"], persona["title"], "email_sent",
                 f"Sent questions to {drafted['to']}" + (" after editing the draft" if edited else ""), {"draft": drafted, "sent": s.email})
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
    material = {k: c["value"] for k, c in s.corrections.items() if k in facts.MATERIAL}
    again = material != s.assessment["based_on"]
    if again:
        s.status, s.stage = "processing", "Checking appetite and risk"
        worker.enqueue(db, s.id, "analyse")
    else:
        s.status = "awaiting_broker" if any(i["state"] == "asked" for i in s.flags) else "ready"
    audit.record(db, s.id, persona["name"], persona["title"], "handoff",
                 f"Checked, entered in the policy system as {s.policy_ref} and passed to underwriting"
                 + (". Corrections changed the facts, so the analyst agent looks again first" if again else ""),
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
    if body.decision == "quote" and (blocked := quote_block(s, persona)):
        raise HTTPException(403, blocked)
    recommended = (s.assessment or {}).get("recommendation")
    # A senior deciding a file the agents wanted referred has followed the suggestion, not gone against it.
    followed = recommended == "refer" and s.status == "referred"
    differs = bool(recommended) and recommended != body.decision and not followed
    s.decision = {"decision": body.decision, "differs": differs, "reason": reason, "by": persona["name"], "title": persona["title"],
                  "at": now().isoformat() + "Z", "recommendation": recommended,
                  "referred_from": s.decision if s.status == "referred" else None}
    s.status = "referred" if body.decision == "refer" else "decided"
    if s.status == "decided":
        s.first_response_at = s.first_response_at or now()
    _policy_entry(db, s, {"quote": "Approved to quote", "decline": "Declined", "refer": "Referred"}[body.decision])
    audit.record(db, s.id, persona["name"], persona["title"], "decision",
                 f"{ {'quote': 'Decided to quote', 'decline': 'Declined', 'refer': 'Referred to a senior underwriter'}[body.decision]}. {reason}",
                 {"decision": s.decision, "differs_from_recommendation": differs, "authority": persona["authority"],
                  "snapshot": record.snapshot(s)})
    db.commit()
    return view(db, s, persona)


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
