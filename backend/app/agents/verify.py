"""Check the reader's evidence. A value is verified only if its quote is really in the document
and the quote really contains the value."""
import re

from .. import facts
from .definitions import Reading


def _norm(text: str) -> str:
    text = text.lower().translate(str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-"}))
    return re.sub(r"[\s|]+", " ", text).strip()


def locate(quote: str, doc: str, loc: str, docs: dict[str, list[dict]]) -> str | None:
    """The location where the quote appears: the cited one if right, else anywhere in that document."""
    q = _norm(quote)
    if len(q) < 2:
        return None
    segments = docs.get(doc, [])
    for s in sorted(segments, key=lambda s: s["loc"] != loc):
        if q in _norm(s["text"]):
            return s["loc"]
    return None


MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def dated(value: str, text: str) -> bool:
    """Is this date in the text, however it is written? A value that is not a full date is not checked."""
    m = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", value.strip())
    if not m:
        return True
    want = tuple(int(n) for n in m.groups())
    full = lambda y: y + 2000 if y < 100 else y
    found = {(int(y), int(mo), int(d)) for y, mo, d in re.findall(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", text)}
    found |= {(full(int(y)), int(mo), int(d)) for mo, d, y in re.findall(r"(?<![\d/.-])(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d\d)(?!\d)", text)}
    if found:
        return want in found
    numbers = [int(n) for n in re.findall(r"\d+", text)]
    return (want[2] in numbers and (want[0] in numbers or want[0] % 100 in numbers)
            and MONTHS[want[1] - 1:want[1]] != [] and MONTHS[want[1] - 1] in text.lower())


def supported(field: str, value: str, quote: str) -> bool:
    """For money, the quote must contain the same amount. For dates, the same date."""
    if field in facts.MONEY:
        wanted = facts.money(value)
        found = [facts.money(m) for m in re.findall(r"\d[\d,]*\.?\d*\s*(?:million|mm|m|thousand|k)?\b", quote.lower())]
        return wanted is not None and wanted in found
    if field == "effective_date":
        return dated(value, quote)
    if field in ("operations", "mailing_address"):
        return True     # a summary or a reformatted address; the quote is there for a person to compare
    return _norm(value) in _norm(quote)


def check(reading: Reading, docs: dict[str, list[dict]]) -> dict:
    raw = reading.model_dump()
    out = {k: raw[k] for k in ("documents", "locations", "losses", "loss_history", "unusual_text")}
    for item in [raw[f] for f in facts.FIELDS] + out["locations"] + out["losses"] + [out["loss_history"]]:
        item["doc"], item["loc"] = item["doc"].strip("[] "), item["loc"].strip("[] ")
    out["fields"] = {}
    for field in facts.FIELDS:
        f = raw[field]
        found = locate(f["quote"], f["doc"], f["loc"], docs) if f["value"] else None
        f["verified"] = bool(found) and supported(field, f["value"], f["quote"])
        f["loc"] = found or f["loc"]
        out["fields"][field] = f
    for row in out["locations"] + out["losses"]:
        found = locate(row["quote"], row["doc"], row["loc"], docs)
        row["loc"] = found or row["loc"]
        row["verified"] = bool(found) and _row_supported(row, found, docs)
    h = out["loss_history"]
    found = locate(h["quote"], h["doc"], h["loc"], docs)
    h["loc"], h["verified"] = found or h["loc"], bool(found)
    return out


def _row_supported(row: dict, loc: str, docs: dict) -> bool:
    """Every amount, year built and claim date in the row must appear at the cited place. Amounts may be in thousands."""
    text = next(s["text"] for s in docs[row["doc"]] if s["loc"] == loc)
    present = {facts.money(m) for m in re.findall(r"\d[\d,]*\.?\d*\s*(?:million|mm|m|k)?\b", text.lower())}
    keys = ("building_value", "contents_value", "business_income_value", "paid", "reserved")
    amounts = [a for a in (facts.money(row.get(k)) for k in keys) if a]
    built = facts.year(row.get("year_built"))
    return (all(a in present or a / 1000 in present for a in amounts) and (not built or str(built) in text)
            and dated(row.get("date", ""), text))
