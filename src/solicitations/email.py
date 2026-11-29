"""Send the week's post as the RFP Watch topic of the Federal Data Stories newsletter (Buttondown).

    BUTTONDOWN_API_KEY=... uv run python -m solicitations.email data/posts/2026-11-09.json [--send] [--preview-to me@x]

The list carries several topics as subscriber-editable tags; topic_mail sends only to subscribers tagged
"RFP Watch". It always saves a draft first and checks it, and it never sends the same week twice
(metadata topic + edition), so a rerun is safe. Without --send nothing goes out; the weekly workflow
passes --send only when the repository variable RFP_EMAIL_SEND is "true".
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from topic_mail import footer, send

from .digest import scrub_post
from .opening import kept_text
from .site import PROJECT_URL, SITE_URL, TITLE, T, date_label, week_label

TOPIC = TITLE   # the Buttondown tag: text.name in prompts.yaml
# The email's last line (2026-11-28): topic_mail's footer, linking this site's about page. Always "Written with
# Claude.": Claude reads every notice's values and writes the opening and picks.
HOW_LINE = footer(f"{SITE_URL}/about", PROJECT_URL, claude=True)


def md(s) -> str:
    return str(s or "").replace("*", "\\*").replace("_", "\\_").replace("[", "\\[").replace("]", "\\]")


EMAIL_LARGEST = 3   # the email lists the three largest stated values; the web page lists ten
TITLE_CHARS = 90    # list items in the email show the notice title up to this length, as plain text


def short(t) -> str:
    t = " ".join(str(t or "").split())
    return t if len(t) <= TITLE_CHARS else t[:TITLE_CHARS].rsplit(" ", 1)[0].rstrip(",;:-") + "…"


def ref(n: dict) -> str:
    """A list item's notice: its solicitation number as the link, then the short title as plain text
    (2026-11-28 house rule: link a short ID, never a whole title)."""
    return f"[{md(n.get('solicitation_number') or T['notice_link'])}]({n['sam_link']}) {md(short(n['title']))}"


def pick_meta(n: dict) -> str:
    """A pick's line under its headline: agency · notice type · NAICS · set-aside, each only when the notice has it
    (SAM's "No Set aside used" counts as none, as on the web page). 2026-11-29: replaces the notice's all-caps title."""
    aside = n.get("set_aside_sam")
    parts = [n.get("sub_tier") or n.get("agency"), n.get("notice_type"),
             T["email_naics"].format(code=n["naics"]) if n.get("naics") else None,
             T["email_set_aside"].format(value=aside) if aside and aside != "No Set aside used" else None]
    return " · ".join(md(x) for x in parts if x)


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
    out = ([md(lead), ""] if lead else []) + [
        T["email_intro"].format(week=week_label(p), url=url), ""]
    # 2026-11-28 house rule: the first pick under "Top item", the rest under one heading, no numbers
    for i, x in enumerate(p["picks"]):
        n = x["notice"]
        if i == 0:
            out += [f"## {T['email_top_heading']}", ""]
        elif i == 1:
            out += [f"## {T['email_also_heading']}", ""]
        out += [f"### {md(x['headline'])}", "",
                pick_meta(n), "",
                md(x["why"]), "",
                f"[{T['notice_link']}]({n['sam_link']})" + (T["email_due"].format(date=date_label(n['response_deadline'])) if n.get("response_deadline") else ""), ""]
    # What the email lists (the web page lists everything; see email_lists):
    ss, n_closed, n_picked = email_sole_source(p)
    if ss:
        out += [f"## {T['email_sole_heading']}", ""]
        for n in ss:
            due = T["email_sole_due"].format(date=date_label(n['response_deadline'])) if n.get("response_deadline") else ""
            out.append(f"- **{md(n['sole_source_intent'])}**: {ref(n)}, {md(n.get('sub_tier') or n.get('agency'))}{due}")
        out.append("")
    left = [T["email_closed"].format(n=n_closed) if n_closed else "",
            T["email_picked"].format(n=n_picked) if n_picked else ""]
    left = [x for x in left if x]
    if left:
        out += [T["email_not_listed"].format(left=T["email_and"].join(left), url=url), ""]
    lv, lv_picked = email_largest(p)
    if lv:
        out += ["## " + T["email_largest_heading"], ""]
        out += [f"- **{md(n['stated_value'])}**: {ref(n)}, {md(n.get('sub_tier') or n.get('agency'))}" for n in lv]
        out.append("")
        if lv_picked:
            out += [T["email_largest_not_listed"].format(left=T["email_picked"].format(n=lv_picked)), ""]
    # The counts (how offers will be judged, notices per field) are on the web page, not in the email. 2026-11-28:
    # one short line points there; how the values are read and checked is on the about page (HOW_LINE).
    out += [T["email_everything"].format(url=url), "", HOW_LINE]
    return "\n".join(out)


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
    subject = (T["subject"].format(name=TITLE, week=week_label(p))
               + (T["subject_pick"].format(headline=p['picks'][0]['headline']) if p["picks"] else ""))
    text = body(p)
    if a.print:
        print(subject + "\n\n" + text)
        return 0
    mode = "dry-run" if a.dry_run else ("send" if a.send else "draft")
    r = send(TOPIC, subject[:250], text, edition=p["week_start"], mode=mode, preview_to=a.preview_to or None)
    print(json.dumps({k: r.get(k) for k in ("action", "id", "status", "url")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
