"""Stand-ins for Tarnfield's own systems. All content is invented."""
import json
import re
from pathlib import Path

GUIDE = json.loads((Path(__file__).parent / "appetite_guide.json").read_text(encoding="utf-8"))

# Records already in the policy system before our first submission arrives.
POLICY_SEED = [
    {"ref": "TC-2023-04417", "insured_name": "Harlan Paper Goods Inc", "status": "Active policy", "broker": "Keystone Risk Partners",
     "detail": {"line": "Property and general liability", "renews": "2027-06-01"}},
    {"ref": "TC-2025-08120", "insured_name": "Bluestem Hospitality Group LLC", "status": "Declined 2025-09-14", "broker": "Prairie State Brokers",
     "detail": {"reason": "Repeated kitchen fire losses"}},
    {"ref": "TC-2024-01933", "insured_name": "Orchard Lane Offices LP", "status": "Policy lapsed 2025-11-30", "broker": "Summit & Vale Insurance Services",
     "detail": {"reason": "Moved to another carrier at renewal, no losses"}},
]

# Hazard grades by city: low, moderate or high.
_HAZARD = {
    "oklahoma city,ok": ("high", "low", "moderate"), "tulsa,ok": ("high", "moderate", "low"),
    "wichita,ks": ("high", "low", "low"), "omaha,ne": ("high", "moderate", "low"),
    "dallas,tx": ("high", "low", "low"), "fort worth,tx": ("high", "low", "low"), "houston,tx": ("high", "high", "low"),
    "denver,co": ("high", "low", "moderate"), "boulder,co": ("moderate", "moderate", "high"),
    "nashville,tn": ("moderate", "moderate", "low"), "st. louis,mo": ("moderate", "moderate", "low"),
    "charleston,sc": ("high", "high", "low"), "des moines,ia": ("moderate", "moderate", "low"),
    "phoenix,az": ("low", "low", "moderate"),
}
_BY_STATE = {"TX": ("moderate", "low", "low"), "OK": ("high", "low", "low"), "KS": ("high", "low", "low"),
             "NE": ("high", "low", "low"), "CO": ("moderate", "low", "moderate"), "AZ": ("low", "low", "moderate")}


def hazards(city: str, state: str) -> dict:
    key = f"{city.strip().lower()},{state.strip().lower()}"
    level = "city" if key in _HAZARD else "state"
    wind, flood, fire = _HAZARD.get(key) or _BY_STATE.get(state.strip().upper(), ("low", "low", "low"))
    return {"city": city, "state": state, "wind_hail": wind, "flood": flood, "wildfire": fire, "graded_at": level}


_STOP = {"the", "and", "for", "with", "are", "our", "that", "this", "any", "what", "not", "does", "from"}


def _words(text: str) -> set[str]:
    return {w[:6] for w in re.findall(r"[a-z]{3,}", text.lower()) if w not in _STOP}


def search_guide(query: str, limit: int = 4) -> list[dict]:
    """Rank guide sections by shared words; titles count double. A section number also works."""
    exact = [s for s in GUIDE["sections"] if s["id"] in re.findall(r"\d\.\d", query)]
    q = _words(query)
    scored = [(len(q & _words(s["text"])) + 2 * len(q & _words(s["title"])), s) for s in GUIDE["sections"]]
    ranked = [s for score, s in sorted(scored, key=lambda x: -x[0]) if score and s not in exact]
    return (exact + ranked)[:limit]


_SUFFIX = {"inc", "llc", "ltd", "lp", "co", "corp", "company", "corporation", "incorporated", "the", "limited"}


def name_key(name: str) -> str:
    return " ".join(w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in _SUFFIX)
