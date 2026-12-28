"""The analyst's tools. All are read-only: nothing here can decide, send or write."""
import json

from sqlalchemy import select

from standins import data

from .. import facts
from ..models import PolicyRecord, Session, Submission

MAX_CALLS = 20


class AnalystTools:
    def __init__(self, submission_id: int, extraction: dict, corrections: dict):
        self.submission_id, self.x, self.corrections = submission_id, extraction, corrections
        self.log: list[dict] = []       # goes into the audit record

    def _run(self, name: str, args: dict, work) -> str:
        if len(self.log) >= MAX_CALLS:
            return "Tool limit reached. Answer now with what you have."
        try:
            result = work()
        except Exception as e:
            result = {"error": f"{name} is unavailable ({type(e).__name__})"}
        self.log.append({"tool": name, "args": args, "result": result})
        return json.dumps(result, default=str)

    def functions(self) -> list:
        def search_appetite_guide(query: str) -> str:
            """Search Tarnfield's appetite guide. Give a topic, a class of business or a section number."""
            return self._run("search_appetite_guide", {"query": query}, lambda: data.search_guide(query))

        def check_policy_system(insured_name: str) -> str:
            """Look for this business in the policy system: existing or past policies, earlier declines and
            submissions of the same business from other brokers."""
            return self._run("check_policy_system", {"insured_name": insured_name}, lambda: self._clearance(insured_name))

        def get_location_hazards(city: str, state: str) -> str:
            """Wind and hail, flood and wildfire grades for a city. state is the two-letter code."""
            return self._run("get_location_hazards", {"city": city, "state": state}, lambda: data.hazards(city, state))

        def get_loss_summary() -> str:
            """Totals from this submission's claims: count, paid, reserved, incurred, open claims and approximate loss ratio."""
            return self._run("get_loss_summary", {}, lambda: {
                **facts.losses(self.x, self.corrections),
                "by_claim": [{k: r[k] for k in ("date", "line", "cause", "paid", "reserved", "status")} for r in self.x["losses"]]})

        return [search_appetite_guide, check_policy_system, get_location_hazards, get_loss_summary]

    def _clearance(self, name: str) -> dict:
        return clearance(self.submission_id, name)


def clearance(submission_id: int, name: str) -> dict:
    """Policy records, plus submissions received before this one, for the same insured name."""
    key = data.name_key(name)
    with Session() as db:
        records = [{"ref": r.ref, "insured": r.insured_name, "status": r.status, "broker": r.broker, **r.detail}
                   for r in db.scalars(select(PolicyRecord).where(
                       (PolicyRecord.submission_id != submission_id) | PolicyRecord.submission_id.is_(None)))
                   if key and data.name_key(r.insured_name) == key]
        earlier = []
        for s in db.scalars(select(Submission).where(Submission.id < submission_id)):
            if s.extraction and key and data.name_key(facts.value(s.extraction, s.corrections, "insured_name")) == key:
                earlier.append({"submission": s.id, "status": "decided" if s.status == "decided" else "in progress", "received": s.received_at.date().isoformat(),
                                "broker": facts.value(s.extraction, s.corrections, "broker_company")})
    return {"searched_for": name, "policy_records": records, "earlier_submissions": earlier}
