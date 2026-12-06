"""The email subject (2026-11-30): "RFP Watch: <short version of the week's top pick>", no date.

The way federal-ja-documents writes its subject (digest model.subject_options + verify.choose_subject): after the
picks are checked (digest.build), one cheap call (the subject: stage in prompts.yaml, Haiku) sees only the top
pick's checked headline and explanation and its notice's facts, and returns three options, longest to shortest,
without the prefix. Code takes the first one that
* fits SUBJECT_MAX_CHARS with the prefix,
* has no date, month, "week of", question or exclamation mark, slash, or hype word,
* has only numbers and dollar figures the pick or its notice states (a dollar figure is shown in the house
  rounding, words.round_money: "$7.5 billion" for "$7,500,000,000", "$316 million" for "$315,700,000"), and
* has only names (capitalised words after the first) that are in the pick or its notice.
If none passes, or the call fails, the subject is the top pick's headline cut at a word. A failed call (not a
turned-down option) is also recorded in the post's model_calls, and the email is then held, not sent (2026-12-06).
A week with no picks has the name alone. The result is kept in the post file (``subject``), so the email makes no model call.
"""
from __future__ import annotations

import json
import os
import re

from . import words
from .config import CONFIG

_CFG = CONFIG["subject"]   # prompts.yaml
T = CONFIG["text"]
MODEL = _CFG["model"]
SUBJECT_MAX_CHARS = _CFG["max_chars"]
PRICE_PER_MTOK = {k: tuple(v) for k, v in _CFG["price_per_mtok"].items()}

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["options"],
          "properties": {"options": {"type": "array", "items": {"type": "string"}}}}

MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december")
DATE = re.compile(r"\b(?:" + "|".join(MONTHS) + r"|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\b\.?\s*\d|"
                  r"\bweek of\b|\b\d{1,2}/\d{1,2}\b|\b20\d\d-\d\d|\b(?:" + "|".join(m for m in MONTHS if m != "may")
                  + r")\b", re.I)
HYPE = re.compile(r"\b(shocking|massive|whoa|stunning|huge|bombshell|explosive|unprecedented|must-read)\b", re.I)
NUMBER_WORDS = ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen twenty "
                "thirty forty fifty hundred thousand dozen").split()


def prefix() -> str:
    return T["subject"].format(name=T["name"], top="")


def room() -> int:
    return SUBJECT_MAX_CHARS - len(prefix())


def source_text(pick: dict) -> str:
    """What a subject may draw on: the pick's checked headline and explanation and its notice's facts."""
    n = pick.get("notice") or {}
    bits = [pick.get("headline"), pick.get("why"), pick.get("quote"), n.get("title"), words.clean_title(n.get("title")),
            n.get("agency"), n.get("sub_tier"), n.get("office"), words.agency_name(n), n.get("sole_source_intent"),
            n.get("sole_source_intent_quote"), n.get("incumbent_firm"), n.get("incumbent_contract_number"),
            n.get("incumbent_quote"), n.get("stated_value"), words.money(n.get("stated_value")),
            n.get("stated_value_what"), n.get("stated_value_quote"), n.get("solicitation_number")]
    return " ".join(str(b) for b in bits if b)


def card(pick: dict) -> str:
    n = pick.get("notice") or {}
    lines = [f"Headline: {pick.get('headline') or ''}", f"Why: {pick.get('why') or ''}",
             f"Agency: {words.agency_name(n)}", f"Notice title: {words.clean_title(n.get('title'))}",
             f"Kind: {n.get('notice_type') or ''}"]
    for k, label in (("sole_source_intent", "Planned sole-source award to"), ("incumbent_firm", "Incumbent"),
                     ("stated_value", "Stated value")):
        if n.get(k):
            lines.append(f"{label}: {words.money(n[k])}")
    return "\n".join(lines)


def _norm(s: str) -> str:
    s = str(s or "").replace("’", "'").replace("‘", "'").replace("–", "-").replace("—", "-")
    return " ".join(s.split()).casefold()


def _dollars(s: str) -> list[tuple[float, float]]:
    from .digest import dollars
    return dollars(s)


def check(text: str, pick: dict) -> list[str]:
    """Problems with one subject option (empty list = fine)."""
    out = []
    src = source_text(pick)
    hay = _norm(src)
    if m := DATE.search(text):
        out.append(f"date: {m.group(0)!r}")
    if m := re.search(r"[?!/]", text):
        out.append(f"character not allowed: {m.group(0)!r}")
    if m := HYPE.search(text):
        out.append(f"hype word: {m.group(0)!r}")
    if p := words.problems(text):
        out += p
    # as the subject is sent (words.money, see choose and subject): the house rounding of an amount in the source
    out += [b.replace("is not a stated value", "not in the pick or its notice")
            for b in words.money_problems(words.money(text), [v for v, _ in _dollars(src)])]
    no_money = re.sub(r"\$\s?[\d,.]+\s*(?:billion|million|thousand|[BMK]\b)?", " ", text, flags=re.I)
    src_numbers = set(re.findall(r"\d+(?:\.\d+)?", src.replace(",", "")))
    for num in re.findall(r"\d[\d,]*(?:\.\d+)?", no_money):
        if num.replace(",", "") not in src_numbers:
            out.append(f"number {num!r} not in the pick or its notice")
    for w in re.findall(r"\b(?:" + "|".join(NUMBER_WORDS) + r")\b", no_money, re.I):
        if not re.search(r"\b" + w.lower() + r"\b", hay):
            out.append(f"number {w!r} not in the pick or its notice")
    for w in re.findall(r"[A-Za-z][\w&'’.-]*", no_money)[1:]:
        core = re.sub(r"['’]s$", "", w).strip(".'’-")
        if core[:1].isupper() and _norm(core) not in hay and core.upper() not in words.ABBREVIATIONS_OK:
            out.append(f"name not in the pick or its notice: {core!r}")
    return out


def choose(options: list, pick: dict, max_chars: int) -> tuple[str | None, list[dict]]:
    """(the first option that fits max_chars and passes check, or None; the options turned down, with reasons)."""
    turned_down = []
    for o in options or []:
        o = words.money(" ".join(str(o or "").split()).rstrip("."))   # dollar figures in the house rounding
        if o.startswith(prefix()):
            o = o[len(prefix()):].strip()
        if not o:
            continue
        problems = check(o, pick)
        if len(o) > max_chars:
            problems.insert(0, f"longer than {max_chars} characters ({len(o)})")
        if not problems:
            return o, turned_down
        turned_down.append({"value": o, "reason": "; ".join(problems)})
    return None, turned_down


def fallback(pick: dict | None) -> str:
    return words.cut(words.tidy(pick["headline"]).rstrip("."), room()) if pick else ""


def subject(post: dict) -> str:
    """The email subject for a post: the stored, checked subject; or the top pick's headline cut at a word; or the
    name alone for a week with no picks."""
    picks = post.get("picks") or []
    top = None
    s = post.get("subject") or {}
    if picks and s.get("text") and len(s["text"]) <= room() and not check(s["text"], picks[0]):
        top = words.money(s["text"])
    elif picks:
        top = fallback(picks[0])
    if top and DATE.search(top):   # never a date in a subject (2026-11-30), even in a headline
        top = None
    return T["subject"].format(name=T["name"], top=top) if top else T["name"]


def call_model(pick: dict, client=None) -> tuple[list[str], dict]:
    from topic_mail import anthropic_client
    c = client or anthropic_client(default_headers={"anthropic-workspace-id": os.environ["ANTHROPIC_WORKSPACE_ID"]}
                                    if os.environ.get("ANTHROPIC_WORKSPACE_ID") else None)
    prompt = _CFG["prompt"].replace("<<MAX>>", str(room())).replace("<<PREFIX>>", prefix().strip())
    r = c.messages.create(model=MODEL, max_tokens=_CFG["max_tokens"],
                          output_config={"effort": _CFG["effort"], "format": {"type": "json_schema", "schema": SCHEMA}},
                          messages=[{"role": "user", "content": prompt + "\n\n" + card(pick)}])
    if r.stop_reason != "end_turn":
        raise RuntimeError(f"model stop_reason={r.stop_reason}")
    options = json.loads(next(b.text for b in r.content if b.type == "text"))["options"]
    pin, pout = PRICE_PER_MTOK[MODEL]
    usage = {"model": MODEL, "input_tokens": r.usage.input_tokens, "output_tokens": r.usage.output_tokens,
             "cost_usd": round((r.usage.input_tokens * pin + r.usage.output_tokens * pout) / 1e6, 5)}
    return [str(o) for o in options], usage


def write(post: dict, client=None, llm=None) -> dict:
    """{"text", "source": model|fallback|none, "options", "turned_down", "problems", "usage"}. Never raises. A failed
    call falls back to the headline and is recorded in llm (topic_mail.LLMCheck), which holds the email's send;
    options this module's checks turn down are not a failed call."""
    picks = post.get("picks") or []
    if not picks:
        return {"text": None, "source": "none", "options": [], "turned_down": [], "problems": [], "usage": {}}
    try:
        options, usage = call_model(picks[0], client)
    except Exception as exc:  # noqa: BLE001 - recorded in llm (holds the send); the headline stands in for drafts
        if llm is not None:
            llm.failed("subject", exc)
        return {"text": fallback(picks[0]), "source": "fallback", "options": [], "turned_down": [],
                "problems": [f"{type(exc).__name__}: {exc}"], "usage": {}}
    if llm is not None:
        llm.ok()
    text, turned_down = choose(options, picks[0], room())
    return {"text": text or fallback(picks[0]), "source": "model" if text else "fallback", "options": options,
            "turned_down": turned_down, "problems": [], "usage": usage}
