"""solicitations.email: which topic, edition and mode it hands to topic_mail."""
import json
from pathlib import Path

import pytest
from topic_mail import checks

from solicitations import email, words

POST = sorted(p for p in Path("data/posts").glob("2026-*.json") if "replaced" not in p.name)[-1]


@pytest.fixture
def calls(monkeypatch):
    seen = []
    def fake_send(topic, subject, body, edition, mode="draft", preview_to=None, **kw):
        seen.append({"topic": topic, "subject": subject, "body": body, "edition": edition, "mode": mode,
                     "preview_to": preview_to})
        return {"action": "fake", "id": "em_1", "status": "draft", "url": None}
    monkeypatch.setattr(email, "send", fake_send)
    return seen


def test_default_is_a_draft_for_the_rfp_watch_topic(calls):
    email.main([str(POST)])
    week = json.loads(POST.read_text())["week_start"]
    assert calls == [calls[0]] and calls[0]["topic"] == "RFP Watch"
    assert calls[0]["mode"] == "draft" and calls[0]["edition"] == week
    assert calls[0]["subject"].startswith("RFP Watch: ") and "week of" not in calls[0]["subject"]
    assert len(calls[0]["subject"]) <= 70


def test_send_only_with_the_flag(calls):
    email.main([str(POST), "--send"])
    assert calls[0]["mode"] == "send"


def test_dry_run_and_preview(calls):
    email.main([str(POST), "--dry-run"])
    email.main([str(POST), "--preview-to", "a@example.com", "--preview-to", "b@example.com"])
    assert calls[0]["mode"] == "dry-run"
    assert calls[1]["mode"] == "draft" and calls[1]["preview_to"] == ["a@example.com", "b@example.com"]


def test_print_sends_nothing(calls, capsys):
    email.main([str(POST), "--print"])
    assert calls == [] and capsys.readouterr().out.startswith("RFP Watch: ")


def test_held_fields_never_reach_the_email(calls):
    email.main([str(POST)])
    from solicitations import fields
    for f in getattr(fields, "HELD", ()):
        assert f"\"{f}\"" not in calls[0]["body"]


def test_site_signup_subscribes_to_rfp_watch_only(tmp_path):
    # 2026-11-27: one Buttondown list, several topics; this site's form must tag "RFP Watch"
    from solicitations import site
    out = tmp_path / "dist"   # build() only wipes a directory named dist
    site.build(site.load_posts(), out)
    pages = [out / "index.html"] + sorted((out / "posts").glob("*.html"))
    assert len(pages) > 1
    for f in pages:
        t = f.read_text()
        assert f'action="{site.SUBSCRIBE_FORM_URL}"' in t and '<input type="hidden" name="tag" value="RFP Watch">' in t, f
        assert 'href="https://buttondown.com/abigailhaddad"' not in t, f
    assert 'href="index.html#subscribe"' in (out / "about.html").read_text()


def test_email_lists_follow_their_stated_rules():
    # 2026-11-27: the email lists only open, not-picked planned sole-source awards and the three largest values,
    # and says how many closed ones it left out (2026-11-30: one plain sentence; the picks need no line); the web
    # page lists everything
    p = email.scrub_post(json.loads(Path("data/posts/2026-11-16.json").read_text()))
    listed, closed, picked = email.email_sole_source(p)
    allss = p["lists"]["sole_source_intent"]
    assert len(listed) + closed + picked == len(allss) and (closed, picked) == (2, 2)
    as_of = p["as_of"]
    assert all(not (n.get("response_deadline") or "")[:10] or n["response_deadline"][:10] >= as_of for n in listed)
    b = email.body(p)
    assert "2 more planned sole-source awards, whose response periods have closed, are on [the web page](" in b
    assert "Not listed here" not in b and "picked out above" not in b
    assert "## Largest stated values" in b and b.count("**$") + b.count("**about $") >= 3
    assert "$950M" not in b                       # the 7th largest is on the web page only
    assert all(len(line) < 400 for line in b.splitlines() if line.startswith("- "))


def test_email_ends_with_the_how_this_is_made_line():
    # 2026-11-28: one line at the end linking the about page (canonical URL, no .html)
    from solicitations import email, site
    posts = site.load_posts()
    assert posts
    for p in posts:
        assert not checks.footer_problems(email.body(p), "https://rfp-watch.abigailhaddad.com/about",
                                          "https://github.com/abigailhaddad/federal-solicitations", claude=True)


def test_email_ending_is_two_short_lines():
    # 2026-11-28: no paragraph of caveats above the last line; those are on the about page
    from solicitations import email, site
    for p in site.load_posts():
        tail = email.body(p).splitlines()[-3:]
        assert tail == [f"[Everything this week]({site.SITE_URL}/posts/{p['week_start']}), with sources.", "",
                        "Written with Claude. [How this is made](https://rfp-watch.abigailhaddad.com/about) · "
                        "[Code](https://github.com/abigailhaddad/federal-solicitations)"]


def test_email_has_no_quotes():
    # 2026-11-28 house rule: no quotes in the email; each pick's quote stays on the web page
    from solicitations import site
    for p in site.load_posts():
        b = email.body(p)
        assert not any(line.startswith(">") for line in b.splitlines())
        for x in p["picks"]:
            assert md_quote(x) not in b


def md_quote(x):
    return email.md(x["quote"])


def test_list_items_link_the_solicitation_number_not_the_title():
    # 2026-11-28 house rule: each list item links a short ID (the solicitation number); the title follows as
    # plain text, never as link text
    import re
    p = email.scrub_post(json.loads(Path("data/posts/2026-11-16.json").read_text()))
    b = email.body(p)
    listed, _, _ = email.email_sole_source(p)
    items = [line for line in b.splitlines() if line.startswith("- ")]
    assert len(items) == len(listed) + 3
    for line in items:
        links = re.findall(r"\[([^\]]*)\]\((https://sam\.gov/[^)]*)\)", line)
        assert len(links) == 1, line
        text, url = links[0]
        n = next(n for k in ("sole_source_intent", "largest_values") for n in p["lists"][k] if n["sam_link"] == url)
        assert text == email.md(n["solicitation_number"]), line
        assert email.md(email.short(n["title"])) in line.split(url + ")", 1)[1], line


def test_list_item_without_a_solicitation_number_links_the_notice():
    n = {"title": "A title", "sam_link": "https://sam.gov/opp/x/view", "solicitation_number": None}
    assert email.ref(n) == "[Notice on SAM.gov](https://sam.gov/opp/x/view) A title"


def test_picks_are_top_item_then_one_heading_without_numbers():
    # 2026-11-28 house rule: "## Top item" over the first pick, the rest under one heading, no numbered headings,
    # and no pick repeated below
    import re
    from solicitations import site
    T = site.T
    for p in site.load_posts():
        b = email.body(p)
        lines = b.splitlines()
        assert not any(re.match(r"#+ *\d+\.", line) for line in lines)
        heads = [line for line in lines if line.startswith("## ")]
        assert heads[0] == f"## {T['email_top_heading']}"
        assert heads[1] == f"## {T['email_also_heading']}"
        assert heads.count(f"## {T['email_top_heading']}") == 1 and heads.count(f"## {T['email_also_heading']}") == 1
        picks = [line for line in lines if line.startswith("### ")]
        assert picks == [f"### {email.md(words.tidy(x['headline']))}" for x in p["picks"]]
        top = lines.index(f"## {T['email_top_heading']}")
        also = lines.index(f"## {T['email_also_heading']}")
        assert lines[top + 2] == f"### {email.md(words.tidy(p['picks'][0]['headline']))}"
        assert sum(1 for line in lines[top:also] if line.startswith("### ")) == 1
        for x in p["picks"]:
            assert b.count(x["notice"]["sam_link"]) == 1, x["notice"]["sam_link"]


def test_one_pick_has_no_also_heading():
    from solicitations import site
    p = json.loads(Path("data/posts/2026-11-16.json").read_text())
    p["picks"] = p["picks"][:1]
    b = email.body(p)
    assert f"## {site.T['email_top_heading']}" in b and site.T["email_also_heading"] not in b


def test_a_pick_among_the_largest_values_is_not_repeated():
    p = json.loads(Path("data/posts/2026-11-16.json").read_text())
    big = p["lists"]["largest_values"][1]
    p["picks"][2]["notice"] = dict(big)
    listed, picked = email.email_largest(p)
    assert picked == 1 and len(listed) == 2 and big["notice_id"] not in {n["notice_id"] for n in listed}
    b = email.body(p)
    assert b.count(big["sam_link"]) == 1
    assert "Not listed here" not in b and "picked out above" not in b   # 2026-11-30: no line for the picks


def test_pick_line_is_agency_type_naics_set_aside_not_the_title():
    # 2026-11-29: under each pick's headline, agency · notice type · NAICS · set-aside (only the parts the notice has),
    # in place of the notice's all-caps SAM title. 2026-11-30: all in plain words, no codes
    n = {"title": "CNSP AND ATGPAC SURFACE FORCE TRAINING", "agency": "DEPT OF DEFENSE", "sub_tier": "DEPT OF THE NAVY",
         "office": "NAVSUP FLT LOG CTR  SAN DIEGO", "notice_type": "Sources Sought", "naics": "541330",
         "set_aside_sam": "Small Business Set Aside - Total"}
    assert email.pick_meta(n) == "Navy · Sources sought · Engineering Services · small business set-aside"
    assert email.pick_meta({**n, "set_aside_sam": "No Set aside used", "naics": None, "sub_tier": None}) == \
        "Defense Department · Sources sought"
    p = json.loads(POST.read_text())
    body = email.body(p)
    for x in p["picks"]:
        assert f"**{email.md(x['notice']['title'])}**" not in body
        assert email.pick_meta(x["notice"]) in body


# 2026-12-01 rule: whenever a cap cuts a list, the email says so with numbers, from the same variables.
def test_largest_values_say_how_many_more_state_a_value():
    p = email.scrub_post(json.loads(Path("data/posts/2026-11-16.json").read_text()))
    listed, _ = email.email_largest(p)
    n = len(p["lists"]["stated_value"])
    assert n == p["summary"]["solicitations_with_value"] + p["summary"]["sources_sought_with_value"]
    b = email.body(p)
    assert f"{n - len(listed):,} more notices state a dollar value; all {n:,} are on [the web page](" in b


def test_largest_values_one_more_is_singular():
    p = email.scrub_post(json.loads(Path("data/posts/2026-11-16.json").read_text()))
    listed, _ = email.email_largest(p)
    p["lists"]["stated_value"] = p["lists"]["stated_value"][:len(listed) + 1]
    assert f"One more notice states a dollar value; all {len(listed) + 1} are on" in email.body(p)
    p["lists"]["stated_value"] = p["lists"]["stated_value"][:len(listed)]
    assert "more notice" not in email.body(p)   # nothing cut, no line


def test_picks_say_how_many_notices_they_were_chosen_from():
    p = email.scrub_post(json.loads(Path("data/posts/2026-11-16.json").read_text()))
    assert "picked from" not in email.body(p)   # posts built before 2026-12-01 did not record the count
    p["summary"]["pick_candidates"] = 1234
    assert f"{len(p['picks'])} picked from 1,234 notices with a stated value" in email.body(p)


def test_digest_records_how_many_notices_the_picks_came_from():
    from solicitations import digest
    sol = [{"notice_id": f"s{i}", "stated_value": "$1,000,000", "stated_value_quote": "x", "psc": "R499"} for i in range(7)]
    post = digest.build(sol, [], [], {}, [(r, "solicitation") for r in sol], "2026-11-30", "2026-12-07")
    assert post["summary"]["pick_candidates"] == 7


def test_closed_sole_source_awards_are_counted_even_when_none_is_open():
    p = email.scrub_post(json.loads(Path("data/posts/2026-11-16.json").read_text()))
    listed, closed, picked = email.email_sole_source(p)
    for n in listed:
        n["response_deadline"] = "2000-01-01"
    b = email.body(p)
    n_closed = closed + len(listed)
    assert "## Planned sole-source awards open for responses" not in b
    assert f"{n_closed} planned sole-source awards, whose response periods have closed, are on [the web page](" in b
