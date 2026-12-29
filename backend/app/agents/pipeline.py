"""How a submission is prepared: read, prove, check, analyse, draft. No step here makes a decision."""
import json

from .. import audit, facts, rules
from ..models import Document, Session, Submission
from . import lyzr_client, verify
from .definitions import AGENTS
from .tools import AnalystTools, clearance

SYSTEM = ("Tarnfield desk", "system")


def _stage(submission_id: int, stage: str) -> None:
    with Session() as db:
        db.get(Submission, submission_id).stage = stage
        db.commit()


def _log_run(submission_id: int, run: dict, summary: str) -> None:
    with Session() as db:
        audit.record(db, submission_id, f"{AGENTS[run['agent']]['title']} agent", "agent", "agent_run", summary, run)
        db.commit()


def _load(submission_id: int):
    with Session() as db:
        s = db.get(Submission, submission_id)
        docs = [{"id": d.id, "key": f"D{n}", "filename": d.filename, "segments": d.segments, "problem": d.problem}
                for n, d in enumerate(s.documents, 1)]
        return s, docs


def prepare(submission_id: int) -> None:
    """The full run for a new or updated submission."""
    s, docs = _load(submission_id)
    readable = [d for d in docs if any(seg["text"].strip() for seg in d["segments"])]
    # A covering note alone is not enough to work from.
    if not [d for d in readable if not d["filename"].lower().endswith(".txt")]:
        to_manual(submission_id, "None of the attached files could be read. A person needs to open them, or ask the broker for readable copies.")
        return

    _stage(submission_id, "Reading the documents")
    parts = [f"Submission email subject: {s.subject}\nFrom: {s.sender}"]
    for d in readable:
        body = "\n".join(f"[{seg['loc']}] {seg['text']}" for seg in d["segments"])
        parts.append(f"=== {d['key']}: {d['filename']} ===\n{body}\n=== end of {d['key']} ===")
    reading, run = lyzr_client.run("reader", "\n\n".join(parts), submission_id)

    x = verify.check(verify.Reading(**reading), {d["key"]: d["segments"] for d in readable})
    found = [f for f in x["fields"].values() if f["value"]]
    proven = sum(f["verified"] for f in found)
    _log_run(submission_id, run, f"Read {len(readable)} documents. {proven} of {len(found)} values matched to their source")
    with Session() as db:
        row = db.get(Submission, submission_id)
        row.extraction = x
        row.flags = rules.carry_over(row.flags, items(submission_id, x, row.corrections, docs))
        db.commit()
    analyse(submission_id)
    draft_email(submission_id)

    with Session() as db:
        row = db.get(Submission, submission_id)
        fast = any(c["status"] == "decline" for c in row.checks)
        row.status, row.stage, row.problem = ("ready" if fast else "needs_check"), "", None
        n = sum(i["state"] == "open" for i in row.flags)
        audit.record(db, submission_id, *SYSTEM, "prepared",
                     "Outside a firm appetite limit, so sent straight to an underwriter" if fast else
                     f"Prepared for an assistant with {n} open item{'' if n == 1 else 's'}",
                     {"checks": row.checks, "open_items": row.flags})
        db.commit()


def items(submission_id: int, x: dict, corrections: dict, docs: list[dict]) -> list[dict]:
    """Everything an assistant has to settle, including a file this broker already sent."""
    out = rules.open_items(x, corrections, docs)
    broker = facts.value(x, corrections, "broker_company").strip().lower()
    again = [e for e in clearance(submission_id, facts.value(x, corrections, "insured_name"))["earlier_submissions"]
             if broker and e["broker"].strip().lower() == broker]
    if again:
        out.append({"id": "resend", "kind": "warning", "field": None, "label": "Already received from this broker",
                    "detail": f"Submission {again[-1]['submission']}, received {again[-1]['received']}, is for the same business from the same broker",
                    "options": [], "state": "open", "resolution": None})
    return out


def analyse(submission_id: int) -> None:
    _stage(submission_id, "Checking appetite and risk")
    s, _ = _load(submission_id)
    x, corrections = s.extraction, s.corrections
    values = {f: {"value": facts.value(x, corrections, f),
                  "status": "corrected by a person" if f in corrections else
                  "matched to source" if x["fields"][f]["verified"] else "not proven"}
              for f in facts.FIELDS}
    case = {
        "facts": values,
        "insured_value_used": facts.tiv(x, corrections),
        "locations": [{k: v for k, v in l.items() if k not in ("doc", "loc", "quote", "note")} for l in facts.rows(x, corrections, "locations")],
        "loss_history": facts.history(x, corrections)["status"], "claims": len(facts.rows(x, corrections, "losses")),
        "documents": x["documents"],
        "open_items": [{"item": i["label"], "detail": i["detail"]} for i in s.flags if i["state"] != "resolved"],
        "human_notes": [i["resolution"] for i in s.flags if i["state"] == "resolved"],
        "fixed_checks": rules.appetite_checks(x, corrections),
    }
    tools = AnalystTools(submission_id, x, corrections)
    a, run = lyzr_client.run("analyst", "Prepare this submission.\n" + json.dumps(case, indent=1), submission_id, tools)

    checks = rules.appetite_checks(x, corrections, a["business_class"]) + [duplicate_check(submission_id, x, corrections)]
    recommendation, forced_by = rules.guarded_recommendation(a["recommendation"], checks)
    sections = {sec["id"] for sec in rules.GUIDE["sections"]}
    used = {c["tool"] for c in tools.log}
    for reason in a["reasons_for"] + a["concerns"]:
        kind, _, ref = reason["basis"].partition(":")
        reason["basis_ok"] = ((kind == "guide" and ref in sections) or (kind == "tool" and ref in used)
                              or (kind == "fact" and ref.split(".")[0].split("[")[0] in {*facts.FIELDS, "location", "locations", "loss", "losses", "loss_history", "claims", "insured_value_used", "documents"}))
    a |= {"agent_recommendation": a["recommendation"], "recommendation": recommendation, "forced_by": forced_by,
          "guide_version": rules.GUIDE["version"], "run_id": run["run_id"],
          "based_on": facts.material(corrections),
          "looked_up": [{"tool": c["tool"], "args": c["args"], "result": c["result"]} for c in tools.log]}
    note = f"Suggested {a['agent_recommendation']} after {len(tools.log)} lookups"
    if forced_by:
        note += f". Appetite rules changed this to {recommendation}"
    _log_run(submission_id, run, note)
    with Session() as db:
        row = db.get(Submission, submission_id)
        row.assessment, row.checks = a, checks
        db.commit()


def duplicate_check(submission_id: int, x: dict, corrections: dict) -> dict:
    """Done in code as well as by the analyst, because missing a duplicate is costly."""
    broker = facts.value(x, corrections, "broker_company").strip().lower()
    others = [e for e in clearance(submission_id, facts.value(x, corrections, "insured_name"))["earlier_submissions"]
              if e["broker"].strip().lower() != broker]
    if others:
        e = others[0]
        return {"id": "duplicate", "label": "Duplicate", "status": "refer", "section": "7.1",
                "detail": f"{e['broker'] or 'Another broker'} already sent this business (submission {e['submission']})"}
    return {"id": "duplicate", "label": "Duplicate", "status": "pass", "section": "7.1", "detail": "No other broker has sent this business"}


def draft_email(submission_id: int) -> None:
    """Draft a request for whatever is still open. Skipped for clear appetite failures."""
    s, _ = _load(submission_id)
    items = [i for i in s.flags if i["state"] != "resolved" and i["kind"] in ("missing", "conflict", "unreadable", "question")]
    asked = any(i["kind"] == "question" for i in items)
    if not items or (any(c["status"] == "decline" for c in s.checks) and not asked):
        with Session() as db:
            row = db.get(Submission, submission_id)
            if not (row.email or {}).get("sent_at"):
                row.email = None
                db.commit()
        return
    _stage(submission_id, "Drafting questions for the broker")
    x = s.extraction
    request = {"insured": facts.value(x, s.corrections, "insured_name"),
               "broker_contact": facts.value(x, s.corrections, "broker_contact"),
               "items": [{"item": i["label"], "detail": "" if i["kind"] == "question" else i["detail"], "figures": i["options"]} for i in items]}
    try:
        email, run = lyzr_client.run("correspondent", json.dumps(request, indent=1), submission_id)
        _log_run(submission_id, run, f"Drafted an email to the broker covering {len(items)} item{'' if len(items) == 1 else 's'}")
    except lyzr_client.AgentsUnavailable:
        # The reading and analysis still stand, so give the assistant a plain list to edit instead.
        listed = "\n".join(f"{n}. {i['label']}" + ("" if i["kind"] == "question" else f": {i['detail']}") for n, i in enumerate(items, 1))
        email = {"subject": f"Re: {s.subject}", "not_drafted": True,
                 "body": f"Hello,\n\nTo complete this submission we need the following:\n\n{listed}\n\nUnderwriting team, Tarnfield Commercial Insurance"}
        with Session() as db:
            audit.record(db, submission_id, *SYSTEM, "email_fallback", "The email agent was unavailable, so a plain list was used instead")
            db.commit()
    with Session() as db:
        row = db.get(Submission, submission_id)
        if not (row.email or {}).get("sent_at"):        # never replace one that has gone
            row.email = {"to": s.sender, **email, "covers": [i["id"] for i in items], "sent_at": None}
            db.commit()


def to_manual(submission_id: int, problem: str) -> None:
    with Session() as db:
        row = db.get(Submission, submission_id)
        row.status, row.stage, row.problem = "manual", "", problem
        if not row.email:
            row.email = {"to": row.sender, "subject": f"Re: {row.subject}", "covers": [], "sent_at": None,
                         "body": "Hello,\n\nThank you for your submission. We could not read the attached files. "
                                 "Please could you send them again as text PDFs or spreadsheets, rather than scans or photos?"
                                 "\n\nUnderwriting team, Tarnfield Commercial Insurance"}
        audit.record(db, submission_id, *SYSTEM, "manual", f"Passed to a person: {problem}")
        db.commit()


def without_analyst(submission_id: int, problem: str) -> None:
    """An assistant has already passed this on, so it still reaches an underwriter, with no suggestion."""
    with Session() as db:
        row = db.get(Submission, submission_id)
        row.assessment = None
        row.checks = rules.appetite_checks(row.extraction, row.corrections) + [
            duplicate_check(submission_id, row.extraction, row.corrections)]
        row.status = "awaiting_broker" if any(i["state"] == "asked" for i in row.flags) else "ready"
        row.stage, row.problem = "", problem
        audit.record(db, submission_id, *SYSTEM, "no_analysis",
                     f"Passed to an underwriter without a suggestion: {problem}", {"checks": row.checks, "open_items": row.flags})
        db.commit()


def finish_reanalysis(submission_id: int) -> None:
    with Session() as db:
        row = db.get(Submission, submission_id)
        row.status = "awaiting_broker" if any(i["state"] == "asked" for i in row.flags) else "ready"
        row.stage, row.problem = "", None
        audit.record(db, submission_id, *SYSTEM, "prepared", "Reassessed using the assistant's corrections",
                     {"checks": row.checks, "open_items": row.flags})
        db.commit()
