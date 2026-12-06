"""Build one weekly post from the week's published tables: a few notices picked out by Claude, and lists
and counts computed from the data.

    uv run python -m solicitations.digest work/publish --max-usd 1 [--dry-run]

What Claude does: reads one line per candidate notice (its title, agency, SAM.gov description opening and
the checked values with their quotes) and picks the few a reporter, Hill staffer or contracts lawyer would
most want to know about. It writes a headline and a short explanation per pick and quotes the notice.

What code does, and checks (a pick that fails is dropped and kept in the post file under `dropped`):
* the quote must be in the notice: in one of its checked quotes or its SAM.gov description, ignoring case
  and whitespace;
* a dollar figure in the headline or explanation must be the notice's stated value in the house rounding
  (words.round_money: "$316 million" for $315,700,000);
* "sole source", "incumbent" and "lowest price technically acceptable" may be said of a pick only if a
  pick's notice has that value in the data;
* every count, list and fact line on the page is computed from the tables, never written by the model.

A second call writes the short opening on what the week's notices are buying (opening.py), checked sentence by
sentence against the notices it cites; it is left out if any check fails.

Model calls that fail (the picks, opening or subject call) or a missing ANTHROPIC_API_KEY are recorded in the post
as `model_calls`; email.py then saves a draft and does not send, and weekly.py --sending holds the whole week
(topic_mail.LLMCheck). The post itself is still written, with the opening left out or the headline as the subject.
Notices the extraction gave no answer for (weekly.py lists them as unanswered) are item failures: one doesn't hold
anything and is listed in model_calls ("item_failures"); more than half of the week's notices do hold it. A request
that came back with no usable answer is recorded as a refusal, the same way (2026-12-05 rule).

Fields held from publishing (fields.HELD) are taken out of the tables when they are read here, so the model
never sees them, and `scrub_post` takes them out of any post (site.py and email.py read posts through it).

One post per week (the week in the tables); it refuses to overwrite one, except one whose model calls failed.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

import pandas as pd
from topic_mail import LLMCheck

from . import fields, words
from .config import CONFIG

ROOT = Path(__file__).resolve().parents[2]
POSTS = ROOT / "data" / "posts"
_CFG = CONFIG["digest"]   # prompts.yaml
MODEL = os.environ.get("DIGEST_MODEL", _CFG["model"])
MAX_PICKS = _CFG["max_picks"]
PRICE_PER_MTOK = {k: tuple(v) for k, v in _CFG["price_per_mtok"].items()}   # input, output (USD per million tokens)

PROMPT = _CFG["prompt"]

SCHEMA = {
    "type": "object",
    "properties": {"picks": {"type": "array", "items": {
        "type": "object",
        "properties": {"index": {"type": "integer"}, "headline": {"type": "string"},
                       "why": {"type": "string"}, "quote": {"type": "string"}},
        "required": ["index", "headline", "why", "quote"], "additionalProperties": False}}},
    "required": ["picks"], "additionalProperties": False,
}

LABELS = CONFIG["text"]["eval_labels"]   # prompts.yaml


def norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().casefold()


def val(x):
    """None for NaN/None/empty, else the value (lists from parquet come back as arrays)."""
    if x is None:
        return None
    if hasattr(x, "tolist") and not isinstance(x, str):
        x = x.tolist()
    if isinstance(x, float) and x != x:
        return None
    return x if x != "" and x != [] else None


def weeks(publish: Path) -> list[str]:
    return sorted(p.stem for p in (publish / "data" / "solicitations").glob("*.parquet"))


def drop_held(r: dict, track: str | None) -> dict:
    """A row or notice without the columns of fields held from publishing (fields.HELD)."""
    held = set(fields.held_columns(track, r)) if track else set()
    return {k: v for k, v in r.items() if k not in held}


def load(publish: Path, week: str | None = None) -> tuple[list[dict], list[dict]]:
    """The week's two tables (default: the latest week in the folder), without held fields: a week's file
    written before a field was held still has its columns."""
    week = week or weeks(publish)[-1]
    sol = pd.read_parquet(publish / "data" / "solicitations" / f"{week}.parquet")
    ss = pd.read_parquet(publish / "data" / "sources_sought" / f"{week}.parquet")
    conv = lambda df, t: [drop_held({k: val(v) for k, v in r.items()}, t) for r in df.to_dict("records")]  # noqa: E731
    return conv(sol, "solicitation"), conv(ss, "sources_sought")


def scrub_post(p: dict) -> dict:
    """A copy of a post with every held field (fields.HELD) taken out: from each notice in the picks and
    lists, the lists named after a held field (for that track), and the summary counts of a held field.
    A pick is dropped (only its notice id is kept, under `dropped`) when its quote is only in a held field's
    quote, or it says "incumbent" about a notice whose incumbent is held. Posts built before a field was held
    still have it."""
    p = copy.deepcopy(p)
    picks = []
    for x in p.get("picks") or []:
        n = x["notice"]
        t = n.get("track")
        held_q = [n[c] for c in fields.held_columns(t, n) if c.endswith("_quote") and n.get(c)]
        kept_n = drop_held(n, t)
        q = norm(x.get("quote"))
        only_held = any(q in norm(h) for h in held_q) and not any(q in norm(k) for k in quotes_of(kept_n))
        says_inc = not fields.published(t, "incumbent") and re.search(r"\bincumbent\b", f"{x.get('headline')} {x.get('why')}", re.I)
        if only_held or says_inc:
            # only which notice: the headline, explanation and quote may carry the held value
            p.setdefault("dropped", []).append({"notice_id": n.get("notice_id"), "track": t,
                                                "dropped_because": "rests on a field held from publishing"})
            continue
        picks.append({**x, "notice": kept_n})
    p["picks"] = picks
    if "opening" in p:
        from . import opening
        p["opening"] = opening.scrub(p["opening"])
    p["lists"] = {k: [drop_held(n, n.get("track")) for n in v if fields.published(n.get("track"), k)]
                  for k, v in (p.get("lists") or {}).items()}
    for track, names in fields.HELD.items():
        for f in names:
            (p.get("summary") or {}).pop(f"{'solicitations' if track == 'solicitation' else track}_with_{f}", None)
    return p


def quotes_of(r: dict) -> list[str]:
    out = []
    for k, v in r.items():
        if k.endswith("_quote") and v:
            out.append(v)
        if k.endswith("_quotes") and v:
            out += list(v)
    return out


def interesting(r: dict, track: str) -> bool:
    if track == "sources_sought":
        return bool(r.get("sole_source_intent") or r.get("incumbent_quote") or r.get("stated_value"))
    # LPTA or lowest price counts only for skilled services (priority 3 in the prompt); on janitorial or
    # supply-like services it is the norm, and listing them doubled the prompt.
    return bool(r.get("incumbent_quote") or r.get("stated_value") or r.get("evaluation_basis") == "highest_technically_rated"
                or (r.get("evaluation_basis") in ("lpta", "lowest_price") and skilled(r)))


SKILLED_PSC = ("R", "D", "B", "A")


def skilled(r: dict) -> bool:
    """Professional, IT, special-studies or R&D services, by the first letter of the product service code."""
    return (r.get("psc") or "")[:1].upper() in SKILLED_PSC


def deadline_open(r: dict, today: str) -> bool | None:
    d = (r.get("response_deadline") or "")[:10]
    return None if not d else d >= today


def q(s: str | None, n: int = 220) -> str:
    """A quoted sentence, cut to n characters for the prompt (a quote taken from the cut text is still in
    the full sentence, so check_pick still finds it). Keeps the post call to about half the tokens."""
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0]


def line(i: int, r: dict, track: str, today: str) -> str:
    desc = re.sub(r"\s+", " ", r.get("description") or "")[:250]
    op = deadline_open(r, today)
    dl = f"deadline {r.get('response_deadline') or '-'}" + ("" if op is None else (" (open)" if op else " (passed)"))
    # 2026-11-30: plain names, titles and kinds of work, no codes (the Nov 23 picks copied "NAWC Training Systems
    # Div", "PSC DA10" and "INL" from these lines)
    from .opening import group_of
    bits = [f"[{i}] {'SOURCES SOUGHT' if track == 'sources_sought' else 'SOLICITATION'}: {words.clean_title(r['title'], 250)}",
            f"agency: {words.agency_name(r)}", f"office as SAM.gov writes it: {r.get('office') or '-'}", dl,
            f"kind of work: {group_of(r) or '-'}" + (" (professional service)" if skilled(r) else ""),
            f"set-aside field: {words.set_aside(r.get('set_aside_sam')) or 'none'}"]
    if r.get("sole_source_intent"):
        bits.append(f'plans sole source to: {r["sole_source_intent"]} ("{q(r["sole_source_intent_quote"])}")')
    if r.get("incumbent_quote"):
        who = " / ".join(x for x in (r.get("incumbent_firm"), r.get("incumbent_contract_number")) if x)
        bits.append(f'incumbent: {who} ("{q(r["incumbent_quote"])}")')
    if r.get("stated_value"):
        bits.append(f'stated value: {r["stated_value"]} {r.get("stated_value_what") or ""} ("{q(r["stated_value_quote"])}")')
    if r.get("evaluation_basis"):
        bits.append(f'evaluation: {LABELS[r["evaluation_basis"]]} ("{q(r["evaluation_basis_quote"])}")')
    if r.get("contract_type"):
        bits.append("contract type: " + ", ".join(r["contract_type"]))
    bits.append(f"description: {desc}")
    return " | ".join(bits)


_MONEY = re.compile(r"\$\s?([\d,]+(?:\.\d+)?)\s*(billion|million|thousand|[BMK])?\b", re.I)
_MULT = {"b": 1e9, "billion": 1e9, "m": 1e6, "million": 1e6, "k": 1e3, "thousand": 1e3}


def dollars(text: str) -> list[tuple[float, float]]:
    out = []
    for num, unit in _MONEY.findall(text or ""):
        mult = _MULT.get((unit or "").lower(), 1.0)
        v = float(num.replace(",", "")) * mult
        dec = len(num.split(".")[1]) if "." in num else 0
        out.append((v, max(0.5 * mult / 10 ** dec, 0.01 * v)))
    return out


def check_pick(p: dict, cands: list[tuple[dict, str]]) -> str | None:
    i = p.get("index")
    if not isinstance(i, int) or not 0 <= i < len(cands):
        return f"bad index {i}"
    r, track = cands[i]
    q = norm(p.get("quote"))
    if len(q) < 10:
        return "quote too short"
    if not any(q in norm(t) for t in quotes_of(r) + [r.get("description")]):
        return "quote not found in the notice's checked quotes or description"
    allowed = [v for v, _ in dollars(r.get("stated_value_quote") or "")] + [v for v, _ in dollars(r.get("stated_value") or "")]
    # checked as the email shows it (words.tidy rounds by words.round_money), so a figure must be the notice's
    # stated value in the house rounding ("$316 million" for $315,700,000), not merely near it
    if bad := words.money_problems(words.money(f"{p.get('headline')} {p.get('why')}"), allowed):
        return bad[0].replace("a stated value", "the notice's stated value")
    text = f"{p.get('headline')} {p.get('why')}"
    if re.search(r"sole[\s-]source", text, re.I) and not r.get("sole_source_intent"):
        return "says sole source but the notice has no sole-source value"
    if re.search(r"\bincumbent\b", text, re.I) and not r.get("incumbent_quote"):
        return "says incumbent but the notice has no incumbent value"
    if re.search(r"\bLPTA\b|lowest[\s-]price[\s,-]+technically", text, re.I) and r.get("evaluation_basis") != "lpta":
        return "says LPTA but the notice's evaluation basis is not lpta"
    return None


# A stated value that is not the size of the work being bought (2026-11-30): the 2026-11-16 "Largest stated values"
# listed FDIC loan-servicing RFIs at "approximately $25 billion" and "approximately $10 billion" (the portfolios'
# "aggregate book value") and a Savannah River warehousing notice at "about $800M" ("valued at about $800M in
# inventory"). Those notices stay in the full Stated values list, where the sentence is shown with each value.
NOT_THE_WORK = re.compile(
    r"\bbook value|\bportfolios?\b|\bin inventory\b|\binventory (?:valu|worth)|\bunpaid principal|\bloan balances?\b"
    r"|\bassets? (?:valu|worth|under management)|\b(?:property|market|appraised|insured) value|\bvalue of (?:the )?"
    r"(?:assets|inventory|property|loans|collateral|portfolio)", re.I)


def describes_the_work(r: dict) -> bool:
    """False when the stated value's sentence describes assets the contractor would handle (a loan portfolio's book
    value, inventory on hand) rather than the contract: such values are left out of the largest-values list."""
    return not NOT_THE_WORK.search(f"{r.get('stated_value_quote') or ''} {r.get('stated_value') or ''}")


_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"]
_DUE_WORDS = re.compile(r"\b(?:due|respon\w*|clos\w*|until|deadline|submit\w*|no later than)\b", re.I)


def drop_deadline_sentences(why: str, deadline: str | None) -> str:
    """``why`` without sentences that restate the response deadline ("Responses are due 2026-12-08."), which the
    page and the email already show beside each pick (2026-11-30). Kept as is if nothing would be left."""
    d = (deadline or "")[:10]
    try:
        day = dt.date.fromisoformat(d)
    except ValueError:
        return why
    forms = [re.escape(d), rf"\b{_MONTHS[day.month - 1]}\.?\s+{day.day}\b", rf"\b{_MONTHS[day.month - 1][:3]}\.?\s+{day.day}\b",
             rf"\b{day.month}/{day.day}(?:/\d{{2,4}})?\b"]
    date_rx = re.compile("|".join(forms), re.I)
    sents = re.split(r"(?<=[.!?])\s+(?=[A-Z])", why.strip())
    kept = [x for x in sents if not (date_rx.search(x) and _DUE_WORDS.search(x))]
    return " ".join(kept) if kept else why


def tidy_pick(p: dict, r: dict) -> dict:
    """A kept pick in the house style (2026-11-30, words.tidy): no "responses are still open" filler, no NAICS or PSC
    codes, no "word/word" slashes, dollar figures in words; an abbreviation in the explanation spelled out from the
    notice's own text where it has one. Abbreviations still unexplained are listed under ``style_warnings``."""
    text = " ".join(str(v) for k, v in r.items() if isinstance(v, str))
    known = " ".join(x for x in (words.agency_name(r), r.get("sole_source_intent"), r.get("incumbent_firm"),
                                 r.get("sub_tier")) if x)
    headline = words.tidy(p["headline"]).rstrip(".")
    why = words.expand_acronyms(words.tidy(p["why"]), text, known)
    out = {**p, "headline": headline, "why": why}
    warn = [f"unexplained abbreviation: {a}" for a in words.unexplained(f"{headline} {why}", known)]
    return out | ({"style_warnings": warn} if warn else {})


def fact(r: dict, track: str) -> dict:
    keep = ["notice_id", "sam_link", "solicitation_number", "title", "notice_type", "agency", "sub_tier", "office",
            "posted", "response_deadline", "set_aside_sam", "naics", "psc", "evaluation_basis", "evaluation_basis_quote",
            "relative_importance_quote", "evaluation_factors", "contract_type", "stated_value", "stated_value_what",
            "stated_value_quote", "incumbent_firm", "incumbent_contract_number", "incumbent_quote",
            "sole_source_intent", "sole_source_intent_quote"]
    return {"track": track} | {k: r.get(k) for k in keep if k in r}


def summarize(sol: list[dict], ss: list[dict]) -> dict:
    from collections import Counter
    return {
        "solicitations": len(sol), "sources_sought": len(ss),
        "solicitations_new": sum(1 for r in sol if r.get("new_in_week")),
        "sources_sought_new": sum(1 for r in ss if r.get("new_in_week")),
        "evaluation_basis": dict(Counter(r["evaluation_basis"] for r in sol if r.get("evaluation_basis")).most_common()),
        "evaluation_basis_found": sum(1 for r in sol if r.get("evaluation_basis")),
        "contract_type": dict(Counter(t for r in sol for t in (r.get("contract_type") or [])).most_common()),
        "solicitations_with_value": sum(1 for r in sol if r.get("stated_value")),
        "sources_sought_with_value": sum(1 for r in ss if r.get("stated_value")),
        "solicitations_with_incumbent": sum(1 for r in sol if r.get("incumbent_quote")),
        "sources_sought_with_incumbent": sum(1 for r in ss if r.get("incumbent_quote")),
        "sole_source_intent": sum(1 for r in ss if r.get("sole_source_intent")),
        "no_document_text": sum(1 for r in sol + ss if not r.get("files_read")),
    }


def call_model(prompt: str, client=None) -> tuple[list[dict], dict]:
    from topic_mail import anthropic_client
    c = client or anthropic_client(default_headers={"anthropic-workspace-id": os.environ["ANTHROPIC_WORKSPACE_ID"]}
                                    if os.environ.get("ANTHROPIC_WORKSPACE_ID") else None)
    r = c.messages.create(model=MODEL, max_tokens=8000, output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
                          messages=[{"role": "user", "content": prompt}])
    if r.stop_reason != "end_turn":
        raise RuntimeError(f"model stop_reason={r.stop_reason}")
    picks = json.loads(next(b.text for b in r.content if b.type == "text"))["picks"]
    pin, pout = PRICE_PER_MTOK[MODEL]
    usage = {"model": MODEL, "input_tokens": r.usage.input_tokens, "output_tokens": r.usage.output_tokens,
             "cost_usd": round((r.usage.input_tokens * pin + r.usage.output_tokens * pout) / 1e6, 4)}
    return picks, usage


def build(sol: list[dict], ss: list[dict], picks: list[dict], usage: dict, cands, week_start: str, today: str) -> dict:
    kept, dropped = [], []
    for p in picks:
        why_not = check_pick(p, cands)
        if why_not:
            dropped.append({**p, "dropped_because": why_not})
            continue
        r, track = cands[p["index"]]
        kept.append(tidy_pick({"headline": p["headline"].strip(),
                               "why": drop_deadline_sentences(p["why"].strip(), r.get("response_deadline")),
                               "quote": p["quote"].strip(), "notice": fact(r, track)}, r))
        if len(kept) == MAX_PICKS:
            break
    week_end = (dt.date.fromisoformat(week_start) + dt.timedelta(days=6)).isoformat()
    def amount(r):
        m = re.search(r"\$\s?([\d,]+(?:\.\d+)?)\s*(billion|million|[BM]\b)?", r.get("stated_value") or "", re.I)
        if not m:
            return 0.0
        return float(m.group(1).replace(",", "")) * {"b": 1e9, "billion": 1e9, "m": 1e6, "million": 1e6}.get((m.group(2) or "").lower(), 1)
    valued = sorted([(r, "solicitation") for r in sol if r.get("stated_value")] + [(r, "sources_sought") for r in ss if r.get("stated_value")],
                    key=lambda x: -amount(x[0]))
    valued = [(r, t) for r, t in valued if describes_the_work(r)]
    lists = {
        "largest_values": [fact(r, t) for r, t in valued[:10]],
        "sole_source_intent": [fact(r, "sources_sought") for r in ss if r.get("sole_source_intent")],
        "incumbent": [fact(r, "solicitation") for r in sol if r.get("incumbent_quote")]
                     + [fact(r, "sources_sought") for r in ss if r.get("incumbent_quote")],
        "stated_value": [fact(r, "solicitation") for r in sol if r.get("stated_value")]
                        + [fact(r, "sources_sought") for r in ss if r.get("stated_value")],
    }
    # how many notices the picks were chosen from: the email says "k picked from n" (2026-12-01 rule: a capped list
    # says how many qualified)
    summary = {**summarize(sol, ss), "pick_candidates": len(cands)}
    return scrub_post({"week_start": week_start, "week_end": week_end, "as_of": today, "summary": summary,
                       "picks": kept, "dropped": dropped, "lists": lists, "usage": usage,
                       "built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})


def post_problems(path: Path) -> list[str]:
    """The model_calls problems a saved post recorded (weekly.py and email.py hold such a post). A post with no
    record (built before 2026-12-06) has none here; email.py holds a --send of it all the same."""
    return list((json.loads(path.read_text()).get("model_calls") or {}).get("problems") or [])


def held_post(path: Path) -> bool:
    """Whether a saved post recorded failed model calls: a rerun builds it again."""
    try:
        return bool(post_problems(path))
    except (OSError, ValueError):
        return False


def spent_usd(*calls: dict | None) -> float:
    """What the post's model calls cost: the picks' usage, the opening and the subject (each with a usage)."""
    usages = [calls[0]] + [(c or {}).get("usage") for c in calls[1:]]
    return sum(float((u or {}).get("cost_usd") or 0) for u in usages)


def main(argv=None, client=None) -> int:
    ap = argparse.ArgumentParser(prog="solicitations.digest")
    ap.add_argument("publish", type=Path, help="folder with data/solicitations/<week>.parquet and data/sources_sought/<week>.parquet")
    ap.add_argument("--week", default=None, help="week start (default: the latest in the folder)")
    ap.add_argument("--max-usd", type=float, required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--replace", action="store_true", help="rebuild an existing post (kept as <week>.replaced-<time>.json)")
    ap.add_argument("--today", default=None, help="as-of date for open/passed deadlines (default: today, UTC)")
    ap.add_argument("--model-failures", type=Path, default=None,
                    help="JSON list of notices the extraction gave no answer for (weekly.py, run.unanswered)")
    a = ap.parse_args(argv)
    # Every model call this post rests on, recorded in the post (model_calls) so email.py can hold the send when
    # any failed (topic_mail.LLMCheck, the owner's rule of 2026-12-05): a missing ANTHROPIC_API_KEY and the opening
    # and subject calls below hold; the extraction's unanswered notices are item failures (they hold only past half
    # of the notices asked). A sentence or subject turned down by this repo's own checks is not a failure.
    llm = LLMCheck()
    failures_in = json.loads(a.model_failures.read_text()) if a.model_failures else {"items": 0, "failures": []}
    if isinstance(failures_in, list):   # the earlier form, a bare list with no count: the share can't be told
        failures_in = {"items": 0, "failures": failures_in}
    llm.items(int(failures_in.get("items") or 0))   # the notices the extraction was asked to read, both tracks
    for f in failures_in["failures"]:   # named and missing: an error
        what = f"extraction {f.get('profile')} {f.get('notice_id')}"
        (llm.refused if f.get("kind") == "refused" else llm.item_failed)(what, f.get("error"))
    today = a.today or dt.datetime.now(dt.timezone.utc).date().isoformat()
    sol, ss = load(a.publish, a.week)
    week_start = sol[0]["week_start"]
    path = POSTS / f"{week_start}.json"
    if path.exists() and not a.dry_run and not a.replace:
        if not held_post(path):
            print(f"{path} exists; one post a week, nothing built")
            return 0
        # a post whose model calls failed was never sent (email.py holds it): a rerun builds it again, in place
        print(f"{path} exists but its model calls failed; building it again", file=sys.stderr)
    cands = [(r, "sources_sought") for r in ss if interesting(r, "sources_sought")] + \
            [(r, "solicitation") for r in sol if interesting(r, "solicitation")]
    prompt = PROMPT.format(n_sol=len(sol), n_ss=len(ss), n=len(cands), lo=min(3, len(cands)), hi=MAX_PICKS, today=today,
                           lines="\n".join(line(i, r, t, today) for i, (r, t) in enumerate(cands)))
    if MODEL not in PRICE_PER_MTOK:   # DIGEST_MODEL set to a model with no price: its cost can't be held to the limit
        print(f"no price for {MODEL} in prompts.yaml digest.price_per_mtok; no post", file=sys.stderr)
        return 1
    pin, pout = PRICE_PER_MTOK[MODEL]
    est = len(prompt) / 3.5 * pin / 1e6 + 8000 * pout / 1e6
    print(json.dumps({"candidates": len(cands), "prompt_chars": len(prompt), "estimated_max_usd": round(est, 3)}), file=sys.stderr)
    if est > a.max_usd:
        print(f"over the spending limit: estimate ${est:.2f} is over --max-usd {a.max_usd}; no post", file=sys.stderr)
        return 1
    # A failed picks call raises: no post, weekly.py stops, nothing is published or sent.
    picks, usage = call_model(prompt, client) if cands else ([], {})
    if cands:
        llm.ok()
    post = build(sol, ss, picks, usage, cands, week_start, today)
    # The written opening: a second, smaller call, checked sentence by sentence in code (opening.py). It never
    # raises; a failed check leaves the opening out of the post and the email, and the reasons in the post file.
    from . import opening
    opening_written = opening.write(post, sol, ss, client, llm=llm)   # its cost counts even when scrub drops it
    post["opening"] = opening.scrub(opening_written)
    # The email subject: a third, cheap call for the top pick, checked in code (subject.py); never raises.
    from . import subject
    post["subject"] = subject.write(post, client, llm=llm)
    from topic_mail import retry_waited
    post["model_calls"] = {**llm.summary(), "notes": llm.notes, "problems": llm.problems,
                           "retry_waited_s": round(retry_waited(), 1)}   # seconds spent waiting to retry the calls above
    if llm.notes:
        print(f"{len(llm.notes)} item(s) failed upstream, under the share that holds a week: " + " | ".join(llm.notes[:5]),
              file=sys.stderr)
    if llm.problems:
        print("model calls failed; the email will be held: " + " | ".join(llm.problems), file=sys.stderr)
    print(json.dumps({"subject": post["subject"]}, indent=1, ensure_ascii=False), file=sys.stderr)
    print(json.dumps({"opening": {k: post["opening"].get(k) for k in ("status", "text", "problems")}
                      if post["opening"] else None}, indent=1, ensure_ascii=False), file=sys.stderr)
    print(json.dumps({"week": week_start, "summary": post["summary"], "picks": [p["headline"] for p in post["picks"]],
                      "dropped": [(d["headline"], d["dropped_because"]) for d in post["dropped"]], "usage": usage},
                     indent=1), file=sys.stderr)
    # the running total of the three calls against the same limit: over it, no post is written, so weekly.py
    # stops the run and the workflow publishes and sends nothing
    spent = spent_usd(usage, opening_written, post["subject"])
    print(json.dumps({"spent_usd": round(spent, 4)}), file=sys.stderr)
    if spent > a.max_usd:
        print(f"over the spending limit: the post's model calls cost ${spent:.2f}, --max-usd {a.max_usd}; no post",
              file=sys.stderr)
        return 1
    if path.exists() and a.replace and not a.dry_run:
        path.rename(path.with_name(f"{week_start}.replaced-{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%S}.json"))
    out = path if not a.dry_run else ROOT / "work" / f"post_dry_{week_start}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(post, indent=1, ensure_ascii=False, default=str) + "\n")
    print(f"wrote {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
