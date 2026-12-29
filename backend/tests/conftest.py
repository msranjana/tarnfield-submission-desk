import os
import tempfile
from datetime import date
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///" + (Path(tempfile.mkdtemp()) / "test.db").as_posix()
os.environ["LYZR_API_KEY"] = ""
os.environ["SEED_ON_START"] = "0"
os.environ["DEMO_PASSWORD"] = "letmein"

import generate
import pytest
from fastapi.testclient import TestClient

from app import auth, facts, inbox, main, worker
from app.agents import lyzr_client
from app.models import Job, Session

facts.today = lambda: date(2026, 12, 29)     # the samples start cover soon after this
CASES = {key: (case, answers) for key, case, _, _, _, answers in generate.CASES}


def perfect_reading(key: str, files: list[str]) -> dict:
    """What a faultless reader would return for a sample. Lets us test everything around the model."""
    c, usd, b = CASES[key][0], generate.usd, CASES[key][0]["broker"]
    d = {name: f"D{n}" for n, name in enumerate(files, 1)}
    app_doc = d["Application.pdf"]
    f = lambda value, quote=None: dict(value=str(value), doc=app_doc, loc="p1", quote=str(quote or value))
    runs = next((d[n] for n in files if n.startswith("Loss runs")), None)
    nothing = dict(doc="", loc="", quote="")
    return dict(
        documents=[], insured_name=f(c["insured"]), mailing_address=f(c["mailing"]), operations=f(c["operations"], c["operations"][:30]),
        years_in_business=f(c["years"]), annual_revenue=f(usd(c["revenue"])), effective_date=f(c["effective"]),
        total_insured_value=f(usd(c["stated_tiv"])), gl_occurrence_limit=f(usd(c["gl"])), current_carrier=f(c["carrier"]),
        expiring_premium=f(usd(c["premium"])), broker_company=f(b["company"]), broker_contact=f(b["contact"]),
        locations=[dict(address=l["address"], city=l["city"], state=l["state"], occupancy=l["occupancy"], construction=l["construction"],
                        year_built=str(l["year"] or ""), sprinklered=l["sprinklered"], building_value=str(l["building"]),
                        contents_value=str(l["contents"]), business_income_value=str(l["bi"]), doc=d["Schedule of locations.xlsx"],
                        loc=f"Schedule!R{n}", quote=f"{l['address']} | {l['city']}") for n, l in enumerate(c["locations"], 4)],
        losses=[dict(date=x[0], line=x[1], cause=x[2], paid=usd(x[3]), reserved=usd(x[4]), status=x[5], doc=runs, loc="p1", quote=x[0])
                for x in c["losses"]] if runs else [],
        loss_history=dict(status="provided", years_covered="5", doc=runs, loc="p1", quote="Policy periods covered: 5") if runs
        else dict(status="stated_none", years_covered="", **nothing),
        unusual_text="")


@pytest.fixture
def agents(monkeypatch):
    """Replaces Lyzr. Tests can change `script` to make the agents misbehave."""
    script = {"reading": lambda r: r, "recommendation": None, "class": None, "fail": None, "seen": []}
    current = {}

    def run(name, message, submission_id, tools=None):
        script["seen"].append(name)
        if script["fail"] == name:
            raise lyzr_client.AgentsUnavailable("Lyzr is down")
        key = current[submission_id]
        if name == "reader":
            with Session() as db:
                files = [d.filename for d in db.get(main.Submission, submission_id).documents]
            out = script["reading"](perfect_reading(key, files))
        elif name == "analyst":
            lookup = {t.__name__: t for t in tools.functions()}
            lookup["check_policy_system"](CASES[key][0]["insured"])
            out = dict(business_class=script["class"] or CASES[key][1]["business_class"], class_reason="",
                       recommendation=script["recommendation"] or CASES[key][1]["recommendation"], summary="Summary.",
                       reasons_for=[dict(point="Fits", basis="guide:2.1")], concerns=[dict(point="Made up", basis="guide:9.9")], questions=[])
        else:
            out = dict(subject="Questions", body="Please send the items below.")
        return out, dict(run_id=1, agent=name, definition_sha256="x", tool_calls=tools.log if tools else [], output=out)

    monkeypatch.setattr(lyzr_client, "run", run)
    script["current"] = current
    return script


class Desk:
    def __init__(self, client, agents):
        self.client, self.agents = client, agents

    def as_(self, who):
        assert self.client.post("/api/signin", json={"email": auth.PERSONAS[who]["email"], "password": "letmein"}).status_code == 200
        return self.client

    def work(self):
        while job := worker._claim():
            worker.run_job(job.id, job.submission_id, job.kind)

    def arrive(self, key):
        sample = next(m for m in inbox.manifest() if m["key"] == key)
        with Session() as db:
            s = inbox.receive_sample(db, sample)
            db.commit()
        self.agents["current"][s.id] = key
        self.work()
        return s.id

    def get(self, id):
        return self.client.get(f"/api/submissions/{id}").json()


@pytest.fixture
def desk(agents, monkeypatch):
    monkeypatch.setattr(worker, "start", lambda: None)      # jobs run when a test says so
    with TestClient(main.app) as client:
        from app.models import Base, engine, init_db
        Base.metadata.drop_all(engine)
        init_db()
        inbox.seed()
        yield Desk(client, agents)
