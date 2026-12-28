import pytest

from app import documents, facts, rules
from app.agents import verify
from app.agents.definitions import Reading
from conftest import CASES, perfect_reading
from standins import data

FILES = ["Application.pdf", "Schedule of locations.xlsx", "Loss runs.pdf"]


def read(key, change=lambda r: r):
    from app import inbox
    docs = {f"D{n}": documents.parse(name, inbox.sample_files(key, [name])[0][1])["segments"] for n, name in enumerate(FILES, 1)}
    return verify.check(Reading(**change(perfect_reading(key, FILES))), docs)


@pytest.mark.parametrize("text,amount", [("$1,250,000", 1250000), ("1.25M", 1250000), ("$1M / $2M", 1e6), ("$450k", 450000),
                                         ("2 million", 2e6), ("", None), ("n/a", None), ("$1,000,000 per occurrence", 1e6)])
def test_money(text, amount):
    assert facts.money(text) == amount


def test_true_evidence_is_verified():
    x = read("01-ridgeline")
    assert all(f["verified"] for f in x["fields"].values())
    assert all(r["verified"] for r in x["locations"] + x["losses"])


def change_field(field, **new):
    def change(r):
        r[field] = r[field] | new
        return r
    return change


@pytest.mark.parametrize("change", [
    change_field("annual_revenue", quote="Annual revenue $99,000,000"),              # invented quote
    change_field("annual_revenue", value="$83,000,000"),                             # real quote, wrong value
    change_field("annual_revenue", quote="", loc=""),                                # no evidence at all
    change_field("annual_revenue", doc="D9"),                                        # document that does not exist
])
def test_false_evidence_is_caught(change):
    assert not read("01-ridgeline", change)["fields"]["annual_revenue"]["verified"]


def test_wrong_page_is_corrected():
    f = read("01-ridgeline", change_field("annual_revenue", loc="p7"))["fields"]["annual_revenue"]
    assert f["verified"] and f["loc"] == "p1"


def test_wrong_location_value_is_caught():
    def change(r):
        r["locations"][0]["building_value"] = "9999999"
        return r
    x = read("01-ridgeline", change)
    assert not x["locations"][0]["verified"] and x["locations"][1]["verified"]


def status(checks):
    return {c["id"]: c["status"] for c in checks}


@pytest.mark.parametrize("key,business_class,expected", [
    ("01-ridgeline", "light_manufacturing", {"tiv": "pass", "class": "pass", "losses": "pass", "age": "pass"}),
    ("03-verdant", "recycling_waste", {"class": "decline"}),
    ("04-meridian", "commercial_real_estate", {"tiv": "refer"}),
    ("06-greatplains", "woodworking", {"class": "refer", "losses": "refer", "age": "refer"}),
])
def test_appetite(key, business_class, expected):
    got = status(rules.appetite_checks(read(key), {}, business_class))
    assert {k: got[k] for k in expected} == expected


def test_unlicensed_state_and_too_large():
    def change(r):
        r["locations"][0] |= {"state": "FL", "building_value": "80,000,000"}
        return r
    got = status(rules.appetite_checks(read("01-ridgeline", change), {}))
    assert got["territory"] == "decline" and got["tiv"] == "decline"


def test_conflicting_totals_use_the_higher_figure():
    x = read("05-stonebrook")
    assert facts.tiv(x, {}) == 12_350_000
    assert "conflict:tiv" in [i["id"] for i in rules.open_items(x, {}, [])]
    assert facts.tiv(x, {"total_insured_value": {"value": "$9,800,000"}}) == 9_800_000


def test_rules_only_make_a_recommendation_more_cautious():
    checks = [{"status": "refer", "label": "L", "detail": "d", "section": "1"}]
    assert rules.guarded_recommendation("quote", checks)[0] == "refer"
    assert rules.guarded_recommendation("decline", checks)[0] == "decline"
    assert rules.guarded_recommendation("quote", [])[0] == "quote"


def test_unreadable_files():
    assert "damaged" in documents.parse("x.pdf", b"not a pdf")["problem"]
    from app import inbox
    assert "scan" in documents.parse("s.pdf", inbox.sample_files("10-oldmill-scan", ["Scan_0042.pdf"])[0][1])["problem"]
    with pytest.raises(documents.UnsupportedFile):
        documents.parse("run.exe", b"MZ")


def test_highlight_finds_the_words():
    from app import inbox
    content = inbox.sample_files("01-ridgeline", ["Application.pdf"])[0][1]
    boxes = documents.highlight(content, 1, "$38,000,000")
    assert len(boxes) == 1 and 0 < boxes[0]["top"] < 100
    assert documents.highlight(content, 1, "not on this page") == []


def test_wrapped_table_cell_stays_in_its_row():
    from app import inbox
    content = inbox.sample_files("01-ridgeline", ["Loss runs.pdf"])[0][1]
    row = "2024-03-14 | Property | Water damage from a burst sprinkler pipe | $18,400 | $0 | Closed"
    assert row in documents.parse("l.pdf", content)["segments"][0]["text"]
    assert documents.highlight(content, 1, row)


def test_missing_loss_runs_are_not_reported_as_zero_claims():
    x = read("01-ridgeline")
    x["losses"], x["loss_history"] = [], {"status": "stated_none", "years_covered": "", "verified": False}
    assert facts.losses(x, {})["claims"] is None and facts.losses(x, {})["incurred"] is None
    assert status(rules.appetite_checks(x, {}))["losses"] == "unknown"


def test_stand_ins():
    assert data.name_key("Ridgeline Precision Components, Inc.") == data.name_key("Ridgeline Precision Components Inc")
    assert data.search_guide("lithium battery recycling")[0]["id"] == "2.3"
    assert data.search_guide("section 4.1")[0]["id"] == "4.1"
