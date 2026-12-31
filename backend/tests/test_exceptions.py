"""What happens when a submission leaves the main path."""
from datetime import timedelta

import pytest

from app import facts, inbox, main, rules, worker
from app.agents import pipeline, verify
from app.models import Document, Job, Session, Submission, now
from test_workflow import REASON, decide, to_underwriter

NOTE = "Checked against the document"
LOCATION = dict(address="12 Mill Lane", city="Tulsa", state="OK", occupancy="Warehouse", construction="Masonry", year_built="1998",
                sprinklered="Yes", building_value="$4,000,000", contents_value="1M", business_income_value="")


def post(client, id, path, **body):
    return client.post(f"/api/submissions/{id}/{path}", json=body)


def check(s, id):
    return next(c for c in s["checks"] if c["id"] == id)


# ---------- Referral ----------

def test_a_referral_class_needs_a_senior(desk):
    id = to_underwriter(desk, "06-greatplains")
    client = desk.as_("elena")
    assert "asks for referral" in desk.get(id)["can"]["quote_block"]
    assert decide(client, id, "quote").status_code == 403
    assert decide(desk.as_("grace"), id, "quote").status_code == 200


def test_a_duplicate_needs_a_senior(desk):
    desk.arrive("01-ridgeline")
    id = to_underwriter(desk, "07-ridgeline-duplicate")
    assert decide(desk.as_("elena"), id, "quote").status_code == 403


# ---------- Corrections ----------

def test_any_value_can_be_corrected(desk):
    id = desk.arrive("01-ridgeline")
    client = desk.as_("priya")
    assert post(client, id, "facts/annual_revenue", value="$400M", note="x").status_code == 422
    assert post(client, id, "facts/annual_revenue", value="lots", note=NOTE).status_code == 400
    s = post(client, id, "facts/annual_revenue", value="$400M", note=NOTE).json()
    revenue = next(f for f in s["fields"] if f["field"] == "annual_revenue")
    assert revenue["value"] == "$400,000,000" and revenue["agent_value"] != revenue["value"] and check(s, "revenue")["status"] == "refer"
    desk.agents["seen"].clear()
    assert post(client, id, "handoff").json()["status"] == "processing"
    desk.work()
    assert desk.agents["seen"] == ["analyst"]
    assert decide(desk.as_("elena"), id, "quote").status_code == 403
    assert post(desk.client, id, "facts/annual_revenue", value="1", note=NOTE).status_code == 403


def test_a_location_can_be_corrected_added_and_removed(desk):
    id = desk.arrive("01-ridgeline")
    client = desk.as_("priya")
    count, tiv = len(desk.get(id)["locations"]), desk.get(id)["tiv"]
    s = post(client, id, "rows/locations", index=0, row={"year_built": "1950"}, note=NOTE).json()
    assert check(s, "age")["status"] == "refer" and s["locations"][0]["by"] == "Priya Nair"
    s = post(client, id, "rows/locations", row=LOCATION, note=NOTE).json()
    assert len(s["locations"]) == count + 1 and s["tiv"] == tiv + 5_000_000
    assert any(f["id"] == "conflict:tiv" and f["state"] == "open" for f in s["flags"])
    s = post(client, id, "rows/locations", index=count, note="Entered twice by mistake").json()
    assert s["tiv"] == tiv and not [f for f in s["flags"] if f["state"] == "open"]
    s = post(client, id, "rows/locations", use_documents=True, note=NOTE).json()
    assert check(s, "age")["status"] == "pass"
    assert post(client, id, "rows/locations", index=99, row=LOCATION, note=NOTE).status_code == 409
    assert post(client, id, "rows/locations", row=LOCATION | {"state": "Oklahoma"}, note=NOTE).status_code == 400
    with Session() as db:
        assert len(db.get(Submission, id).extraction["locations"]) == count       # what the agent read is kept


def test_a_claim_can_be_corrected(desk):
    id = desk.arrive("01-ridgeline")
    s = post(desk.as_("priya"), id, "rows/losses", index=0, row={"paid": "$900,000"}, note=NOTE).json()
    assert check(s, "losses")["status"] == "refer" and s["loss_summary"]["incurred"] >= 900_000


def test_a_scan_can_be_entered_by_hand(desk):
    id = desk.arrive("10-oldmill-scan")
    client = desk.as_("priya")
    assert post(desk.as_("elena"), id, "enter").status_code == 403
    s = post(desk.as_("priya"), id, "enter").json()
    assert s["status"] == "needs_check" and s["by_hand"]
    for field, value in dict(insured_name="Old Mill Tools Inc", operations="Wholesale of hand tools", annual_revenue="12M", effective_date="2027-03-01",
                             gl_occurrence_limit="1M", broker_company="Keystone Risk Partners").items():
        assert post(client, id, f"facts/{field}", value=value, note=NOTE).status_code == 200
    post(client, id, "rows/locations", row=LOCATION, note=NOTE)
    s = post(client, id, "loss-runs", years=5, note="Read from the scan, no claims").json()
    assert s["tiv"] == 5_000_000 and check(s, "losses")["status"] == "pass"
    for f in [f for f in s["flags"] if f["state"] == "open"]:
        assert f["kind"] == "unreadable"
        post(client, id, f"flags/{f['id']}", action="accept", note="Read by a person")
    desk.agents["class"], desk.agents["recommendation"] = "wholesale_distribution", "quote"
    from conftest import CASES
    CASES.setdefault("10-oldmill-scan", CASES["01-ridgeline"])
    assert post(client, id, "handoff").json()["status"] == "processing"
    desk.work()
    assert decide(desk.as_("marcus"), id, "quote").status_code == 200


def test_hand_entry_reaches_an_underwriter_when_the_agents_are_down(desk):
    desk.agents["fail"] = "analyst"
    id = desk.arrive("01-ridgeline")
    client = desk.as_("priya")
    post(client, id, "enter")
    assert post(client, id, "handoff").status_code == 200
    desk.work()
    desk.as_("elena")
    s = desk.get(id)
    assert s["status"] == "ready" and s["assessment"] is None and "class of business" in s["can"]["quote_block"]
    assert decide(desk.as_("grace"), id, "quote").status_code == 200


# ---------- After a broker reply ----------

def test_a_new_figure_reopens_a_settled_one(desk):
    id = desk.arrive("05-stonebrook")
    client = desk.as_("priya")
    post(client, id, "flags/conflict:tiv", action="set", value="$9,800,000", note="Stated total")
    post(client, id, "facts/annual_revenue", value="$30,000,000", note=NOTE)
    assert desk.get(id)["tiv"] == 9_800_000

    def revised(r):
        r["locations"][0]["building_value"] = "20000000"
        r["annual_revenue"]["value"] = "$55,000,000"
        return r
    desk.agents["reading"] = revised
    client.post(f"/api/submissions/{id}/documents", files=[("files", ("Revised.csv", b"a,b\n1,2 and some more text here"))])
    desk.work()
    s = desk.get(id)
    assert {"changed:total_insured_value", "changed:annual_revenue"} <= {f["id"] for f in s["flags"] if f["state"] == "open"}
    assert s["tiv"] > 20_000_000                                # the higher figure until someone settles it
    s = post(client, id, "flags/changed:total_insured_value", action="set", value="$9,800,000", note="Broker confirmed").json()
    assert s["tiv"] == 9_800_000


def test_the_same_reading_does_not_reopen_anything(desk):
    id = desk.arrive("05-stonebrook")
    client = desk.as_("priya")
    post(client, id, "flags/conflict:tiv", action="set", value="$12,350,000", note="Schedule")
    post(client, id, "rows/locations", index=0, row={"sprinklered": "No"}, note=NOTE)
    client.post(f"/api/submissions/{id}/documents", files=[("files", ("Extra.csv", b"a,b\n1,2 and some more text here"))])
    desk.work()
    s = desk.get(id)
    assert [f["id"] for f in s["flags"] if f["state"] == "open"] == [] and s["locations"][0]["sprinklered"] == "No"


def test_a_note_stays_with_its_own_location():
    item = dict(kind="missing", field=None, detail="Missing year built", options=[])
    old = [{**item, "id": "location:2", "label": "9 Oak", "state": "resolved", "resolution": {"by": "x"}}]
    new = [{**item, "id": "location:2", "label": "77 Elm", "state": "open", "resolution": None}]
    assert rules.carry_over(old, new)[0]["state"] == "open"


# ---------- Evidence ----------

@pytest.mark.parametrize("value,quote,ok", [
    ("2027-02-10", "Effective 2027-02-10", True), ("2027-02-10", "02/10/2027", True), ("2027-02-10", "February 10, 2027", True),
    ("2027-02-10", "2/10/27", True), ("2027-03-01", "01/01/2027", False), ("2027-03-10", "2027-02-10", False), ("2027-03-10", "February 10, 2027", False)])
def test_dates_need_the_right_month(value, quote, ok):
    assert verify.supported("effective_date", value, quote) is ok


def test_a_wrong_year_built_is_not_proven():
    row = dict(building_value="100", contents_value="", business_income_value="", year_built="1999", doc="D1")
    docs = {"D1": [{"loc": "p1", "text": "1 A St | 1951 | 100"}]}
    assert not verify._row_supported(row, "p1", docs) and verify._row_supported(row | {"year_built": "1951"}, "p1", docs)


def test_a_start_date_in_the_past_is_raised(desk, monkeypatch):
    monkeypatch.setattr(facts, "today", lambda: now().date().replace(year=2030))
    id = desk.arrive("01-ridgeline")
    client = desk.as_("priya")
    assert [f["id"] for f in desk.get(id)["flags"]] == ["past_date"]
    s = post(client, id, "facts/effective_date", value="2031-01-01", note="Broker gave a new date").json()
    assert s["flags"][0]["state"] == "resolved"


# ---------- Duplicates and samples ----------

def test_a_duplicate_missed_while_reading_is_found_at_handoff(desk, monkeypatch):
    nothing = {"searched_for": "", "policy_records": [], "earlier_submissions": []}
    real = pipeline.clearance
    monkeypatch.setattr(pipeline, "clearance", lambda *a: nothing)      # the other one had not been read yet
    desk.arrive("01-ridgeline")
    id = desk.arrive("07-ridgeline-duplicate")
    client = desk.as_("priya")
    assert check(desk.get(id), "duplicate")["status"] == "pass"
    monkeypatch.setattr(pipeline, "clearance", real)
    r = post(client, id, "handoff")
    assert r.json()["status"] == "processing" and check(r.json(), "duplicate")["status"] == "refer"


def test_a_duplicate_found_only_at_decision_stops_the_quote(desk, monkeypatch):
    nothing = {"searched_for": "", "policy_records": [], "earlier_submissions": []}
    real = pipeline.clearance
    monkeypatch.setattr(pipeline, "clearance", lambda *a: nothing)
    desk.arrive("01-ridgeline")
    id = to_underwriter(desk, "07-ridgeline-duplicate")
    monkeypatch.setattr(pipeline, "clearance", real)
    client = desk.as_("elena")
    assert decide(client, id, "quote").status_code == 409
    assert check(desk.get(id), "duplicate")["status"] == "refer" and decide(client, id, "quote").status_code == 403


def test_the_same_broker_sending_twice_is_raised(desk):
    first = desk.arrive("01-ridgeline")
    with Session() as db:       # as an upload, not a sample copy
        db.get(Submission, first).sample_key = None
        db.commit()
    id = desk.arrive("01-ridgeline")
    desk.as_("priya")
    assert [f["id"] for f in desk.get(id)["flags"]] == ["resend"]


def test_samples_can_be_received_again(desk):
    for key in ("01-ridgeline", "07-ridgeline-duplicate"):
        desk.arrive(key)
    client = desk.as_("priya")
    r = client.post("/api/inbox/next", json={"key": "01-ridgeline"})
    desk.agents["current"][r.json()["id"]] = "01-ridgeline"
    desk.work()
    s = desk.get(r.json()["id"])
    assert check(s, "duplicate")["status"] == "pass" and s["flags"] == []
    assert next(x for x in client.get("/api/queue").json()["samples"] if x["key"] == "01-ridgeline")["received"] == 2
    assert client.post("/api/inbox/next", json={"key": "nope"}).status_code == 404
    assert desk.as_("aisha").post("/api/inbox/next", json={"key": "01-ridgeline"}).status_code == 403


# ---------- Telling the broker, asking for more ----------

def test_first_response_counts_only_when_the_broker_is_told(desk):
    id = to_underwriter(desk, "01-ridgeline")
    s = decide(desk.as_("elena"), id, "decline", "Too much exposure in this county. Guide 6.1.").json()
    assert s["first_response_at"] is None and s["yours"] and s["can"]["send"] and "not told" in s["why"]
    assert "guide" not in s["email"]["body"].lower() and "exposure" not in s["email"]["body"].lower()
    mail = dict(subject=s["email"]["subject"], body=s["email"]["body"])
    assert post(desk.as_("aisha"), id, "email/send", **mail).status_code == 403
    s = post(desk.as_("elena"), id, "email/send", **mail).json()
    assert s["first_response_at"] and not s["yours"] and len(s["sent"]) == 1
    assert post(desk.client, id, "email/send", **mail).status_code == 409


def test_an_underwriter_can_ask_for_more(desk):
    id = to_underwriter(desk, "01-ridgeline")
    assert post(desk.as_("priya"), id, "ask", questions=["When was the roof replaced?"]).status_code == 403
    assert post(desk.as_("elena"), id, "ask", questions=["  "]).status_code == 400
    assert post(desk.client, id, "ask", questions=["When was the roof replaced?"]).json()["status"] == "needs_check"
    desk.work()
    client = desk.as_("priya")
    s = desk.get(id)
    assert s["yours"] and s["email"]["covers"] == ["question:1"] and s["flags"][-1]["state"] == "open"
    assert post(client, id, "handoff").status_code == 409
    post(client, id, "email/send", subject="A question", body="When was the roof replaced?")
    assert post(client, id, "handoff").json()["status"] == "awaiting_broker"
    client.post(f"/api/submissions/{id}/documents", files=[("files", ("Roof.txt", b"The roof was replaced in 2019."))])
    desk.work()
    s = desk.get(id)
    assert [f["id"] for f in s["flags"]] == ["question:1"] and s["flags"][0]["state"] == "open"     # a person says whether it is answered
    assert len(s["sent"]) == 1


def test_a_reminder(desk):
    id = desk.arrive("02-calloway")
    client = desk.as_("priya")
    post(client, id, "email/send", subject="Loss runs", body="Please send loss runs.")
    s = post(client, id, "handoff").json()
    assert not s["yours"] and s["can"]["remind"] and not s["can"]["send"]
    with Session() as db:
        row = db.get(Submission, id)
        row.sent = [{**row.sent[0], "sent_at": (now() - timedelta(days=4)).isoformat() + "Z"}]
        db.commit()
    s = desk.get(id)
    assert s["yours"] and "4 days" in s["why"]
    s = post(client, id, "email/reminder").json()
    assert "Carrier loss runs" in s["email"]["body"] and s["can"]["send"]
    s = post(client, id, "email/send", subject=s["email"]["subject"], body=s["email"]["body"]).json()
    assert s["status"] == "awaiting_broker" and len(s["sent"]) == 2 and not s["yours"] and s["flags"][0]["state"] == "asked"


# ---------- Sending back ----------

def test_a_senior_can_return_a_referral(desk):
    id = to_underwriter(desk, "01-ridgeline")
    decide(desk.as_("elena"), id, "refer")
    assert post(desk.client, id, "return", reason=REASON).status_code == 403
    client = desk.as_("grace")
    assert post(client, id, "return", reason="no").status_code == 400
    s = post(client, id, "return", reason=REASON).json()
    assert s["status"] == "ready" and s["decision"] is None and s["sent_back"]["by"] == "Grace Lindholm"
    r = client.get(f"/api/submissions/{id}/record").json()
    assert r["decision"] is None and r["integrity"]["intact"]
    assert decide(desk.as_("elena"), id, "quote").status_code == 200


def test_reopening_a_closed_file(desk):
    id = to_underwriter(desk, "01-ridgeline")
    decide(desk.as_("elena"), id, "decline")
    assert post(desk.as_("marcus"), id, "reopen", reason=REASON).status_code == 403
    assert post(desk.as_("priya"), id, "reopen", reason=REASON).status_code == 403
    s = post(desk.as_("elena"), id, "reopen", reason=REASON).json()
    assert s["status"] == "ready" and s["email"] is None
    assert decide(desk.client, id, "quote").json()["sent_back"] is None
    r = desk.client.get(f"/api/submissions/{id}/record").json()
    assert r["decision"]["decision"] == "quote" and r["integrity"]["intact"]


def test_late_documents_bring_a_file_back(desk):
    id = to_underwriter(desk, "01-ridgeline")
    decide(desk.as_("elena"), id, "refer")
    files = [("files", ("Late.txt", b"The roof was replaced in 2019."))]
    assert desk.client.post(f"/api/submissions/{id}/documents", files=files).status_code == 403
    assert desk.as_("priya").post(f"/api/submissions/{id}/documents", files=files).status_code == 200
    desk.work()
    s = desk.get(id)
    assert s["status"] == "needs_check" and s["decision"] is None
    assert desk.client.get(f"/api/submissions/{id}/record").json()["integrity"]["intact"]


# ---------- Record, overview, worker ----------

def test_the_record_notices_a_changed_file_or_decision(desk):
    id = to_underwriter(desk, "01-ridgeline")
    decide(desk.as_("elena"), id, "decline")
    record = lambda: desk.client.get(f"/api/submissions/{id}/record").json()
    assert record()["integrity"]["intact"] and record()["integrity"]["documents"] == 4
    with Session() as db:
        s = db.get(Submission, id)
        s.decision = {**s.decision, "decision": "quote"}
        db.commit()
    r = record()
    assert not r["integrity"]["intact"] and not r["integrity"]["decision_matches"] and r["decision"]["decision"] == "decline"
    with Session() as db:
        d = db.query(Document).filter_by(submission_id=id).first()
        d.content = b"something else"
        name = d.filename
        db.commit()
    assert record()["integrity"]["altered_documents"] == [name]
    assert desk.client.get(f"/api/submissions/{id}/record.pdf").content.startswith(b"%PDF")


def test_overview(desk):
    id = to_underwriter(desk, "01-ridgeline")
    s = decide(desk.as_("elena"), id, "decline").json()
    assert desk.client.get("/api/overview").status_code == 403
    client = desk.as_("aisha")
    o = client.get("/api/overview").json()
    assert o["waiting"] == 1 and o["median_response_hours"] is None and o["differed"] == 1 and o["outcomes"]["decline"] == 1
    post(desk.as_("elena"), id, "email/send", subject=s["email"]["subject"], body=s["email"]["body"])
    o = desk.as_("grace").get("/api/overview").json()
    assert o["waiting"] == 0 and o["responded"] == o["within_target"] == 1


def test_the_worker_survives_a_database_fault(desk, monkeypatch):
    with Session() as db:
        s = inbox.receive_sample(db, inbox.find_sample("01-ridgeline"))
        db.commit()
    desk.agents["current"][s.id] = "01-ridgeline"
    real, calls = worker.run_job, []

    def run(*job):
        calls.append(job)
        if len(calls) == 1:
            raise ConnectionError("database went away")
        real(*job)
        worker._stop.set()
    monkeypatch.setattr(worker, "run_job", run)
    monkeypatch.setattr(worker._stop, "wait", lambda s: False)
    try:
        worker._loop()
    finally:
        worker._stop.clear()
    desk.as_("priya")
    assert len(calls) == 2 and desk.get(s.id)["status"] == "needs_check"


def test_health_reports_a_stopped_worker(desk, monkeypatch):
    assert desk.client.get("/health").status_code == 200
    monkeypatch.setattr(worker, "healthy", lambda: False)
    assert desk.client.get("/health").status_code == 503


def test_an_interrupted_email_job_does_not_send_the_file_to_a_person(desk):
    id = desk.arrive("02-calloway")
    with Session() as db:
        db.add(Job(submission_id=id, kind="email", state="running", attempts=1))
        db.commit()
    worker.recover()
    job = worker._claim()
    assert job and job.kind == "email"
    worker.recover()
    desk.as_("priya")
    assert desk.get(id)["status"] == "needs_check"
