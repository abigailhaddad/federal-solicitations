"""2026-11-30 quality pass on the Nov 23–29 email (sent Dec 1): one test per rule in words.py, the email and the
subject. Examples are the ones that email actually had."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from solicitations import digest, email, opening, site, subject, words
from solicitations.config import CONFIG

# Every SAM.gov department and sub-tier name in the weeks of Nov 2–23 (the published tables).
SAM_NAMES = [
    "AGRICULTURE, DEPARTMENT OF", "COMMERCE, DEPARTMENT OF", "DEPT OF DEFENSE", "ENERGY, DEPARTMENT OF",
    "HEALTH AND HUMAN SERVICES, DEPARTMENT OF", "HOMELAND SECURITY, DEPARTMENT OF",
    "HOUSING AND URBAN DEVELOPMENT, DEPARTMENT OF", "INTERIOR, DEPARTMENT OF THE", "JUSTICE, DEPARTMENT OF",
    "LABOR, DEPARTMENT OF", "STATE, DEPARTMENT OF", "TRANSPORTATION, DEPARTMENT OF", "TREASURY, DEPARTMENT OF THE",
    "VETERANS AFFAIRS, DEPARTMENT OF", "INTERNATIONAL BOUNDARY AND WATER COMMISSION: US-MEXICO", "SENATE, THE",
    "UNITED STATES AGENCY FOR GLOBAL MEDIA, BBG", "ARMY AIR FORCE EXCHANGE SERVICE (AAFES)",
    "DEFENSE ADVANCED RESEARCH PROJECTS AGENCY  (DARPA)", "DEFENSE HEALTH AGENCY (DHA)", "DEPT OF THE AIR FORCE",
    "DEPT OF THE ARMY", "DEPT OF THE NAVY", "DEPT OF DEFENSE EDUCATION ACTIVITY (DODEA)", "FOOD AND DRUG ADMINISTRATION",
    "FEDERAL PRISON SYSTEM / BUREAU OF PRISONS", "FEDERAL PRISON INDUSTRIES, INC", "US COAST GUARD", "US CENSUS BUREAU",
    "US IMMIGRATION AND CUSTOMS ENFORCEMENT", "NATIONAL GEOSPATIAL-INTELLIGENCE AGENCY (NGA)",
    "UNIFORMED SERVICES UNIVERSITY OF THE HEALTH SCIENCES  (USUHS)", "THE UNITED STATES SENATE SERGEANT AT ARMS",
    "OFFICE OF SURFACE MINING, RECLAMATION AND ENFORCEMENT", "WASHINGTON HEADQUARTERS SERVICES (WHS)",
]


# ── names ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("dept,sub,want", [
    ("STATE, DEPARTMENT OF", "STATE, DEPARTMENT OF", "State Department"),
    ("DEPT OF DEFENSE", "DEPT OF THE NAVY", "Navy"),
    ("HEALTH AND HUMAN SERVICES, DEPARTMENT OF", "FOOD AND DRUG ADMINISTRATION", "Food and Drug Administration"),
    ("VETERANS AFFAIRS, DEPARTMENT OF", "VETERANS AFFAIRS, DEPARTMENT OF", "Department of Veterans Affairs"),
    ("DEPT OF DEFENSE", "DEFENSE HEALTH AGENCY (DHA)", "Defense Health Agency"),
    ("HOMELAND SECURITY, DEPARTMENT OF", "US COAST GUARD", "U.S. Coast Guard"),
])
def test_agency_names_are_plain(dept, sub, want):
    assert words.agency_name({"agency": dept, "sub_tier": sub}) == want


def test_a_sub_tier_that_needs_its_department_shows_the_department():
    # every department has an "Office of the Secretary": never shown alone, never a guessed parent
    assert words.agency_name({"agency": "TRANSPORTATION, DEPARTMENT OF", "sub_tier": "OFFICE OF THE SECRETARY"}) == \
        "Transportation Department"
    assert words.agency_name({"agency": "TREASURY, DEPARTMENT OF THE", "sub_tier": "DEPARTMENTAL OFFICES"}) == \
        "Treasury Department"
    assert words.agency_name({"agency": "INTERIOR, DEPARTMENT OF THE", "sub_tier": "DEPARTMENTAL OFFICES"}) == \
        "Interior Department"
    assert words.agency_name({"agency": "LABOR, DEPARTMENT OF",
                              "sub_tier": "OFFICE OF THE ASSISTANT SECRETARY FOR ADMINISTRATION AND MANAGEMENT"}) == \
        "Labor Department"


@pytest.mark.parametrize("raw", SAM_NAMES)
def test_no_sam_name_comes_out_in_capitals_or_with_its_comma_form(raw):
    out = words.agency_name({"agency": raw, "sub_tier": raw})
    assert out and ", DEPARTMENT" not in out.upper() and "DEPT" not in out.upper()
    assert not [w for w in out.replace(".", "").split() if w.isupper() and len(w) > 3], out
    assert not re.search(r"\([A-Z]+\)", out)


# ── codes ─────────────────────────────────────────────────────────────────

def test_naics_codes_become_their_industry_titles():
    assert words.naics_title("541511") == "Custom Computer Programming Services"
    assert words.naics_title("5132") == "Software Publishers"          # a 2022 four-digit code
    assert words.naics_title("511210") == "Software Publishers"        # a 2017 code dropped in 2022
    assert words.naics_title("999999") is None and words.naics_title(None) is None


def test_set_asides_lose_their_far_citations():
    for raw in CONFIG["plain"]["set_asides"]:
        assert "FAR" not in words.set_aside(raw)
    assert words.set_aside("No Set aside used") is None and words.set_aside(None) is None
    assert words.set_aside("Something New Set-Aside (FAR 19.99)") == "Something New Set-Aside"


# ── titles ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,want", [
    ("J041--FY27 TempTrak Monitoring", "FY27 TempTrak Monitoring"),
    ("Q403-RFP Medical Disability Examinations-Next Generation (MDE-NG)",
     "Medical Disability Examinations-Next Generation (MDE-NG)"),
    ("Request for Interested Manufacturers 1680-99-562-6745MH, Front ACTUATOR, P/N: MBEU205145",
     "Request for Interested Manufacturers, Front Actuator"),
    ("V--SD Ecological Services Office Relocation", "SD Ecological Services Office Relocation"),
    ("NSN 4710-01-262-0452 TUBE ASSEMBLY, METAL", "Tube Assembly, Metal"),
    ("ATLASSIAN SOFTWARE", "Atlassian Software"),
    ("Travis AFB MACC", "Travis AFB MACC"),
    ("NIH Multiple-Award CONSTRUCTION Contract (MACC)", "NIH Multiple-Award Construction Contract (MACC)"),
])
def test_titles_lose_codes_part_numbers_and_shouting(raw, want):
    assert words.clean_title(raw) == want


def test_a_long_title_is_cut_at_a_word_never_on_a_small_word():
    t = ("Y1JZ--Indefinite Delivery Indefinite Quantity (IDIQ) Design-Build & Construction Multiple Award Task Order "
         "Contract (MATOC) National VA Healthcare Construction for the Department of the whole country and more")
    out = words.clean_title(t)
    assert len(out) <= CONFIG["plain"]["title_max"] + 1 and out.endswith("…")
    last = out[:-1].split()[-1].lower()
    assert last not in CONFIG["plain"]["dangling_words"] and not out[:-1].endswith((",", "&", "-"))
    assert words.cut("plans an award to the incumbent for the work", 24) == "plans an award…"


# ── money ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,want", [
    ("$40,000,000,000", "$40 billion"), ("$7.5B", "$7.5 billion"), ("approximately $2.0B", "about $2 billion"),
    ("$110,000,000.00", "$110 million"), ("up to $25M per year", "up to $25 million per year"),
    ("$950K", "$950,000"), ("$63,550,000,000", "$63.6 billion"),
    ("$1,234,567", "$1.2 million"), ("$419.2M", "$419 million"), ("$315,700,000", "$316 million"),
    ("Between $380,000,000 - $600,000,000", "Between $380 million - $600 million"), ("$450,000.50", "$450,000.50"),
])
def test_dollar_figures_have_one_style_and_keep_their_qualifier(raw, want):
    assert words.money(raw) == want


# 2026-11-30 house rule for every Federal Data Stories newsletter: $10 million or more to the whole million; under
# that one decimal; $1 billion and up in billions with one decimal (2026-12-01). Half-up on the decimal value.
@pytest.mark.parametrize("x,want", [
    (9.94e6, "$9.9 million"), (9.95e6, "$10 million"), (10e6, "$10 million"), (10.4e6, "$10 million"),
    (10.5e6, "$11 million"), (135.6e6, "$136 million"), (5e6, "$5 million"), (4.7e6, "$4.7 million"),
    (999.4e6, "$999 million"), (999.5e6, "$1 billion"), (999.6e6, "$1 billion"), (1.05e9, "$1.1 billion"),
    (1.005e9, "$1 billion"), (1.2e9, "$1.2 billion"), (63.55e9, "$63.6 billion"), (264.834e9, "$264.8 billion"),
    (1_533_124_563, "$1.5 billion"), (2.2e9, "$2.2 billion"), (40e9, "$40 billion"), (-845.2e6, "-$845 million"),
    (1e6, "$1 million"),
])
def test_round_money_boundaries(x, want):
    assert words.round_money(x) == want


@pytest.mark.parametrize("text,ok", [
    ("$316 million", True), ("$315,700,000", True), ("$315,700,000.00", True),
    ("$315.7 million", False), ("$320 million", False), ("$315 million", False), ("$316M", True),
    ("$0.32 billion", False),
])
def test_money_problems_wants_the_house_rounding_or_the_exact_amount(text, ok):
    assert (words.money_problems(text, [315_700_000]) == []) is ok


def test_money_problems_boundaries():
    assert words.money_problems("$10 million", [9.95e6]) == []
    assert words.money_problems("$9.9 million", [9.95e6])               # 9.95 rounds up, half-up
    assert words.money_problems("$1 billion", [999.6e6]) == []
    assert words.money_problems("$1,000 million", [999.6e6])
    assert words.money_problems("$1.1 billion", [1.05e9]) == []
    assert words.money_problems("$1 billion", [1.05e9])
    assert words.money_problems("$1.5 billion", [1_533_124_563]) == []
    assert words.money_problems("$1.53 billion", [1_533_124_563])          # two decimals: not the house rounding
    assert words.money_problems("$950,000", [950_000]) == []               # under $1 million: old tolerance
    assert words.money_problems("$990,000", [950_000])


def test_money_keeps_the_amount():
    for raw in ("$40,000,000,000", "$7.5B", "approximately $2.0B", "$110,000,000.00", "$63,500,000,000"):   # no rounding needed
        (a, _), = digest.dollars(raw)
        (b, _), = digest.dollars(words.money(raw))
        assert a == b


# ── a pick's prose ────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,want", [
    ("IDEMIA NSS, LLC is named as the incumbent, and responses are still open.",
     "IDEMIA NSS, LLC is named as the incumbent."),
    ("The order covers operations and maintenance. Responses are still open.", "The order covers operations and maintenance."),
    ("The notice says CAE built the systems. The notice is still open for responses.", "The notice says CAE built the systems."),
    ("ASRC Federal Facilities Logistics, LLC holds the contract, and interested parties can still respond.",
     "ASRC Federal Facilities Logistics, LLC holds the contract."),
])
def test_responses_still_open_filler_is_removed(raw, want):
    assert words.tidy(raw) == want and not words.problems(words.tidy(raw))


def test_codes_and_slashes_are_removed():
    assert words.tidy("It will award under PSC DA10 using lowest price technically acceptable evaluation.") == \
        "It will award using lowest price technically acceptable evaluation."
    assert words.tidy("plans sole-source biometrics/facial recognition award") == \
        "Plans sole-source biometrics and facial recognition award"
    assert "F/A-18" in words.tidy("F/A-18 training")          # an aircraft, not a slash between words
    assert words.tidy("work (NAICS 541511) for x") == "Work for x"


def test_an_abbreviation_the_notice_spells_out_is_spelled_out():
    text = "U.S. Embassy in Guatemala’s International Narcotics and Law Enforcement Affairs (INL) section seeks"
    assert words.expand_acronyms("The embassy's INL section wants software.", text, "State Department") == \
        "The embassy's International Narcotics and Law Enforcement Affairs section wants software."
    # one it doesn't spell out is left, and reported
    assert words.expand_acronyms("CAE built thirteen TOFT systems.", text, "CAE") == "CAE built thirteen TOFT systems."
    assert words.unexplained("CAE built thirteen TOFT systems for EA-18G aircraft in Phase II.", "CAE") == ["TOFT"]


def test_digest_tidies_each_kept_pick_and_lists_unexplained_abbreviations():
    r = {"notice_id": "x", "title": "T", "agency": "DEPT OF DEFENSE", "sub_tier": "DEPT OF THE NAVY",
         "description": "NAWC Training Systems Division (TSD) seeks", "sole_source_intent": "CAE, USA"}
    p = digest.tidy_pick({"headline": "Navy plans award/option to CAE, USA.", "why": "The TSD plans it. TOFT kits. "
                          "Responses are still open.", "quote": "q", "notice": {}}, r)
    assert p["headline"] == "Navy plans award and option to CAE, USA"
    assert p["why"] == "The Training Systems Division plans it. TOFT kits."
    assert p["style_warnings"] == ["unexplained abbreviation: TOFT"]


def test_digest_prompt_states_the_rules_the_code_enforces():
    prompt = CONFIG["digest"]["prompt"]
    for rule in ("No codes", "still open", "No slashes", "$40 billion", "spell out an abbreviation"):
        assert rule in prompt


def test_the_model_sees_plain_names_and_no_codes():
    r = {"title": "J041--FY27 TempTrak Monitoring", "agency": "VETERANS AFFAIRS, DEPARTMENT OF",
         "sub_tier": "VETERANS AFFAIRS, DEPARTMENT OF", "office": "NETWORK CONTRACT OFFICE 8", "psc": "J041",
         "set_aside_sam": "Service-Disabled Veteran-Owned Small Business (SDVOSB) Set-Aside (FAR 19.14)",
         "response_deadline": "2026-12-04", "description": "d"}
    line = digest.line(0, r, "solicitation", "2026-12-01")
    assert "agency: Department of Veterans Affairs" in line and "J041" not in line and "FAR 19" not in line


# ── the email ─────────────────────────────────────────────────────────────

def test_no_email_has_raw_names_codes_filler_or_digit_dollars():
    for p in site.load_posts():
        b = email.body(p)
        assert not re.search(r"\b[A-Z]+, DEPARTMENT OF\b|\bDEPT OF\b", b)
        assert "NAICS" not in b and not re.search(r"\bPSC [A-Z0-9]", b) and "(FAR " not in b
        assert not words.FILLER.search(b), words.FILLER.search(b)
        assert not re.search(r"\$\d+(?:\.\d+)?[BM]\b", b) and "approximately $" not in b
        assert "Not listed here" not in b and "picked out above" not in b
        assert "--" not in re.sub(r"\(https?://[^)]*\)", "", b)
        assert "market research before a solicitation" in b.split("\n## ", 1)[0]   # "sources sought" explained once


def test_the_largest_values_are_in_words():
    p = json.loads(Path("data/posts/2026-11-23.json").read_text())
    b = email.body(p)
    assert "**$40 billion**" in b and "**$7.5 billion**" in b and "**about $2 billion**" in b
    assert "$40,000,000,000" not in b


# ── the subject ───────────────────────────────────────────────────────────

PICK = {"headline": "State Department plans sole-source biometrics and facial recognition award to incumbent IDEMIA",
        "why": "The State Department cites a proprietary dependency for an award to IDEMIA. IDEMIA NSS, LLC is the incumbent.",
        "quote": "q", "notice": {"title": "Integrated Biometrics System", "agency": "STATE, DEPARTMENT OF",
                                 "sub_tier": "STATE, DEPARTMENT OF", "sole_source_intent": "IDEMIA",
                                 "stated_value": "$7.5B", "notice_type": "Sources Sought"}}


@pytest.mark.parametrize("text,problem", [
    ("State Department plans IDEMIA award, week of November 23", "date"),
    ("State Department plans IDEMIA award in December", "date"),
    ("State Department plans 3 IDEMIA awards", "number"),
    ("State Department plans $9 billion IDEMIA award", "dollar figure"),
    ("State Department plans award to Thales", "name not in"),
    ("State Department plans biometrics/facial award", "character not allowed"),
    ("State Department plans massive IDEMIA award", "hype"),
    ("Why is State giving IDEMIA an award?", "character not allowed"),
])
def test_subject_checks(text, problem):
    assert any(problem in x for x in subject.check(text, PICK)), subject.check(text, PICK)


def test_subject_allows_what_the_pick_says():
    assert subject.check("State Department plans sole-source award to IDEMIA", PICK) == []
    assert subject.check("State Department plans $7.5 billion IDEMIA award", PICK) == []


def test_choose_takes_the_first_option_that_fits_and_passes():
    long = "State Department plans sole-source biometrics and facial recognition award to incumbent IDEMIA"
    text, down = subject.choose([long, "State Department plans award to Thales", "State Department picks IDEMIA"],
                                PICK, subject.room())
    assert text == "State Department picks IDEMIA"
    assert [d["value"] for d in down] == [long, "State Department plans award to Thales"]
    assert "longer than" in down[0]["reason"]


def test_subject_has_no_date_and_fits():
    p = {"picks": [PICK], "subject": {"text": "State Department plans sole-source award to IDEMIA"}}
    s = subject.subject(p)
    assert s == "RFP Watch: State Department plans sole-source award to IDEMIA" and len(s) <= subject.SUBJECT_MAX_CHARS


def test_without_a_stored_subject_the_headline_is_cut_at_a_word():
    s = subject.subject({"picks": [PICK]})
    assert s.startswith("RFP Watch: State Department plans") and s.endswith("…") and len(s) <= subject.SUBJECT_MAX_CHARS
    assert s[:-1].split()[-1].lower() not in CONFIG["plain"]["dangling_words"]


def test_a_stored_subject_that_fails_its_checks_is_not_used():
    s = subject.subject({"picks": [PICK], "subject": {"text": "State Department plans award, week of November 23"}})
    assert "week of" not in s and s.startswith("RFP Watch: State Department plans")


def test_a_headline_with_a_date_gives_the_name_alone():
    p = {"picks": [{**PICK, "headline": "Responses on IDEMIA award due December 11"}]}
    assert subject.subject(p) == "RFP Watch"


def test_a_week_with_no_picks_has_the_name_alone():
    assert subject.subject({"picks": []}) == "RFP Watch"
    assert subject.write({"picks": []})["source"] == "none"


def fake_client(options):
    def create(**kw):
        assert kw["model"] == subject.MODEL
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps({"options": options}))],
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=300))
    return SimpleNamespace(messages=SimpleNamespace(create=create))


def test_write_keeps_the_checked_option_and_its_cost():
    o = subject.write({"picks": [PICK]}, client=fake_client(["State Department plans award to Thales",
                                                             "State Department plans IDEMIA award"]))
    assert o["text"] == "State Department plans IDEMIA award" and o["source"] == "model"
    assert o["turned_down"][0]["value"] == "State Department plans award to Thales" and o["usage"]["cost_usd"] > 0


def test_write_falls_back_to_the_headline_when_the_call_fails():
    def boom(**kw):
        raise RuntimeError("no network")
    o = subject.write({"picks": [PICK]}, client=SimpleNamespace(messages=SimpleNamespace(create=boom)))
    assert o["source"] == "fallback" and o["text"].startswith("State Department plans") and o["problems"]


def test_the_email_makes_no_model_call(monkeypatch, capsys):
    import anthropic

    def no(*a, **k):
        raise AssertionError("the email must not call a model")
    monkeypatch.setattr(anthropic, "Anthropic", no)
    for f in sorted(Path("data/posts").glob("2026-*.json")):
        email.main([str(f), "--print"])
        first = capsys.readouterr().out.splitlines()[0]
        assert first.startswith("RFP Watch") and not subject.DATE.search(first) and len(first) <= 70


# ── the opening's checks (the Nov 23 opening was dropped by two of them) ──

def test_a_plural_possessive_is_a_name_in_the_notice():
    r = {"notice_id": "z", "title": "Sentinel facility", "agency": "DEPT OF THE ARMY", "sub_tier": "DEPT OF THE ARMY",
         "description": "The U.S. Army Corps of Engineers Los Angeles District seeks construction manager teams for a facility."}
    f = {"week": {"from": "2026-11-23", "through": "2026-11-29"}}
    s = {"text": "The Army Corps of Engineers' Los Angeles District seeks construction manager teams.",
         "sources": [{"notice": "N1", "quote": "Army Corps of Engineers Los Angeles District seeks construction"}]}
    assert opening.sentence_problems(s, f, {"N1": (r, "solicitation")}) == []


def test_a_day_month_date_in_the_notice_counts():
    r = {"notice_id": "z", "title": "Hoist training", "agency": "DEPT OF THE ARMY", "sub_tier": "DEPT OF THE ARMY",
         "description": "Training must be conducted on 7 December to 11 December 2026 due to aircraft availability."}
    f = {"week": {"from": "2026-11-23", "through": "2026-11-29"}}
    s = {"text": "The Army needs hoist training from December 7 to December 11.",
         "sources": [{"notice": "N1", "quote": "Training must be conducted on 7 December to 11 December 2026"}]}
    assert opening.sentence_problems(s, f, {"N1": (r, "solicitation")}) == []
    s["text"] = "The Army needs hoist training from December 8."
    assert any("date not in" in x for x in opening.sentence_problems(s, f, {"N1": (r, "solicitation")}))


def test_subject_dollar_figures_are_sent_in_the_house_rounding():
    pick = PICK | {"notice": PICK["notice"] | {"stated_value": "$419.2M"}}
    text, _ = subject.choose(["State Department plans $419.2M IDEMIA award"], pick, 70)
    assert text == "State Department plans $419 million IDEMIA award"
    assert any("dollar figure" in x for x in subject.check("State Department plans $420 million IDEMIA award", pick))
    assert subject.subject({"picks": [pick], "subject": {"text": "State Department plans $419.2M IDEMIA award"}}) \
        .endswith("State Department plans $419 million IDEMIA award")
