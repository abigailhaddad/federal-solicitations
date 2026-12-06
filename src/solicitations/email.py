"""Send the week's post as the RFP Watch topic of the Federal Data Stories newsletter (Buttondown).

    BUTTONDOWN_API_KEY=... uv run python -m solicitations.email data/posts/2026-11-09.json [--send] [--preview-to me@x]

The list carries several topics as subscriber-editable tags; topic_mail sends only to subscribers tagged
"RFP Watch". It always saves a draft first and checks it, and it never sends the same week twice
(metadata topic + edition), so a rerun is safe. Without --send nothing goes out; the weekly workflow
passes --send only when the repository variable RFP_EMAIL_SEND is "true".

With --send, a post whose model calls did not all work (its model_calls, written by digest.py: an extraction
request with no answer, a failed opening or subject call, no ANTHROPIC_API_KEY), or a post with no such record, is
not sent: topic_mail saves the draft, and this exits 3 (HELD_EXIT), which fails the run (owner's rule, 2026-12-06).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from topic_mail import HELD_EXIT, HeldSend, LLMCheck, footer, send

from . import words
from .digest import scrub_post
from .opening import kept_text
from .subject import subject
from .site import PROJECT_URL, SITE_URL, TITLE, T, date_label, week_label

TOPIC = TITLE   # the Buttondown tag: text.name in prompts.yaml
# The email's last line (2026-11-28): topic_mail's footer, linking this site's about page. Always "Written with
# Claude.": Claude reads every notice's values and writes the picks (and the opening, when it passes its checks);
# an email whose model calls failed is held, never sent (model_check).
HOW_LINE = footer(f"{SITE_URL}/about", PROJECT_URL, claude=True)


def md(s) -> str:
    return str(s or "").replace("*", "\\*").replace("_", "\\_").replace("[", "\\[").replace("]", "\\]")


EMAIL_LARGEST = 3   # the email lists the three largest stated values; the web page lists ten


def short(t) -> str:
    """A notice title in plain words, cut at a word (words.clean_title: no leading product code, part numbers or
    shouting capitals; 2026-11-30)."""
    return words.clean_title(t)


def ref(n: dict) -> str:
    """A list item's notice: its solicitation number as the link, then the short title as plain text
    (2026-11-28 house rule: link a short ID, never a whole title)."""
    return f"[{md(n.get('solicitation_number') or T['notice_link'])}]({n['sam_link']}) {md(short(n['title']))}"


def kind(n: dict) -> str:
    ss = n.get("track") == "sources_sought" or (not n.get("track") and n.get("notice_type") == "Sources Sought")
    return T["kind_sources_sought"] if ss else T["kind_solicitation"]


def pick_meta(n: dict) -> str:
    """A pick's line under its headline: agency · kind of notice · industry · set-aside, each only when the notice
    has it, all in plain words (2026-11-30: "State Department", not "STATE, DEPARTMENT OF"; the NAICS industry's
    title, not its code; the set-aside without its FAR citation; SAM's "No Set aside used" counts as none)."""
    parts = [words.agency_name(n), kind(n), words.naics_title(n.get("naics")), words.set_aside(n.get("set_aside_sam"))]
    return " · ".join(md(x) for x in parts if x)


def who(n: dict) -> str:
    return md(words.agency_name(n))


def value(n: dict) -> str:
    return md(words.money(n.get("stated_value")))


def email_sole_source(p: dict) -> tuple[list[dict], int, int]:
    """The planned sole-source awards the email lists: those whose response deadline has not passed as of the
    post's date (or has none) and that are not already a pick. Returns (listed, closed, picked)."""
    as_of = p.get("as_of") or p["built_at"][:10]
    picked = {x["notice"].get("notice_id") for x in p.get("picks") or []}
    listed, closed, dup = [], 0, 0
    for n in (p.get("lists") or {}).get("sole_source_intent") or []:
        d = (n.get("response_deadline") or "")[:10]
        if n.get("notice_id") in picked:
            dup += 1
        elif d and d < as_of:
            closed += 1
        else:
            listed.append(n)
    return listed, closed, dup


def email_largest(p: dict) -> tuple[list[dict], int]:
    """The largest stated values the email lists: the three largest, less any that are already a pick (a pick is
    not repeated below). Returns (listed, picked)."""
    picked = {x["notice"].get("notice_id") for x in p.get("picks") or []}
    top = ((p.get("lists") or {}).get("largest_values") or [])[:EMAIL_LARGEST]
    listed = [n for n in top if n.get("notice_id") not in picked]
    return listed, len(top) - len(listed)


def body(p: dict) -> str:
    L = p["lists"]
    as_of = p.get("as_of") or p["built_at"][:10]
    url = f"{SITE_URL}/posts/{p['week_start']}"
    lead = kept_text(p)   # the checked opening on what the week's notices are buying (opening.py), if it passed
    out = ([md(words.money(lead)), ""] if lead else []) + [
        T["email_intro"].format(week=week_label(p), url=url), ""]
    # 2026-11-28 house rule: the first pick under "Top item", the rest under one heading, no numbers
    for i, x in enumerate(p["picks"]):
        n = x["notice"]
        if i == 0:
            out += [f"## {T['email_top_heading']}", ""]
        elif i == 1:
            out += [f"## {T['email_also_heading']}", ""]
        out += [f"### {md(words.tidy(x['headline']))}", "",
                pick_meta(n), "",
                md(words.tidy(x["why"])), "",
                f"[{T['notice_link']}]({n['sam_link']})" + (T["email_due"].format(date=date_label(n['response_deadline'])) if n.get("response_deadline") else ""), ""]
    if p["picks"] and "pick_candidates" in (p.get("summary") or {}):
        out += [T["email_picks_from"].format(k=len(p["picks"]), n=f'{p["summary"]["pick_candidates"]:,}'), ""]
    # What the email lists (the web page lists everything; see email_lists):
    ss, n_closed, n_picked = email_sole_source(p)
    if ss:
        out += [f"## {T['email_sole_heading']}", ""]
        for n in ss:
            due = T["email_sole_due"].format(date=date_label(n['response_deadline'])) if n.get("response_deadline") else ""
            out.append(f"- **{md(n['sole_source_intent'])}**: {ref(n)}, {who(n)}{due}")
        out.append("")
    if n_closed and ss:
        out += [(T["email_closed_one"] if n_closed == 1 else T["email_closed_many"]).format(n=n_closed, url=url), ""]
    elif n_closed:   # all closed: no list above, so the count stands alone
        out += [(T["email_closed_only_one"] if n_closed == 1 else T["email_closed_only_many"]).format(n=n_closed, url=url), ""]
    lv, _ = email_largest(p)
    if lv:
        out += ["## " + T["email_largest_heading"], ""]
        out += [f"- **{value(n)}**: {ref(n)}, {who(n)}" for n in lv]
        out.append("")
        n_valued = len(L.get("stated_value") or [])
        rest = n_valued - len(lv)
        if rest > 0:
            out += [(T["email_largest_rest_one"] if rest == 1 else T["email_largest_rest_many"]).format(
                rest=f"{rest:,}", n=f"{n_valued:,}", url=url), ""]
    # The counts (how offers will be judged, notices per field) are on the web page, not in the email. 2026-11-28:
    # one short line points there; how the values are read and checked is on the about page (HOW_LINE).
    out += [T["email_everything"].format(url=url), "", HOW_LINE]
    return "\n".join(out)


def model_check(p: dict) -> LLMCheck:
    """The post's model calls as a topic_mail.LLMCheck, for send(..., llm=...). This step makes no model call, so
    no key is needed here; what holds the send is what digest.py recorded in the post (model_calls). A post with
    no record (built before 2026-12-06, or by hand) holds too: nothing says its calls worked. Item failures come
    back with the notice count they were recorded against, so more than half still holds and fewer don't."""
    llm = LLMCheck(env=None)
    rec = p.get("model_calls")
    if not isinstance(rec, dict):
        llm.failed("post", "no record of the post's model calls (model_calls)")
        return llm
    if rec.get("missing_key"):
        llm.failed("post", "no ANTHROPIC_API_KEY when the post was built")
    split = lambda f: (lambda t: (t[0], t[2] or None))(str(f).partition(": "))   # noqa: E731 - "what: why"
    for f in rec.get("failures") or []:
        llm.failed(*split(f))
    for f in rec.get("capped_items") or []:
        llm.capped(*split(f))
    for f in rec.get("sources_down") or []:
        llm.source_down(*split(f))
    llm.items(int(rec.get("items") or 0))
    for f in rec.get("item_failures") or []:
        llm.item_failed(*split(f))
    llm.ok(max(0, int(rec.get("calls") or 0) - len(rec.get("failures") or [])))
    return llm


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="solicitations.email")
    ap.add_argument("post", type=Path)
    ap.add_argument("--send", action="store_true", help="send it (default: save a checked draft in Buttondown)")
    ap.add_argument("--dry-run", action="store_true", help="check the topic and earlier sends, write nothing")
    ap.add_argument("--preview-to", action="append", default=[], metavar="EMAIL",
                    help="also email a test copy of the draft to this address (repeatable)")
    ap.add_argument("--print", action="store_true", help="print the email and exit")
    a = ap.parse_args(argv)
    p = scrub_post(json.loads(a.post.read_text()))   # fields held from publishing (fields.HELD) never go out
    subj = subject(p)   # no date (2026-11-30); the stored, checked subject or the top headline cut at a word
    text = body(p)
    if a.print:
        print(subj + "\n\n" + text)
        return 0
    mode = "dry-run" if a.dry_run else ("send" if a.send else "draft")
    try:
        r = send(TOPIC, subj[:250], text, edition=p["week_start"], mode=mode, preview_to=a.preview_to or None,
                 llm=model_check(p))
    except HeldSend as e:
        print(f"held, not sent (draft saved): {e}", file=sys.stderr)
        return HELD_EXIT
    print(json.dumps({k: r.get(k) for k in ("action", "id", "status", "url")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
