"""The facts of a submission: what the reader found, with any human corrections on top."""
import re
from datetime import date

# field -> (label, required before a quote)
FIELDS = {
    "insured_name": ("Insured", True),
    "mailing_address": ("Mailing address", False),
    "operations": ("Operations", True),
    "years_in_business": ("Years in business", False),
    "annual_revenue": ("Annual revenue", True),
    "effective_date": ("Effective date", True),
    "total_insured_value": ("Total insured value", True),
    "gl_occurrence_limit": ("GL limit per occurrence", True),
    "current_carrier": ("Current carrier", False),
    "expiring_premium": ("Expiring premium", False),
    "broker_company": ("Broker", True),
    "broker_contact": ("Broker contact", False),
}
MONEY = {"annual_revenue", "total_insured_value", "gl_occurrence_limit", "expiring_premium"}
# Changing one of these after the analysis means the analyst must look again.
MATERIAL = {"insured_name", "operations", "annual_revenue", "total_insured_value", "gl_occurrence_limit",
            "expiring_premium", "loss_runs", "loss_history", "locations", "losses"}
# Columns of the two tables a person can correct.
ROWS = {"locations": ("address", "city", "state", "occupancy", "construction", "year_built", "sprinklered",
                      "building_value", "contents_value", "business_income_value"),
        "losses": ("date", "line", "cause", "paid", "reserved", "status")}
ROW_MONEY = {"building_value", "contents_value", "business_income_value", "paid", "reserved"}


def today() -> date:
    return date.today()


def blank() -> dict:
    """An empty reading, for a submission a person enters by hand."""
    none = {"doc": "", "loc": "", "quote": "", "verified": False}
    return {"documents": [], "fields": {f: {"value": "", **none} for f in FIELDS}, "locations": [], "losses": [],
            "loss_history": {"status": "missing", "years_covered": "", **none}, "unusual_text": "", "by_hand": True}


def money(text) -> float | None:
    """'$1,250,000', '1.25M' or '$1M / $2M' (first amount) -> number."""
    m = re.search(r"(\d[\d,]*\.?\d*)\s*(million|mm|m|thousand|k)?\b", str(text or "").lower())
    if not m:
        return None
    unit = {"million": 1e6, "mm": 1e6, "m": 1e6, "thousand": 1e3, "k": 1e3}.get(m[2], 1)
    return round(float(m[1].replace(",", "")) * unit, 2)


def year(text) -> int | None:
    m = re.search(r"\b(1[89]\d\d|20\d\d)\b", str(text or ""))
    return int(m[1]) if m else None


def value(extraction: dict, corrections: dict, field: str) -> str:
    if field in corrections:
        return corrections[field]["value"]
    return (extraction["fields"].get(field) or {}).get("value", "")


def rows(extraction: dict, corrections: dict, kind: str) -> list[dict]:
    """Locations or claims, as corrected by a person if they have been."""
    return corrections[kind]["rows"] if "rows" in corrections.get(kind, {}) else extraction[kind]


def history(extraction: dict, corrections: dict) -> dict:
    """What we know about loss runs. A person can confirm runs that the agents could not read."""
    if c := corrections.get("loss_history"):
        return {**extraction["loss_history"], "status": "provided", "years_covered": c["years"], "by": c["by"]}
    return extraction["loss_history"]


def saw(extraction: dict, key: str) -> str:
    """What the documents said, stored with each correction so that new documents saying otherwise are noticed."""
    if key in ROWS:
        plain = lambda k, v: str(money(v) or 0) if k in ROW_MONEY else str(v).strip().lower()
        keys = ("city", "year_built", "sprinklered", *sorted(ROW_MONEY)) if key == "locations" else ("date", *sorted(ROW_MONEY))
        return "; ".join(sorted("|".join(plain(k, r[k]) for k in keys if k in r) for r in extraction[key]))
    if key == "loss_history":
        h = extraction["loss_history"]
        return f"{h['status']} {h['years_covered']}"
    return extraction["fields"][key]["value"].strip() if key in FIELDS else ""


def material(corrections: dict) -> dict:
    """The corrections that change the risk, to tell whether the analyst has seen them."""
    return {k: c.get("rows") or c["value"] for k, c in corrections.items() if k in MATERIAL}


def schedule_total(extraction: dict, corrections: dict | None = None) -> float | None:
    """Sum of the location schedule. None when any location has no value at all."""
    totals = []
    for loc in rows(extraction, corrections or {}, "locations"):
        parts = [money(loc[k]) for k in ("building_value", "contents_value", "business_income_value")]
        if all(p is None for p in parts):
            return None
        totals.append(sum(p or 0 for p in parts))
    return sum(totals) if totals else None


def tiv_saw(extraction: dict, corrections: dict) -> str:
    """The figures a person was choosing between when they settled the total."""
    return f"{money(extraction['fields']['total_insured_value']['value'])} {schedule_total(extraction, corrections)}"


def tiv(extraction: dict, corrections: dict) -> float | None:
    """A human correction wins. Otherwise use the higher figure, so a conflict never hides exposure."""
    c = corrections.get("total_insured_value")
    if c and c.get("saw") in (None, tiv_saw(extraction, corrections)):
        return money(c["value"])
    figures = [f for f in (money(value(extraction, corrections, "total_insured_value")),
                           schedule_total(extraction, corrections)) if f]
    return max(figures) if figures else None


def losses(extraction: dict, corrections: dict) -> dict:
    claims = rows(extraction, corrections, "losses")
    paid = sum(money(r["paid"]) or 0 for r in claims)
    reserved = sum(money(r["reserved"]) or 0 for r in claims)
    runs = history(extraction, corrections)
    years = int(money(runs["years_covered"]) or 0)
    premium = money(value(extraction, corrections, "expiring_premium"))
    out = {"loss_runs": "provided" if "loss_runs" in corrections else runs["status"], "years_covered": years,
           "claims": len(claims), "paid": paid, "reserved": reserved, "incurred": paid + reserved,
           "open_claims": sum(r["status"].lower() == "open" for r in claims)}
    if out["loss_runs"] != "provided" and not claims:
        # Zeros here would read as proof of a clean record.
        for key in ("claims", "paid", "reserved", "incurred", "open_claims"):
            out[key] = None
        out["note"] = "Unknown: no carrier loss runs were received"
    if premium and years and out["claims"] is not None:
        out["approx_loss_ratio"] = round((paid + reserved) / (premium * years), 2)
        out["loss_ratio_note"] = "Uses the expiring premium for every year, so treat it as a rough guide"
    return out
