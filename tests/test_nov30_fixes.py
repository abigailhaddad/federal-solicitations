"""Fixes from the 2026-11-30 review of the RFP Watch posts, one test per problem."""
import json
import re
from pathlib import Path

from solicitations import digest, email, site
from solicitations.site import T

POST = json.loads((Path(__file__).resolve().parent.parent / "data/posts/2026-11-16.json").read_text())
VALUES = {r["notice_id"]: r for r in POST["lists"]["stated_value"]}
FDIC_COMMERCIAL = ("Services may involve portfolios exceeding 10,000 assets and approximately $25 billion in aggregate "
                   "book value.")
FDIC_RESIDENTIAL = "portfolios that may exceed 10,000 loans and approximately $10 billion in aggregate book value."
SRS_INVENTORY = "Anticipate approximately 800-1000 material IDs valued at about $800M in inventory."
CEILING = ("The maximum value for MDE-NG is $40,000,000,000 in the aggregate across all MDE-NG IDIQ contracts and all "
           "SGs for the entire contract period, including all options.")


def row(nid, value, quote, **kw):
    return {"notice_id": nid, "title": nid, "agency": "A", "sub_tier": "B", "office": "C", "stated_value": value,
            "stated_value_quote": quote, "sam_link": f"https://sam.gov/opp/{nid}/view"} | kw


def test_asset_portfolio_and_inventory_values_are_not_the_work():
    for q in (FDIC_COMMERCIAL, FDIC_RESIDENTIAL, SRS_INVENTORY):
        assert not digest.describes_the_work({"stated_value_quote": q}), q
    for q in (CEILING, "The ceiling of the IDIQ is $950M.", "The estimated construction magnitude is over $1,000,000,000.",
              "Hawaii MATOC, anticipated value of this acquisition is $99,000,000.00"):
        assert digest.describes_the_work({"stated_value_quote": q}), q
    # the real rows from the 2026-11-16 post
    sent = [r for r in POST["lists"]["largest_values"] if not digest.describes_the_work(r)]
    assert {r["stated_value"] for r in sent} == {"approximately $25 billion", "approximately $10 billion", "about $800M"}


def test_largest_values_keep_only_the_work_but_stated_values_keep_everything():
    sol = [row("mde", "$40,000,000,000", CEILING), row("tinker", "$950M", "The ceiling of the IDIQ is $950M."),
           row("fdic", "approximately $25 billion", FDIC_COMMERCIAL)]
    ss = [row("srs", "about $800M", SRS_INVENTORY)]
    post = digest.build(sol, ss, [], {}, [], "2026-11-16", "2026-11-23")
    assert [n["notice_id"] for n in post["lists"]["largest_values"]] == ["mde", "tinker"]
    assert {n["notice_id"] for n in post["lists"]["stated_value"]} == {"mde", "tinker", "fdic", "srs"}
    lv, _ = email.email_largest(post)
    assert all(n["notice_id"] in ("mde", "tinker") for n in lv)
    assert "book value" in T["largest_note"] and "inventory" in T["largest_note"]


def test_a_pick_states_its_deadline_once():
    # every "why" in the 2026-11-16 post restated the deadline that the page and email already show
    for x in POST["picks"]:
        d = x["notice"]["response_deadline"]
        why = digest.drop_deadline_sentences(x["why"], d)
        assert d[:10] not in why, why
        assert why and why in x["why"]
    w = "VA has contracted with First Databank since 2006. The RFI closes 2026-11-25."
    assert digest.drop_deadline_sentences(w, "2026-11-25T17:00:00-05:00") == "VA has contracted with First Databank since 2006."
    assert digest.drop_deadline_sentences("Responses are due December 8.", "2026-12-08T10:00:00") == \
        "Responses are due December 8."                                      # nothing else left: kept
    assert digest.drop_deadline_sentences("Awarded in December 2023. Due Dec 8.", "2026-12-08") == "Awarded in December 2023."
    # in the email body, a pick's deadline appears once, in plain form
    p = {**POST, "picks": [{**x, "why": digest.drop_deadline_sentences(x["why"], x["notice"]["response_deadline"])}
                           for x in POST["picks"]]}
    body = email.body(p)
    picks_part = re.sub(r"\]\([^)]*\)", "]", body.split("## " + T["email_sole_heading"])[0])   # links left out
    assert not re.search(r"\b20\d\d-\d\d-\d\d\b", picks_part)
    top = body.split("## " + T["email_also_heading"])[0]
    assert top.count(site.date_label("2026-12-08")) == 1, top


def test_about_page_and_homepage_name_the_same_scope():
    assert "services and construction" in site.TAGLINE
    assert "services and construction solicitations" in site.about_page()
    assert "services solicitations" not in re.sub(r"services and construction solicitations", "", site.about_page())
