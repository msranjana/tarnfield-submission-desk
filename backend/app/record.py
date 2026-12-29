"""The full record of one submission, as JSON and as a PDF for audit and regulators."""
import hashlib
import io
import json
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import select

from . import audit, facts
from .agents.definitions import digest_of
from .models import AgentVersion, Submission


def current_decision(chain) -> dict | None:
    """The decision that stands, read from the protected entries rather than from the submission."""
    decision = None
    for e in chain:
        if e.type == "decision":
            decision = e.data["decision"]
        elif e.type in ("returned", "reopened", "documents_added"):
            decision = None
    return decision


def check(s: Submission, chain) -> dict:
    """The chain of entries, plus what sits outside it: the stored files and the decision on the submission."""
    received = [d["sha256"] for e in chain if e.type in ("received", "documents_added") for d in e.data["documents"]]
    altered = [d.filename for d, was in zip(s.documents, received) if hashlib.sha256(d.content).hexdigest() != was]
    if len(received) != len(s.documents):
        altered.append(f"{len(received)} files were received and {len(s.documents)} are stored")
    result, same = audit.verify(chain), current_decision(chain) == s.decision
    return {**result, "intact": result["intact"] and not altered and same, "documents": len(received),
            "altered_documents": altered, "decision_matches": same}


def build(db, s: Submission) -> dict:
    chain = audit.events(db, s.id)
    used = {e.data.get("definition_sha256") for e in chain if e.type == "agent_run"}
    versions = db.scalars(select(AgentVersion).where(AgentVersion.digest.in_(used))) if used else []
    return {
        "submission": {"id": s.id, "subject": s.subject, "sender": s.sender, "received_at": s.received_at.isoformat(),
                       "status": s.status, "policy_ref": s.policy_ref,
                       "insured": facts.value(s.extraction, s.corrections, "insured_name") if s.extraction else ""},
        "decision": current_decision(chain),
        "integrity": check(s, chain),
        "documents": [{"filename": d.filename, "sha256": d.sha256, "problem": d.problem} for d in s.documents],
        "agent_definitions": [{"name": v.name, "sha256": v.digest, "unaltered": digest_of(v.definition) == v.digest,
                               "lyzr_agent_id": v.lyzr_agent_id, "definition": v.definition} for v in versions],
        "events": [{**audit._body(e), "hash": e.hash} for e in chain],
    }


def failure(check: dict) -> str:
    if check.get("broken_at"):
        return f"entry {check['broken_at']} does not match its fingerprint"
    if check["altered_documents"]:
        return "stored files differ from those received: " + ", ".join(check["altered_documents"])
    return "the decision on the submission differs from the one recorded"


def pdf(record: dict) -> bytes:
    base = getSampleStyleSheet()
    body = ParagraphStyle("b", parent=base["BodyText"], fontSize=9, leading=12)
    small = ParagraphStyle("s", parent=body, fontSize=7.5, leading=10, textColor=colors.HexColor("#555555"))
    h1 = ParagraphStyle("h1", parent=base["Heading1"], fontSize=16)
    h2 = ParagraphStyle("h2", parent=base["Heading2"], fontSize=11, spaceBefore=12)
    P = lambda text, style=body: Paragraph(escape(str(text)), style)

    def table(rows, widths):
        t = Table(rows, colWidths=widths, repeatRows=0)
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#CCCCCC")),
                               ("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 4)]))
        return t

    s, d = record["submission"], record["decision"]
    ok = record["integrity"]
    out = [P(f"Submission {s['id']}: {s['insured'] or s['subject']}", h1),
           P(f"Received {s['received_at'][:16].replace('T', ' ')} UTC from {s['sender']}. Policy system reference: {s['policy_ref'] or 'none'}."),
           P(f"Record check: {ok['entries']} entries and {ok['documents']} stored files match their fingerprints. Last hash {ok['last_hash']}" if ok["intact"]
             else f"RECORD CHECK FAILED: {failure(ok)}", small),
           P("Decision", h2)]
    if d:
        rec = d.get("recommendation")
        out += [P(f"{d['decision'].capitalize()} by {d['by']} ({d['title']}) on {d['at'][:16].replace('T', ' ')} UTC."),
                P(f"Reason: {d['reason']}"),
                *([P(f"Referred by {d['referred_from']['by']}: {d['referred_from']['reason']}")] if d.get("referred_from") else []),
                P(f"Recommendation at the time: {rec or 'none'}." + (" The decision differs from it." if d.get("differs", bool(rec) and rec != d["decision"]) else ""))]
    else:
        out.append(P("No decision yet."))

    snapshots = [e for e in record["events"] if e["type"] == "decision"]
    if snapshots:
        snap = snapshots[-1]["data"]["snapshot"]
        out.append(P("Information used" if d else "Information used at the last decision, before this was sent back", h2))
        rows = []
        for f in snap["facts"]:
            source = f"Set by {f['corrected_by']}. Agent read: {f['agent_value'] or 'nothing'}. {f.get('note') or ''}" if f["corrected_by"] else f"{f['source']} ({'matched' if f['verified'] else 'not proven'})" if f["value"] else ""
            rows.append([P(f["label"]), P(f["value"] or "Not found"), P(source, small)])
        if rows:
            out.append(table(rows, [120, 260, 150]))
        origin = lambda r: f"Corrected by {r['by']}. {r.get('note') or ''}" if r.get("by") else f"{r['doc']} {r['loc']} ({'matched' if r['verified'] else 'not proven'})"
        amount = lambda v: f"${facts.money(v) or 0:,.0f}"
        if snap["locations"]:
            out += [P("Locations", h2), table(
                [[P(f"{l['address']}, {l['city']}, {l['state']}"), P(f"{l['construction'] or 'Construction unknown'}, built {l['year_built'] or 'unknown'}, sprinklers {l['sprinklered'].lower() or 'unknown'}"),
                  P(f"Building {amount(l['building_value'])}, contents {amount(l['contents_value'])}, income {amount(l['business_income_value'])}"), P(origin(l), small)]
                 for l in snap["locations"]], [150, 130, 140, 110])]
        if snap["losses"]:
            out += [P("Claims", h2), table(
                [[P(l["date"]), P(f"{l['line']}: {l['cause']}"), P(f"Paid {amount(l['paid'])}, reserved {amount(l['reserved'])}, {l['status'].lower()}"), P(origin(l), small)]
                 for l in snap["losses"]], [70, 190, 160, 110])]
        if snap["open_items"]:
            state = {"open": "Not settled", "asked": "Asked the broker", "resolved": "Settled"}
            out += [P("Open and settled items", h2), table(
                [[P(i["label"]), P(i["detail"]), P(state[i["state"]] + (f" by {i['resolution']['by']}. {i['resolution']['value']} {i['resolution']['note']}" if i["resolution"] else ""), small)]
                 for i in snap["open_items"]], [140, 230, 160])]
        out.append(P("Appetite checks", h2))
        out.append(table([[P(c["label"]), P(c["status"]), P(f"{c['detail']} (guide {c['section']})")] for c in snap["checks"]] or [[P("None"), "", ""]], [120, 60, 350]))
        a = snap["assessment"]
        if a:
            out += [P("Agent assessment", h2), P(a["summary"]),
                    P(f"Agent suggested: {a['agent_recommendation']}. Shown to the underwriter: {a['recommendation']}. Guide version {a['guide_version']}.")]
            out += [P(f"{title} {r['point']} [{r['basis']}]") for title, key in (("For:", "reasons_for"), ("Concern:", "concerns")) for r in a[key]]
    emails = [e for e in record["events"] if e["type"] == "email_sent"]
    if emails:
        out.append(P("Emails to the broker", h2))
        for e in emails:
            m = e["data"]["sent"]
            out += [P(f"{m['sent_by']} to {m['to']}, {m['sent_at'][:16].replace('T', ' ')} UTC: {m['subject']}"),
                    *[P(line, small) for line in m["body"].splitlines() if line.strip()], Spacer(1, 6)]
    out.append(P("Documents", h2))
    out.append(table([[P(x["filename"]), P(f"SHA-256 {x['sha256']}", small)] for x in record["documents"]], [200, 330]))
    out.append(P("Timeline (UTC)", h2))
    out.append(table([[P(e["at"][:19].replace("T", " "), small), P(e["actor"]), P(e["summary"])] for e in record["events"]], [95, 105, 330]))
    out.append(P("Agent versions", h2))
    out += [P(f"{v['name']}: {v['definition']['model']}, definition SHA-256 {v['sha256']}. Full instructions are in the JSON export.", small)
            for v in record["agent_definitions"]] or [P("No agents were used.")]
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter, leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40,
                      title=f"Submission {s['id']} record").build(out)
    return buffer.getvalue()


def snapshot(s: Submission) -> dict:
    """Everything on the underwriter's screen at the moment of decision."""
    rows = []
    for field, (label, _) in facts.FIELDS.items() if s.extraction else ():
        f, c = s.extraction["fields"][field], s.corrections.get(field)
        rows.append({"field": field, "label": label, "value": c["value"] if c else f["value"], "agent_value": f["value"],
                     "source": f"{f['doc']} {f['loc']}".strip(), "quote": f["quote"], "verified": f["verified"],
                     "corrected_by": c["by"] if c else None, "note": c["note"] if c else ""})
    return json.loads(json.dumps({
        "facts": rows, "locations": facts.rows(s.extraction, s.corrections, "locations") if s.extraction else [],
        "losses": facts.rows(s.extraction, s.corrections, "losses") if s.extraction else [], "corrections": s.corrections, "checks": s.checks,
        "open_items": s.flags, "assessment": s.assessment,
        "documents": [{"filename": d.filename, "sha256": d.sha256} for d in s.documents]}, default=str))
