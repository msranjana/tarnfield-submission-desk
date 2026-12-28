"""The facts of a submission: what the reader found, with any human corrections on top."""
import re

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
            "expiring_premium", "loss_runs", "locations"}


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


def schedule_total(extraction: dict) -> float | None:
    """Sum of the location schedule. None when any location has no value at all."""
    totals = []
    for loc in extraction["locations"]:
        parts = [money(loc[k]) for k in ("building_value", "contents_value", "business_income_value")]
        if all(p is None for p in parts):
            return None
        totals.append(sum(p or 0 for p in parts))
    return sum(totals) if totals else None


def tiv(extraction: dict, corrections: dict) -> float | None:
    """A human correction wins. Otherwise use the higher figure, so a conflict never hides exposure."""
    if "total_insured_value" in corrections:
        return money(corrections["total_insured_value"]["value"])
    figures = [f for f in (money(value(extraction, corrections, "total_insured_value")),
                           schedule_total(extraction)) if f]
    return max(figures) if figures else None


def losses(extraction: dict, corrections: dict) -> dict:
    rows = extraction["losses"]
    paid = sum(money(r["paid"]) or 0 for r in rows)
    reserved = sum(money(r["reserved"]) or 0 for r in rows)
    history = extraction["loss_history"]
    years = int(money(history["years_covered"]) or 0)
    premium = money(value(extraction, corrections, "expiring_premium"))
    out = {"loss_runs": "provided" if "loss_runs" in corrections else history["status"], "years_covered": years,
           "claims": len(rows), "paid": paid, "reserved": reserved, "incurred": paid + reserved,
           "open_claims": sum(r["status"].lower() == "open" for r in rows)}
    if out["loss_runs"] != "provided" and not rows:
        # Zeros here would read as proof of a clean record.
        for key in ("claims", "paid", "reserved", "incurred", "open_claims"):
            out[key] = None
        out["note"] = "Unknown: no carrier loss runs were received"
    if premium and years and out["claims"] is not None:
        out["approx_loss_ratio"] = round((paid + reserved) / (premium * years), 2)
        out["loss_ratio_note"] = "Uses the expiring premium for every year, so treat it as a rough guide"
    return out
