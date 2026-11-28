"""Build the static site (site/dist) from data/posts/*.json.

    index.html         every weekly post, newest first
    posts/<week>.html  one page per week
    about.html         what this is, how values are checked, the caveats
    feed.xml           RSS 2.0, the last FEED_ITEMS posts in full
    style.css, 404.html

No JavaScript, no cookies, no external assets. Every value from SAM.gov is HTML-escaped; links are kept
only if they are plain http(s) URLs.

    uv run python -m solicitations.site --out site/dist
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import shutil
import sys
from email.utils import format_datetime
from pathlib import Path

from . import fields
from .config import CONFIG
from .digest import LABELS, MAX_PICKS, POSTS, scrub_post
from .opening import kept_text

T = CONFIG["text"]   # every word the site and email show (prompts.yaml)
TITLE = T["name"]
TAGLINE = T["tagline"].format(
    incumbent_note="" if fields.published("solicitation", "incumbent") else T["tagline_incumbent_note"])
EVAL_EMPTY = T["eval_empty"]
SITE_URL = "https://rfp-watch.abigailhaddad.com"
GITHUB_REPO = "abigailhaddad/federal-solicitations"
HF_REPO_ID = "abigailhaddad/federal-solicitations"
DATASET_URL = f"https://huggingface.co/datasets/{HF_REPO_ID}"
SAM_DATA_URL = "https://sam.gov/data-services/Contract%20Opportunities/datagov?privacy=Public"
PROJECT_URL = f"https://github.com/{GITHUB_REPO}"
ISSUE_URL = f"{PROJECT_URL}/issues/new"
FEED_ITEMS = 20


# Sign-up for the RFP Watch topic of the Federal Data Stories Buttondown list. The hidden tag subscribes people
# to this topic only; Buttondown's own page would sign them up with no topic, and they would get nothing.
SUBSCRIBE_FORM_URL = "https://buttondown.com/api/emails/embed-subscribe/abigailhaddad"
SUBSCRIBE_TAG = TITLE


def signup_form() -> str:
    return (f'<form class="signup" id="subscribe" action="{SUBSCRIBE_FORM_URL}" method="post">'
            f'<label for="bd-email">{T["signup_label"]}</label> '
            f'<input type="email" name="email" id="bd-email" required autocomplete="email" placeholder="{T["signup_placeholder"]}"> '
            '<input type="hidden" name="embed" value="1">'
            f'<input type="hidden" name="tag" value="{e(SUBSCRIBE_TAG)}">'
            f'<button type="submit">{T["subscribe"]}</button></form>')


def e(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def safe_url(u) -> str | None:
    u = str(u or "").strip()
    return u if re.match(r"^https?://[^\s<>\"']+$", u) else None


def link(u, text) -> str:
    u = safe_url(u)
    return f'<a href="{e(u)}">{e(text)}</a>' if u else e(text)


def date_label(d: str) -> str:
    x = dt.date.fromisoformat(d[:10])
    return f"{x:%B} {x.day}, {x.year}"


def week_label(p: dict) -> str:
    a, b = dt.date.fromisoformat(p["week_start"]), dt.date.fromisoformat(p["week_end"])
    return f"{a:%B} {a.day}–{b.day}, {b.year}" if a.month == b.month else f"{a:%B} {a.day} – {b:%B} {b.day}, {b.year}"


def page(title: str, body: str, *, root: str = "", home: bool = False) -> str:
    past = "" if home else f'<a href="{root}index.html">{T["nav_past"]}</a> '
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<meta name="description" content="{e(TAGLINE)}">
<meta name="referrer" content="no-referrer">
<link rel="stylesheet" href="{root}style.css">
<link rel="alternate" type="application/rss+xml" title="{e(TITLE)}" href="{root}feed.xml">
</head>
<body>
<header class="site"><a class="brand" href="{root}index.html">{e(TITLE)}</a>
<nav>{past}<a href="{root}about.html">{T["nav_about"]}</a> <a href="{root}feed.xml">{T["nav_rss"]}</a> <a href="{root}index.html#subscribe">{T["subscribe"]}</a></nav>
</header>
<main>
{body}
</main>
<footer class="site"><p>{T["footer"]}
<a href="{root}about.html">{T["nav_about"]}</a> · <a href="{DATASET_URL}">{T["footer_dataset"]}</a> ·
<a href="{ISSUE_URL}">{T["footer_report"]}</a></p></footer>
</body>
</html>
"""


def who(n: dict) -> str:
    return " · ".join(e(x) for x in (n.get("agency"), n.get("sub_tier") if n.get("sub_tier") != n.get("agency") else None,
                                     n.get("office")) if x)


def kind(n: dict) -> str:
    return T["kind_sources_sought"] if n["track"] == "sources_sought" else T["kind_solicitation"]


def facts(n: dict) -> str:
    bits = [kind(n), T["fact_due"].format(date=date_label(n['response_deadline'])) if n.get("response_deadline") else None,
            T["fact_set_aside"].format(value=n['set_aside_sam']) if n.get("set_aside_sam") and n["set_aside_sam"] != "No Set aside used" else None,
            T["fact_evaluation"].format(value=LABELS[n['evaluation_basis']]) if n.get("evaluation_basis") else None,
            T["fact_contract_type"].format(value=", ".join(n["contract_type"])) if n.get("contract_type") else None,
            T["fact_value"].format(value=n['stated_value']) + (T["fact_value_what"].format(what=n['stated_value_what']) if n.get("stated_value_what") else "") if n.get("stated_value") else None]
    return " · ".join(e(b) for b in bits if b)


def ref(n: dict) -> str:
    return f'{link(n.get("sam_link"), T["notice_link"])} · {e(n.get("solicitation_number"))}'


def pick_html(i: int, p: dict) -> str:
    n = p["notice"]
    return "\n".join([f'<article class="pick"><h2><span class="rank">{i}.</span> {e(p["headline"])}</h2>',
                      f'<p class="facts">{e(n["title"])}</p><p class="meta">{who(n)}</p>',
                      f'<p class="meta">{facts(n)}</p>', f'<p>{e(p["why"])}</p>',
                      f'<blockquote><p>“{e(p["quote"])}”</p><footer>{T["quote_source"]}</footer></blockquote>',
                      f'<p class="meta">{ref(n)}</p></article>'])


def item(n: dict, value: str, quote: str | None) -> str:
    q = f'<br><span class="gist">“{e(quote)}”</span>' if quote else ""
    return (f'<li><strong>{e(value)}</strong> — {link(n.get("sam_link"), n["title"])}<br>'
            f'<span class="meta">{kind(n)} · {who(n)}'
            + (T["item_due"].format(date=e(date_label(n["response_deadline"]))) if n.get("response_deadline") else "") + f"</span>{q}</li>")


def amount(s: str) -> float:
    m = re.search(r"\$\s?([\d,]+(?:\.\d+)?)\s*(billion|million|[BM])?", s or "", re.I)
    if not m:
        return 0.0
    return float(m.group(1).replace(",", "")) * {"b": 1e9, "billion": 1e9, "m": 1e6, "million": 1e6}.get((m.group(2) or "").lower(), 1)


def incumbent_count(s: dict) -> str:
    """The sentence counting named incumbents, over the tracks whose incumbent is published."""
    if "solicitations_with_incumbent" in s:
        return T["incumbents_all"].format(n=f'{s["solicitations_with_incumbent"] + s["sources_sought_with_incumbent"]:,}')
    return T["incumbents_sources_sought"].format(n=f'{s["sources_sought_with_incumbent"]:,}')


def post_content(p: dict) -> str:
    s = p["summary"]
    eb = s["evaluation_basis"]
    lead = kept_text(p)   # the checked opening (opening.py), if it passed
    lede = T["post_lede"].format(week=e(week_label(p)), solicitations=f'{s["solicitations"]:,}',
                                 sources_sought=f'{s["sources_sought"]:,}')
    parts = ([f'<p class="lede opening">{e(lead)}</p>'] if lead else []) + [f'<p class="lede">{lede}</p>',
             '<p>' + T["post_judged"].format(found=f'{s["evaluation_basis_found"]:,}', n=f'{s["solicitations"]:,}')
             + ", ".join(f"{e(LABELS[k])} {v:,}" for k, v in eb.items()) + f". {e(EVAL_EMPTY)} "
             + T["post_sole_source"].format(n=f'{s["sole_source_intent"]:,}')
             + incumbent_count(s) +
             T["post_values"].format(n=f'{s["solicitations_with_value"] + s["sources_sought_with_value"]:,}') + '</p>']
    if not p["picks"]:
        parts.append(f"<p>{T['no_picks']}</p>")
    parts += [pick_html(i, x) for i, x in enumerate(p["picks"], 1)]
    L = p["lists"]
    as_of = p.get("as_of") or p["built_at"][:10]
    if L.get("largest_values"):
        parts.append(f'<section class="all"><h2>{T["largest_heading"]}</h2><p class="note">{T["largest_note"]}</p><ol>'
                     + "".join(f'<li><strong>{e(n["stated_value"])}</strong>' + (f' ({e(n["stated_value_what"])})' if n.get("stated_value_what") else "")
                               + f' — {link(n.get("sam_link"), n["title"])} <span class="meta">· {e(n.get("sub_tier") or n.get("agency"))}</span></li>'
                               for n in L["largest_values"]) + "</ol></section>")
    def status(n):
        d = (n.get("response_deadline") or "")[:10]
        return "" if not d else (T["open"] if d >= as_of else T["closed"])
    parts.append(f'<section class="all"><h2>{T["sole_heading"].format(n=len(L["sole_source_intent"]))}</h2>'
                 f'<p class="note">{T["sole_note"].format(date=e(date_label(as_of)))}</p><ul>'
                 + "".join(item(n, n["sole_source_intent"], n.get("sole_source_intent_quote")).replace("</span>", status(n) + "</span>", 1)
                           for n in sorted(L["sole_source_intent"], key=lambda n: (n.get("response_deadline") or "")[:10] < as_of))
                 + "</ul></section>")
    who_inc = (T["incumbent_who_all"] if fields.published("solicitation", "incumbent") else
               T["incumbent_who_sources_sought"])
    parts.append(f'<section class="all"><h2>{T["incumbent_heading"].format(n=len(L["incumbent"]))}</h2>'
                 f'<p class="note">{T["incumbent_note"].format(who=who_inc)}</p><ul>'
                 + "".join(item(n, " / ".join(x for x in (n.get("incumbent_firm"), n.get("incumbent_contract_number")) if x),
                                n.get("incumbent_quote")) for n in L["incumbent"]) + "</ul></section>")
    vals = sorted(L["stated_value"], key=lambda n: -amount(n["stated_value"]))
    parts.append(f'<section class="all"><details><summary><h2>{T["values_heading"].format(n=len(vals))}</h2></summary>'
                 f'<p class="note">{T["values_note"]}</p><ul>'
                 + "".join(item(n, n["stated_value"] + (f' ({n["stated_value_what"]})' if n.get("stated_value_what") else ""),
                                n.get("stated_value_quote")) for n in vals) + "</ul></details></section>")
    parts.append('<p class="note">' + T["no_document_text"].format(n=f'{s["no_document_text"]:,}', dataset_url=DATASET_URL)
                 + '</p>')
    return "\n".join(parts)


def post_page(p: dict, prev: str | None, nxt: str | None) -> str:
    nav = ([f'<a href="{e(prev)}.html">{T["older"]}</a>'] if prev else []) + ([f'<a href="{e(nxt)}.html">{T["newer"]}</a>'] if nxt else [])
    heading = T["post_heading"].format(name=e(TITLE), week=e(week_label(p)))
    body = (f'<p class="dateline">{T["week_of"].format(week=e(week_label(p)))}</p><h1>{heading}</h1>\n'
            + post_content(p) + (f'\n<p class="pager">{" · ".join(nav)}</p>' if nav else "") + "\n" + signup_form())
    return page(T["post_heading"].format(name=TITLE, week=week_label(p)), body, root="../")


def index_page(posts: list[dict]) -> str:
    rows = []
    for p in reversed(posts):
        top = p["picks"][0]["headline"] if p["picks"] else T["index_no_picks"]
        s = p["summary"]
        count = T["index_count"].format(notices=f'{s["solicitations"] + s["sources_sought"]:,}', picks=len(p["picks"]))
        rows.append(f'<li><span class="date">{T["week_of"].format(week=e(week_label(p)))}</span> <a href="posts/{e(p["week_start"])}.html">{e(top)}</a> '
                    f'<span class="count">{count}</span></li>')
    lst = '<ul class="weeks">' + "".join(rows) + "</ul>" if rows else f"<p>{T['index_empty']}</p>"
    return page(TITLE, f'<h1>{e(TITLE)}</h1>\n<p class="lede">{e(TAGLINE)}. <a href="about.html">{T["nav_about"]}</a> · '
                       f'<a href="feed.xml">{T["rss_feed"]}</a></p>\n{signup_form()}\n{lst}', home=True)


def about_page() -> str:
    # 2026-11-28: one sentence on what is covered and from where, then one link per pipeline step. Models,
    # counts, dates and thresholds live in the linked files, not here (tests/test_about.py checks).
    src = f"{PROJECT_URL}/blob/main/src/solicitations"
    body = f"""<h1>{T["about_heading"].format(name=e(TITLE))}</h1>
<p>{T["about_intro"].format(sam_data_url=e(SAM_DATA_URL))}</p>
<ul>
<li>{T["about_data"].format(sam_data_url=e(SAM_DATA_URL), dataset_url=e(DATASET_URL), hf_repo=e(HF_REPO_ID))}</li>
<li>{T["about_selection"].format(src=e(src))}</li>
<li>{T["about_claude"].format(src=e(src))}</li>
<li>{T["about_checks"].format(src=e(src), project_url=e(PROJECT_URL))}</li>
</ul>"""
    return page(T["about_title"].format(name=TITLE), body)


def feed_xml(posts: list[dict]) -> str:
    x = lambda s: html.escape("" if s is None else str(s), quote=False)  # noqa: E731
    newest = list(reversed(posts))[:FEED_ITEMS]
    built = max((dt.datetime.fromisoformat(p["built_at"]) for p in newest), default=dt.datetime(2026, 11, 12, tzinfo=dt.timezone.utc))
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">', "<channel>",
           f"<title>{x(TITLE)}</title>", f"<link>{SITE_URL}/</link>", f"<description>{x(T['feed_description'].format(tagline=TAGLINE))}</description>",
           "<language>en-us</language>", f'<atom:link href="{SITE_URL}/feed.xml" rel="self" type="application/rss+xml"/>',
           f"<lastBuildDate>{format_datetime(built.astimezone(dt.timezone.utc), usegmt=True)}</lastBuildDate>"]
    for p in newest:
        url = f"{SITE_URL}/posts/{p['week_start']}"
        t = dt.datetime.fromisoformat(p["built_at"]).astimezone(dt.timezone.utc)
        out += ["<item>", f"<title>{x(T['post_heading'].format(name=TITLE, week=week_label(p)))}</title>", f"<link>{url}</link>",
                f'<guid isPermaLink="true">{url}</guid>', f"<pubDate>{format_datetime(t, usegmt=True)}</pubDate>",
                f"<description>{x(post_content(p))}</description>", "</item>"]
    return "\n".join(out + ["</channel>", "</rss>"]) + "\n"


CSS = """:root{--bg:#fbfbf8;--fg:#1d1d1f;--muted:#5f6368;--line:#e2e1da;--accent:#0f6b5c;--quote:#f1f1ec}
@media (prefers-color-scheme: dark){:root{--bg:#141414;--fg:#e8e6e1;--muted:#a3a19c;--line:#2e2d2a;--accent:#5fc7b0;--quote:#1f1e1c}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:17px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
header.site,main,footer.site{max-width:46rem;margin:0 auto;padding:0 16px}
header.site{display:flex;flex-wrap:wrap;gap:.5rem 1.5rem;align-items:baseline;justify-content:space-between;padding-top:1rem;padding-bottom:.75rem;border-bottom:1px solid var(--line)}
.brand{font-weight:800;font-size:1.2rem;text-decoration:none;color:var(--fg)}
nav a{margin-right:1rem;color:var(--muted)}
a{color:var(--accent);overflow-wrap:anywhere}
h1{font-size:1.6rem;line-height:1.25;margin:1.5rem 0 .75rem}
h2{font-size:1.2rem;line-height:1.3;margin:2rem 0 .5rem}
summary h2{display:inline}
summary{cursor:pointer;margin:2rem 0 .5rem}
.rank,.meta,.dateline,.note,.count,.date,.gist{color:var(--muted)}
.facts{font-weight:600;margin:.25rem 0}
.meta{font-size:.95rem;margin:.2rem 0}
.dateline{margin:1.5rem 0 0;font-size:.95rem}
blockquote{margin:.75rem 0;padding:.5rem 1rem;background:var(--quote);border-left:3px solid var(--accent)}
blockquote p{margin:0}
form.signup{margin:1.25rem 0;padding:.75rem 1rem;border:1px solid var(--line);display:flex;flex-wrap:wrap;gap:.5rem;align-items:center}
form.signup label{flex-basis:100%;font-weight:600}
form.signup input[type=email]{flex:1;min-width:12rem;padding:.4rem .5rem;font:inherit;border:1px solid var(--line);background:var(--bg);color:var(--fg)}
form.signup button{padding:.4rem .9rem;font:inherit;border:0;background:var(--accent);color:var(--bg);cursor:pointer}
blockquote footer{color:var(--muted);font-size:.9rem;margin-top:.25rem}
.pick{border-bottom:1px solid var(--line);padding-bottom:1rem}
.all ul,.all ol,.weeks{padding-left:1.3rem}
.all li{margin:.7rem 0;font-size:.95rem}
.weeks li{margin:.6rem 0}
.date{display:block;font-size:.9rem}
.count{font-size:.9rem;white-space:nowrap}
.note,.gist{font-size:.9rem}
.pager{margin:2rem 0}
footer.site{margin-top:3rem;padding-top:1rem;padding-bottom:2rem;border-top:1px solid var(--line);color:var(--muted);font-size:.9rem}
"""


def load_posts(d: Path = POSTS) -> list[dict]:
    """Every post, with fields held from publishing taken out (a post built before a field was held has it)."""
    return [scrub_post(json.loads(p.read_text())) for p in sorted(d.glob("*.json"))]


def build(posts: list[dict], out: Path) -> list[str]:
    out = Path(out)
    if out.name != "dist":
        raise SystemExit(f"refusing to wipe {out}: the output directory must be named dist")
    posts = sorted(posts, key=lambda p: p["week_start"])
    if out.exists():
        shutil.rmtree(out)
    (out / "posts").mkdir(parents=True)
    files = {"index.html": index_page(posts), "about.html": about_page(), "feed.xml": feed_xml(posts), "style.css": CSS,
             "404.html": page(T["not_found_title"].format(name=TITLE),
                              f'<h1>{T["not_found"]}</h1><p><a href="/index.html">{T["nav_past"]}</a></p>', root="/")}
    for k, p in enumerate(posts):
        prev = posts[k - 1]["week_start"] if k > 0 else None
        nxt = posts[k + 1]["week_start"] if k + 1 < len(posts) else None
        files[f"posts/{p['week_start']}.html"] = post_page(p, prev, nxt)
    for rel, text in files.items():
        (out / rel).write_text(text, encoding="utf-8")
    return sorted(files)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="solicitations.site")
    ap.add_argument("--out", type=Path, required=True, help="output directory, wiped first (must be named dist)")
    a = ap.parse_args(argv)
    files = build(load_posts(), a.out)
    print(f"site: {len(files)} files -> {a.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
