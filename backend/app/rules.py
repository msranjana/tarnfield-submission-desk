"""Checks that must not depend on a model: appetite limits, open items and quoting authority."""
import re

from standins.data import GUIDE

from . import facts

L = GUIDE["limits"]
usd = lambda n: f"${n:,.0f}"


def appetite_checks(x: dict, corrections: dict, business_class: str | None = None) -> list[dict]:
    """Each check is pass, refer, decline or unknown, with the guide section it comes from."""
    out = []

    def add(id, label, status, detail, section):
        out.append({"id": id, "label": label, "status": status, "detail": detail, "section": section})

    locations = facts.rows(x, corrections, "locations")
    states = sorted({l["state"].strip().upper() for l in locations if l["state"].strip()})
    outside = [s for s in states if s not in L["licensed_states"]]
    if outside:
        add("territory", "Territory", "decline", f"Location in {', '.join(outside)}, where Tarnfield is not licensed", "1.1")
    elif states:
        add("territory", "Territory", "pass", f"All locations in licensed states ({', '.join(states)})", "1.1")
    else:
        add("territory", "Territory", "unknown", "No locations found", "1.1")

    if business_class:
        c = GUIDE["classes"].get(business_class, GUIDE["classes"]["other_unclear"])
        status = {"acceptable": "pass", "refer": "refer", "prohibited": "decline"}[c["appetite"]]
        add("class", "Class of business", status, c["label"], c["section"])

    tiv = facts.tiv(x, corrections)
    if tiv is None:
        add("tiv", "Total insured value", "unknown", "No total could be established", "3.1")
    else:
        status = "decline" if tiv > L["tiv_max"] else "refer" if tiv > L["tiv_refer"] else "pass"
        note = {"decline": f"above the {usd(L['tiv_max'])} maximum",
                "refer": f"above {usd(L['tiv_refer'])}, needs a senior underwriter",
                "pass": f"within {usd(L['tiv_refer'])}"}[status]
        add("tiv", "Total insured value", status, f"{usd(tiv)}, {note}", "3.1")

    revenue = facts.money(facts.value(x, corrections, "annual_revenue"))
    if revenue is None:
        add("revenue", "Size of business", "unknown", "Revenue not stated", "1.2")
    else:
        ok = L["revenue_min"] <= revenue <= L["revenue_max"]
        add("revenue", "Size of business", "pass" if ok else "refer",
            f"Revenue {usd(revenue)}, {'within' if ok else 'outside'} the target range", "1.2")

    loss = facts.losses(x, corrections)
    if loss["loss_runs"] != "provided" and not loss["claims"]:
        add("losses", "Claims history", "unknown", "No carrier loss runs", "4.2")
    else:
        n = loss["incurred"]
        status = ("decline" if n > L["incurred_max"] else
                  "refer" if n > L["incurred_refer"] or loss["claims"] >= L["claims_refer"] else "pass")
        plural = "claim" if loss["claims"] == 1 else "claims"
        add("losses", "Claims history", status, f"{usd(n)} incurred across {loss['claims']} {plural}", "4.1")

    dated = [(facts.year(l["year_built"]), l) for l in locations]
    old = [f"{l['city']} ({y})" for y, l in dated if y and y < L["oldest_year"]]
    if old:
        add("age", "Age of buildings", "refer", f"Built before {L['oldest_year']}: {', '.join(old)}", "3.2")
    elif not dated or any(y is None for y, _ in dated):
        add("age", "Age of buildings", "unknown", "Year built missing for at least one location", "3.2")
    else:
        add("age", "Age of buildings", "pass", f"Oldest built {min(y for y, _ in dated)}", "3.2")

    frame = [l["city"] for l in locations
             if "frame" in l["construction"].lower() and not l["sprinklered"].lower().startswith("y")
             and sum(facts.money(l[k]) or 0 for k in ("building_value", "contents_value", "business_income_value"))
             > L["frame_unsprinklered_max"]]
    if frame:
        add("frame", "Construction and protection", "refer",
            f"Frame, no confirmed sprinklers, above {usd(L['frame_unsprinklered_max'])}: {', '.join(frame)}", "3.3")
    elif locations and all(l["construction"].strip() for l in locations):
        add("frame", "Construction and protection", "pass", "No large unsprinklered frame buildings", "3.3")
    else:
        add("frame", "Construction and protection", "unknown", "Construction missing for at least one location", "3.3")

    gl = facts.money(facts.value(x, corrections, "gl_occurrence_limit"))
    if gl is None:
        add("gl", "GL limit", "unknown", "Limit not stated", "5.1")
    else:
        ok = gl <= L["gl_occurrence_max"]
        add("gl", "GL limit", "pass" if ok else "refer", f"{usd(gl)} per occurrence requested", "5.1")
    return out


def open_items(x: dict, corrections: dict, documents: list[dict]) -> list[dict]:
    """What an assistant has to settle. Anything the agents found and proved is not listed."""
    items = []

    def add(id, kind, field, label, detail, options=()):
        items.append({"id": id, "kind": kind, "field": field, "label": label, "detail": detail,
                      "options": list(options), "state": "open", "resolution": None})

    def changed(key, label, now):
        """New documents disagree with what a person settled earlier, so ask again rather than pick one."""
        c = corrections[key]
        seen = facts.tiv_saw(x, corrections) if key == "total_insured_value" else facts.saw(x, key)
        if c.get("saw") is None or c["saw"] == seen or not seen or (key != "total_insured_value" and now and now.strip() == c["value"]):
            return
        if key == "total_insured_value":
            figures = {facts.money(now), facts.schedule_total(x, corrections)} - {None, 0}
            if not figures or all(abs(n - facts.money(c["value"])) <= 0.01 * n for n in figures):
                return
            now = usd(max(figures))
        elif key in facts.MONEY and facts.money(now) == facts.money(c["value"]):
            return
        add(f"changed:{key}", "conflict", key, label, f"{c['by']} settled this, but the submission now says something different",
            [{"value": c["value"], "source": f"Settled by {c['by']}"}, {"value": now, "source": "Latest documents and schedule"}]
            if key in facts.FIELDS else [])

    for d in documents:
        if d["problem"]:
            add(f"doc:{d['id']}", "unreadable", None, d["filename"], d["problem"])

    for field, (label, required) in facts.FIELDS.items():
        if field in corrections:
            changed(field, label, x["fields"][field]["value"])
            continue
        f = x["fields"][field]
        if not f["value"]:
            if required and not (field == "total_insured_value" and facts.schedule_total(x, corrections)):
                add(f"field:{field}", "missing", field, label, "Not found in any document")
        elif not f["verified"]:
            add(f"field:{field}", "unverified", field, label,
                "The agent gave this value, but its quote was not found in the document",
                [{"value": f["value"], "source": "Agent, not proven"}])

    if "total_insured_value" not in corrections:
        stated, summed = facts.money(x["fields"]["total_insured_value"]["value"]), facts.schedule_total(x, corrections)
        if stated and summed and abs(stated - summed) > 0.01 * max(stated, summed):
            items[:] = [i for i in items if i["field"] != "total_insured_value"]
            add("conflict:tiv", "conflict", "total_insured_value", "Total insured value",
                f"The stated total and the location schedule differ by {usd(abs(stated - summed))}",
                [{"value": usd(stated), "source": "Stated total"}, {"value": usd(summed), "source": "Sum of location schedule"}])

    starts = facts.value(x, corrections, "effective_date").strip()
    if re.fullmatch(r"\d{4}-\d\d-\d\d", starts) and starts < facts.today().isoformat():
        add("past_date", "warning", "effective_date", "Effective date", f"Cover was due to start on {starts}, which has already passed")

    for kind, label in (("locations", "Schedule of locations"), ("losses", "Claims"), ("loss_history", "Carrier loss runs")):
        if kind in corrections:
            changed(kind, label, "")

    history = facts.history(x, corrections)
    if "loss_runs" not in corrections:
        years = int(facts.money(history["years_covered"]) or 0)
        if history["status"] != "provided":
            add("loss_runs", "missing", "loss_runs", "Carrier loss runs",
                f"The broker says there are no losses, but sent no loss runs. Carrier loss runs for the last {L['loss_run_years']} years are needed" if history["status"] == "stated_none"
                else f"No loss runs were sent. Carrier loss runs for the last {L['loss_run_years']} years are needed")
        elif not history["verified"] and not history.get("by"):
            add("loss_runs", "unverified", "loss_runs", "Carrier loss runs",
                "The agent found loss runs, but its quote was not found in the document")
        elif years < L["loss_run_years"]:
            add("loss_runs", "missing", "loss_runs", "Carrier loss runs",
                f"Loss runs cover {years} years. The guide requires {L['loss_run_years']}")

    locations, losses = facts.rows(x, corrections, "locations"), facts.rows(x, corrections, "losses")
    if not locations:
        add("locations", "missing", "locations", "Schedule of locations", "No locations were found")
    for n, l in enumerate(locations, 1):
        gaps = [name for key, name in (("year_built", "year built"), ("construction", "construction"),
                                       ("sprinklered", "sprinklers")) if not l[key].strip()]
        place = ", ".join(p for p in (l["address"], l["city"] if l["city"].lower() not in l["address"].lower() else "") if p) or f"Location {n}"
        if gaps:
            add(f"location:{n}", "missing", None, place, f"Missing {', '.join(gaps)}")
        elif not l["verified"] and not l.get("by"):
            add(f"location:{n}", "unverified", None, place, "This row could not be matched to the document")
    for n, r in enumerate(losses, 1):
        if not r["verified"] and not r.get("by"):
            add(f"loss:{n}", "unverified", None, f"Claim dated {r['date'] or 'unknown'}",
                "This claim could not be matched to the document")
    if x["unusual_text"]:
        add("unusual", "warning", None, "Unusual text in a document", x["unusual_text"])
    return items


def carry_over(old: list[dict], new: list[dict]) -> list[dict]:
    """Keep earlier human resolutions when the list is rebuilt, if the item is unchanged."""
    same = lambda i: (i["id"], i["label"], i["detail"])
    before = {same(i): i for i in old if i["state"] != "open"}
    ids = {i["id"] for i in new}
    # An underwriter's question is not something the documents can show as missing, so it always stays.
    return [before.get(same(i), i) for i in new] + [i for i in old if i["kind"] == "question" and i["id"] not in ids]


def after_correction(old: list[dict], new: list[dict], by: dict) -> list[dict]:
    """The list after a person corrects a value: what the correction fixed stays visible as settled."""
    out, ids = carry_over(old, new), {i["id"] for i in new}
    gone = [i for i in old if i["id"] not in ids and i["kind"] != "question"]
    return out + [i if i["state"] == "resolved" else {**i, "state": "resolved", "resolution": {"value": "", **by}} for i in gone]


def guarded_recommendation(suggested: str, checks: list[dict]) -> tuple[str, list[str]]:
    """The recommendation can be made more cautious by a rule, never less."""
    order = {"quote": 0, "refer": 1, "decline": 2}
    worst = "quote"
    for c in checks:
        if c["status"] in ("refer", "decline") and order[c["status"]] > order[worst]:
            worst = c["status"]
    if order[worst] <= order[suggested]:
        return suggested, []
    return worst, [f"{c['label']}: {c['detail']} (guide {c['section']})" for c in checks if c["status"] == worst]


def quote_block(persona: dict, x: dict | None, corrections: dict, checks: list[dict]) -> str | None:
    """Why this person may not quote, or None if they may."""
    if x is None:
        return "There is no confirmed insured value, so a quote cannot be authorised here"
    tiv = facts.tiv(x, corrections)
    if tiv is None:
        return "The total insured value is not known"
    if tiv > persona["authority"]:
        return f"The insured value is {usd(tiv)}. Your authority is {usd(persona['authority'])}"
    if persona["role"] == "senior":
        return None
    named = lambda status: ", ".join(c["label"].lower() for c in checks if c["status"] == status)
    if named("decline"):
        return f"Outside the appetite guide ({named('decline')}). Only a senior underwriter can quote this"
    if named("refer"):
        return f"The appetite guide asks for referral ({named('refer')}). Only a senior underwriter can quote this"
    if not any(c["id"] == "class" for c in checks):
        return "No agent has checked the class of business. Only a senior underwriter can quote this"
    return None
