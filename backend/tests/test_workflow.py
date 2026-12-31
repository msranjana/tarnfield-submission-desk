import pytest
from sqlalchemy import text

from app import audit, worker
from app.models import AuditEvent, Job, Session, engine

REASON = "Good construction, one small closed claim and within appetite."


def decide(client, id, decision, reason=REASON):
    return client.post(f"/api/submissions/{id}/decision", json={"decision": decision, "reason": reason})


def to_underwriter(desk, key):
    id = desk.arrive(key)
    assert desk.as_("priya").post(f"/api/submissions/{id}/handoff").status_code == 200
    desk.work()
    return id


def test_clean_submission_to_quote(desk):
    id = to_underwriter(desk, "01-ridgeline")
    r = decide(desk.as_("marcus"), id, "quote")
    assert r.status_code == 403                 # 14.2M is above Marcus's 10M
    r = decide(desk.as_("elena"), id, "quote")
    assert r.status_code == 200 and r.json()["status"] == "decided" and r.json()["policy_ref"].startswith("TC-")
    assert decide(desk.as_("elena"), id, "decline").status_code == 409      # cannot decide twice


@pytest.mark.parametrize("who", ["priya", "aisha"])
def test_only_underwriters_decide(desk, who):
    id = to_underwriter(desk, "01-ridgeline")
    assert decide(desk.as_(who), id, "decline").status_code == 403


def test_no_access_without_signing_in(desk):
    desk.client.cookies.clear()
    assert desk.client.get("/api/queue").status_code == 401
    for email, password in [("grace.lindholm@tarnfield.example", "wrong"), ("nobody@tarnfield.example", "letmein")]:
        assert desk.client.post("/api/signin", json={"email": email, "password": password}).status_code == 401
    assert desk.client.get("/api/queue").status_code == 401
    assert desk.as_("grace").get("/api/queue").status_code == 200
    desk.client.post("/api/signout", json={})
    assert desk.client.get("/api/queue").status_code == 401
    desk.client.cookies.set("tarnfield_session", "forged.value")
    assert desk.client.get("/api/queue").status_code == 401


def test_reason_is_required(desk):
    id = to_underwriter(desk, "01-ridgeline")
    assert decide(desk.as_("elena"), id, "quote", "ok").status_code == 400


def test_prohibited_class_goes_straight_to_underwriter(desk):
    desk.agents["recommendation"] = "quote"     # even if the analyst gets it wrong
    id = desk.arrive("03-verdant")
    desk.as_("elena")
    s = desk.get(id)
    assert s["status"] == "ready" and s["email"] is None
    assert s["assessment"]["agent_recommendation"] == "quote" and s["assessment"]["recommendation"] == "decline"
    assert "Outside the appetite guide" in s["can"]["quote_block"]
    assert decide(desk.client, id, "quote").status_code == 403
    assert decide(desk.client, id, "decline", "Battery recycling is a class we do not write.").status_code == 200


def test_referral_goes_to_senior(desk):
    id = to_underwriter(desk, "04-meridian")
    client = desk.as_("elena")
    assert "Your authority" in desk.get(id)["can"]["quote_block"]
    r = decide(client, id, "refer").json()
    assert r["status"] == "referred" and r["decision"]["differs"] is False
    assert decide(client, id, "decline").status_code == 409
    client = desk.as_("grace")
    assert decide(client, id, "refer").status_code == 403
    r = decide(client, id, "quote").json()
    assert r["decision"]["differs"] is False     # the agents suggested referral, and it was referred
    assert r["decision"]["by"] == "Grace Lindholm" and r["decision"]["referred_from"]["by"] == "Elena Ruiz"


def test_missing_loss_runs_and_broker_reply(desk):
    id = desk.arrive("02-calloway")
    client = desk.as_("priya")
    assert client.post(f"/api/submissions/{id}/handoff").status_code == 409     # item still open
    s = desk.get(id)
    assert s["email"]["covers"] == ["loss_runs"]
    r = client.post(f"/api/submissions/{id}/email/send", json={"subject": "Loss runs", "body": "Please send five years of loss runs."})
    assert r.json()["flags"][0]["state"] == "asked" and r.json()["first_response_at"]
    assert client.post(f"/api/submissions/{id}/handoff").json()["status"] == "awaiting_broker"
    desk.as_("elena")
    assert "loss runs" in desk.get(id)["can"]["quote_block"]
    client = desk.as_("priya")
    assert client.post(f"/api/submissions/{id}/sample-reply").status_code == 200
    desk.work()
    s = desk.get(id)
    assert s["status"] == "needs_check" and s["flags"] == [] and s["loss_history"]["status"] == "provided"


def test_a_note_does_not_replace_loss_runs(desk):
    id = desk.arrive("02-calloway")
    client = desk.as_("priya")
    r = client.post(f"/api/submissions/{id}/flags/loss_runs", json={"action": "accept", "note": "Broker says none"})
    assert r.json()["flags"][0]["state"] == "resolved"
    assert client.post(f"/api/submissions/{id}/handoff").json()["status"] == "ready"
    assert decide(desk.as_("elena"), id, "quote").status_code == 403
    assert decide(desk.as_("grace"), id, "quote").status_code == 200


def test_correction_reruns_the_analyst(desk):
    id = desk.arrive("05-stonebrook")
    client = desk.as_("tom")
    url = f"/api/submissions/{id}/flags/conflict:tiv"
    assert client.post(url, json={"action": "set", "value": "lots"}).status_code == 400
    r = client.post(url, json={"action": "set", "value": "12.35M", "note": "Broker confirmed by phone"}).json()
    assert r["tiv"] == 12_350_000 and r["flags"][0]["state"] == "resolved"
    desk.agents["seen"].clear()
    assert client.post(f"/api/submissions/{id}/handoff").json()["status"] == "processing"
    desk.work()
    assert desk.agents["seen"] == ["analyst"] and desk.get(id)["status"] == "ready"


def test_unproven_value_needs_a_person(desk):
    def change(r):
        r["annual_revenue"]["quote"] = "Revenue is $38,000,000 or so"
        return r
    desk.agents["reading"] = change
    id = desk.arrive("01-ridgeline")
    client = desk.as_("priya")
    assert [f["kind"] for f in desk.get(id)["flags"]] == ["unverified"]
    r = client.post(f"/api/submissions/{id}/flags/field:annual_revenue", json={"action": "accept"}).json()
    assert next(f for f in r["fields"] if f["field"] == "annual_revenue")["correction"]["by"] == "Priya Nair"


def test_duplicate_from_another_broker(desk):
    desk.arrive("01-ridgeline")
    desk.agents["recommendation"] = "quote"
    id = desk.arrive("07-ridgeline-duplicate")
    desk.as_("elena")
    s = desk.get(id)
    assert s["assessment"]["recommendation"] == "refer"
    assert "Keystone Risk Partners" in next(c for c in s["checks"] if c["id"] == "duplicate")["detail"]


@pytest.mark.parametrize("fails", ["reader", "analyst"])
def test_agent_failure_goes_to_a_person(desk, fails):
    desk.agents["fail"] = fails
    id = desk.arrive("02-calloway")
    client = desk.as_("priya")
    s = desk.get(id)
    assert s["status"] == "manual" and "Lyzr is down" in s["problem"]
    desk.agents["fail"] = None
    assert client.post(f"/api/submissions/{id}/retry").status_code == 200
    desk.work()
    assert desk.get(id)["status"] == "needs_check"


def test_email_failure_keeps_the_analysis(desk):
    desk.agents["fail"] = "correspondent"
    id = desk.arrive("02-calloway")
    desk.as_("priya")
    s = desk.get(id)
    assert s["status"] == "needs_check" and s["assessment"] and "loss runs" in s["email"]["body"].lower()


def test_scan_is_never_sent_to_an_agent(desk):
    id = desk.arrive("10-oldmill-scan")
    desk.as_("priya")
    assert desk.agents["seen"] == [] and desk.get(id)["status"] == "manual"


def test_restart_requeues_then_gives_up(desk):
    id = desk.arrive("01-ridgeline")
    with Session() as db:
        db.add(Job(submission_id=id, kind="full", state="running", attempts=1))
        db.commit()
    worker.recover()
    job = worker._claim()
    assert job and job.submission_id == id
    worker.recover()
    desk.as_("priya")
    assert worker._claim() is None and desk.get(id)["status"] == "manual"


def test_one_person_works_on_a_file_at_a_time(desk):
    id = desk.arrive("01-ridgeline")
    url = f"/api/submissions/{id}"
    assert desk.as_("priya").post(url + "/take").json()["owner"]["name"] == "Priya Nair"
    tom = desk.as_("tom")
    assert not tom.get(url).json()["can"]["work"]
    assert tom.post(url + "/handoff").status_code == 409
    assert tom.post(url + "/release").json()["owner"]["id"] == "priya"      # only the holder can put it back
    assert tom.post(url + "/take").json()["owner"]["id"] == "tom"
    assert desk.as_("priya").post(url + "/handoff").status_code == 409
    assert desk.as_("tom").post(url + "/handoff").status_code == 200
    desk.work()
    assert desk.get(id)["owner"] is None                                    # free again for underwriters
    assert desk.as_("priya").post(url + "/take").status_code == 409
    assert desk.as_("aisha").post(url + "/take").status_code == 403
    assert desk.as_("grace").post(url + "/take").status_code == 200
    assert decide(desk.as_("elena"), id, "quote").status_code == 409
    events = desk.client.get(url + "/record").json()
    assert events["integrity"]["intact"]
    assert [e["summary"] for e in events["events"] if e["type"] == "taken"] == [
        "Started working on this", "Took over from Priya Nair", "Started working on this"]


def test_acting_on_a_file_holds_it_and_a_refused_action_does_not(desk):
    id = to_underwriter(desk, "01-ridgeline")
    assert decide(desk.as_("marcus"), id, "quote").status_code == 403
    assert desk.get(id)["owner"] is None
    assert decide(desk.as_("elena"), id, "refer").status_code == 200
    assert desk.get(id)["owner"] is None                                    # now waiting for a senior
    assert decide(desk.as_("grace"), id, "quote").status_code == 200


def test_ownership_column_is_added_to_an_older_database(desk):
    from app.models import init_db
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE submissions DROP COLUMN owner"))
    init_db()
    id = desk.arrive("01-ridgeline")
    assert desk.as_("priya").post(f"/api/submissions/{id}/take").status_code == 200


def test_audit_rows_cannot_be_changed(desk):
    desk.arrive("01-ridgeline")
    for sql in ("UPDATE audit_events SET summary = 'x'", "DELETE FROM audit_events"):
        with pytest.raises(Exception, match="append-only"), engine.begin() as conn:
            conn.execute(text(sql))


def test_audit_chain_notices_tampering(desk):
    id = to_underwriter(desk, "01-ridgeline")
    with Session() as db:
        chain = audit.events(db, id)
        assert audit.verify(chain)["intact"]
        assert audit.verify(chain[:2] + chain[3:])["broken_at"] == 3
        chain[1].summary = "Something else"
        assert audit.verify(chain)["broken_at"] == 2
        db.rollback()


def test_record_has_everything_and_exports(desk):
    id = to_underwriter(desk, "01-ridgeline")
    decide(desk.as_("elena"), id, "decline", "Declining because of accumulation & <capacity> in Ohio.")
    client = desk.as_("aisha")
    r = client.get(f"/api/submissions/{id}/record").json()
    assert r["integrity"]["intact"]
    d = next(e for e in r["events"] if e["type"] == "decision")["data"]
    assert d["differs_from_recommendation"] and d["snapshot"]["assessment"] and len(d["snapshot"]["documents"]) == 4
    assert client.get(f"/api/submissions/{id}/record.pdf").content.startswith(b"%PDF")
    assert client.get(f"/api/submissions/{id}/record.json").json()["events"][-1]["type"] == "exported"


def test_uploads(desk):
    client = desk.as_("priya")
    form = {"subject": "Test submission", "sender": "a@b.example"}
    assert client.post("/api/submissions", data=form, files=[("files", ("x.exe", b"MZ"))]).status_code == 400
    r = client.post("/api/submissions", data=form, files=[("files", ("broken.pdf", b"junk"))])
    desk.work()
    assert desk.get(r.json()["id"])["status"] == "manual"
    docs = desk.get(r.json()["id"])["documents"]
    assert client.get(f"/api/documents/{docs[0]['id']}/pages/1.png").status_code == 404
    served = client.get(f"/api/documents/{docs[0]['id']}/file")
    assert served.headers["content-type"] == "application/octet-stream" and served.headers["content-disposition"].startswith("attachment")


def test_api_paths_never_fall_through_to_the_page(desk):
    assert desk.client.get("/api/nothing").status_code == 404
    assert desk.client.get("/..%2f..%2f.env").status_code == 404 or "LYZR" not in desk.client.get("/..%2f..%2f.env").text
