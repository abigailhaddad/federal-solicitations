"""Plain words for the email (2026-11-30 quality pass on the Nov 23–29 email): SAM.gov's raw names, titles and
codes turned into what a reader would write, and the model's prose tidied of what the house rules ban.

* agency_name     "STATE, DEPARTMENT OF" -> "State Department", "DEPT OF THE NAVY" -> "Navy"; a sub-tier that says
                  nothing without its department ("OFFICE OF THE SECRETARY", "DEPARTMENTAL OFFICES") shows the
                  department instead, never a guessed parent
* naics_title     NAICS 541511 -> "Custom Computer Programming Services" (Census Bureau's 2022 titles, 2017 for
                  codes 2022 dropped; naics_titles.csv), or nothing
* set_aside       SAM.gov's set-aside field without its FAR citation, in plain words
* clean_title     a notice title without its leading product code ("J041--", "Q403-"), part and stock numbers,
                  shouting capitals, and cut at a word (cut)
* money           "$40,000,000,000" -> "$40 billion", "$7.5B" -> "$7.5 billion", "approximately $2.0B" -> "about $2
                  billion"; amounts of $1 million or more rounded by round_money (2026-11-30 house rule: "$316
                  million", never "$315.7 million"); under $1 million left in full
* money_problems  dollar figures in checked text that are not a source amount in round_money's form
* tidy            a pick's headline or explanation without "responses are still open" filler, NAICS/PSC codes, or
                  "word/word" slashes, with its dollar figures in one style
* expand_acronyms an abbreviation in an explanation spelled out from the notice's own "Words (ABBR)", when it has one

Every word list and name is in prompts.yaml (plain:).
"""
from __future__ import annotations

import csv
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path

from .config import CONFIG

P = CONFIG["plain"]
ACRONYMS = {a.upper(): a for a in P["acronyms"]}
ABBREVIATIONS_OK = {a.upper() for a in P["abbreviations_ok"]}
SMALL = set(P["small_words"])
SHORT_WORDS = set(P["short_words"])
DANGLING = set(P["dangling_words"])


def _squash(s) -> str:
    return " ".join(str(s or "").split())


# ── names ─────────────────────────────────────────────────────────────────

def _word_case(w: str, first: bool, name: bool = False) -> str:
    """One word of an all-capitals name or title in title case: known abbreviations, words with digits and short
    non-words stay in capitals."""
    core = w.strip("(),.:;\"'")
    if not core:
        return w
    up = core.upper()
    if up in ACRONYMS:
        return w.replace(core, ACRONYMS[up])
    if any(ch.isdigit() for ch in core) or not core.isalpha() and not re.fullmatch(r"[A-Za-z]+(?:[-'’/&][A-Za-z]+)+", core):
        return w
    if "-" in core or "/" in core or "&" in core:
        parts = re.split(r"([-/&])", core)
        return w.replace(core, "".join(p if p in "-/&" else _word_case(p, first and i == 0, name)
                                       for i, p in enumerate(parts)))
    low = core.lower()
    if low in SMALL and not first:
        return w.replace(core, low)
    if core.isupper() and not (name and len(core) > 3) and not looks_like_a_word(core):
        return w   # "BPA", "MACC", "VASNHCS": an abbreviation, not a word
    return w.replace(core, core[:1].upper() + core[1:].lower())


def looks_like_a_word(core: str) -> bool:
    """A guess, for an all-capitals word, that it is a word ("ACTUATOR", "TUBE") and not an abbreviation ("MACC",
    "VASNHCS"): a listed short word; or four to seven letters with two vowels and no run of four consonants; or
    eight or more letters, a quarter of them vowels ("CONSTRUCTION"). Known abbreviations that pass (USACE) are in
    plain.acronyms."""
    low = core.lower()
    vowels = sum(c in "aeiouy" for c in low)
    if len(low) <= 3:
        return low in SHORT_WORDS or low in SMALL
    if len(low) >= 8:
        return vowels / len(low) >= 0.25
    return vowels >= 2 and not re.search(r"[^aeiouy]{4}", low)


def title_case(s: str, name: bool = False) -> str:
    """s in title case. name=True for an agency's name, whose words are words ("DRUG"), not abbreviations."""
    words = _squash(s).split(" ")
    return " ".join(_word_case(w, i == 0, name) for i, w in enumerate(words) if w)


def _general_name(raw: str) -> str:
    s = re.sub(r"\s*\([A-Z&]{2,}\)\s*$", "", _squash(raw))          # "DEFENSE HEALTH AGENCY (DHA)"
    m = re.fullmatch(r"(.+), DEPARTMENT OF(?: THE)?", s)
    if m:
        s = f"DEPARTMENT OF {m.group(1)}"
    s = re.sub(r"^DEPT OF (?:THE )?", "DEPARTMENT OF ", s)
    s = re.sub(r"^US ", "U.S. ", s)
    return title_case(s, name=True)


def _name(raw: str) -> str:
    raw = _squash(raw)
    return P["names"].get(raw) or _general_name(raw)


def agency_name(n: dict) -> str:
    """The office a reader would name for a notice: its sub-tier in plain words, or its department when the sub-tier
    is the department itself or says nothing on its own."""
    dept, sub = _squash(n.get("agency")), _squash(n.get("sub_tier"))
    generic = sub in P["generic_sub_tiers"] or any(sub.startswith(x) for x in P["generic_sub_tier_starts"])
    if sub and sub != dept and not generic:
        return _name(sub)
    return _name(dept or sub) if (dept or sub) else ""


# ── codes ─────────────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def _naics() -> dict[str, str]:
    with open(Path(__file__).with_name("naics_titles.csv"), newline="", encoding="utf-8") as fh:
        return {r["code"]: r["title"] for r in csv.DictReader(fh)}


def naics_title(code) -> str | None:
    return _naics().get(str(code or "").strip()) or None


def set_aside(v) -> str | None:
    """SAM.gov's set-aside field in plain words, or None for none ("No Set aside used" included)."""
    v = _squash(v)
    if not v or v in P["no_set_aside"]:
        return None
    return P["set_asides"].get(v) or re.sub(r"\s*\(FAR [\d.]+\)", "", v)


# ── titles ────────────────────────────────────────────────────────────────

_PSC_PREFIX = re.compile(r"^\s*(?:[A-Z0-9]{1,4}\s*--+\s*|[A-Z][0-9][0-9A-Z]{2}-(?=[A-Za-z]))")
_DOC_PREFIX = re.compile(r"^(?:\*+\s*)?(?:RFP|RFQ|RFI|sources sought)(?:\s*\*+)?\s*[-:]?\s+(?=\S)", re.I)
_NSN = re.compile(r",?\s*(?:\bNSN\s*:?\s*)?\b\d{4}-\d{2}-\d{3}-\d{4}[A-Z]{0,2}\b")
_PART = re.compile(r",?\s*\bP/?N\s*[:#]?\s*[A-Z0-9][A-Z0-9-]{3,}\b", re.I)


def cut(s: str, n: int) -> str:
    """s cut at a word to at most n characters, ending in an ellipsis, never on a small word or punctuation (the
    rule of federal-ja's render._shorten and congress-common's markdown.truncate)."""
    s = _squash(s)
    if len(s) <= n:
        return s
    words = s[:n].rsplit(" ", 1)[0].split()
    while len(words) > 1 and (words[-1].lower().strip(",;:") in DANGLING or words[-1] in {"—", "-", "–", "&"}):
        words.pop()
    return " ".join(words).rstrip(",;:—–-&(") + "…"


def clean_title(t, n: int | None = None) -> str:
    s = _squash(t)
    s = _PSC_PREFIX.sub("", s)
    s = _DOC_PREFIX.sub("", s)
    s = _PART.sub("", s)
    s = _NSN.sub("", s).strip(" ,;:-")
    letters = [c for c in s if c.isalpha()]
    if letters and sum(c.isupper() for c in letters) / len(letters) > 0.6:
        s = title_case(s)
    else:   # mixed case: only the shouted words ("Front ACTUATOR")
        s = " ".join(_word_case(w, i == 0) if re.fullmatch(r"[A-Z]{6,}[,.:;]?", w) else w
                     for i, w in enumerate(s.split(" ")))
    s = _squash(s)
    return cut(s, n or P["title_max"]) if s else _squash(t)


# ── money ─────────────────────────────────────────────────────────────────

_MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)(?:\s*(billion|million|thousand|bn|mm)\b|([BMK])\b)?", re.I)
_UNIT = {"billion": Decimal(10) ** 9, "bn": Decimal(10) ** 9, "b": Decimal(10) ** 9, "million": Decimal(10) ** 6,
         "mm": Decimal(10) ** 6, "m": Decimal(10) ** 6, "thousand": Decimal(1000), "k": Decimal(1000)}


def round_money_parts(x) -> tuple[str, str, str]:
    """(sign, number, unit 'M' or 'B') for |x| >= $1 million, by the house rule for every Federal Data Stories
    newsletter (2026-11-30): under $10 million one decimal, ".0" dropped ($4.7 million, $5 million); $10 million to
    under $1 billion whole millions ($136 million from $135.6 million); $1 billion and up billions with one decimal,
    ".0" dropped ($1.5 billion from $1.53 billion, $40 billion; 2026-12-01). Half-up on the decimal value: $9.95
    million -> $10 million, $999.5 million -> $1 billion, $1.05 billion -> $1.1 billion."""
    d = x if isinstance(x, Decimal) else Decimal(repr(float(x)))
    sign, a = ("-" if d < 0 else ""), abs(d)

    def q(v: Decimal, places: int) -> str:
        r = f"{v.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP):f}"
        return r.rstrip("0").rstrip(".") if "." in r else r

    if Decimal(q(a / Decimal(10) ** 6, 1)) < 10:
        return sign, q(a / Decimal(10) ** 6, 1), "M"
    if Decimal(q(a / Decimal(10) ** 6, 0)) < 1000:
        return sign, q(a / Decimal(10) ** 6, 0), "M"
    return sign, q(a / Decimal(10) ** 9, 1), "B"


def round_money(x) -> str:
    """$4.7 million, $136 million, $1.5 billion (round_money_parts, in this email's word style)."""
    sign, n, u = round_money_parts(x)
    return f"{sign}${n} {'million' if u == 'M' else 'billion'}"


def _amount(v: Decimal) -> str | None:
    if v >= Decimal(10) ** 6:
        return round_money(v)
    if v == v.quantize(Decimal(1)):
        return f"${int(v):,}"
    return f"${v:,.2f}"


def money(s) -> str:
    """Every dollar figure in s in one style, the source's qualifier kept ("approximately" becomes "about")."""
    s = str(s or "")
    if not s:
        return s

    def one(m: re.Match) -> str:
        try:
            v = Decimal(m.group(1).replace(",", ""))
        except InvalidOperation:
            return m.group(0)
        unit = (m.group(2) or m.group(3) or "").lower()
        v *= _UNIT.get(unit, Decimal(1))
        return _amount(v) or m.group(0)

    s = re.sub(r"\b(?:approximately|approx\.?|roughly)\s+(?=\$)", "about ", s, flags=re.I)
    s = re.sub(r"~\s?(?=\$)", "about ", s)
    return _MONEY.sub(one, s)


def _value(m: re.Match) -> Decimal | None:
    try:
        v = Decimal(m.group(1).replace(",", ""))
    except InvalidOperation:
        return None
    return v * _UNIT.get((m.group(2) or m.group(3) or "").lower(), Decimal(1))


def money_problems(text: str, allowed) -> list[str]:
    """Dollar figures in text (as the email shows it, so after money()) that are not a source amount. A figure of
    $1 million or more must be the exact amount written in full or exactly round_money's form of one of the allowed
    amounts ("$316 million" for $315,700,000 passes; "$315.7 million", "$320 million" or "$315 million" fail). A
    smaller figure keeps the earlier tolerance: within half its last written digit, or 1%."""
    amounts = [Decimal(repr(float(a))) for a in allowed]
    out = []
    for m in _MONEY.finditer(text or ""):
        v = _value(m)
        if v is None:
            continue
        unit = (m.group(2) or m.group(3) or "").lower()
        if v >= Decimal(10) ** 6 or unit in ("million", "mm", "m", "billion", "bn", "b"):
            if unit:
                big = "billion" if unit in ("billion", "bn", "b") else "million"
                ok = any(round_money(a) == f"${_squash(m.group(1)).replace(',', '')} {big}" for a in amounts
                         if a >= Decimal(10) ** 6)
            else:
                ok = any(abs(v - a) < Decimal("0.005") for a in amounts)   # written in full: the exact amount
            if not ok:
                out.append(f"dollar figure {m.group(0).strip()!r} is not a stated value in the house rounding "
                           f"(round_money)")
        else:
            dec = len(m.group(1).split(".")[1]) if "." in m.group(1) else 0
            mult = _UNIT.get(unit, Decimal(1))
            tol = max(Decimal("0.5") * mult / Decimal(10) ** dec, Decimal("0.01") * v)
            if not any(abs(v - a) <= tol for a in amounts):
                out.append(f"dollar figure {float(v):,.0f} is not a stated value")
    return out


# ── a pick's prose ────────────────────────────────────────────────────────

_FILLER_CORE = (r"(?:(?:the )?responses?|the (?:notice|response period|comment period)|it|interested (?:parties|vendors|"
                r"firms|sources)|(?:other )?(?:firms|vendors|companies|parties))\s+(?:are|is|remains?|can|may)\s+"
                r"(?:still\s+)?(?:open|being accepted|accepting responses|respond|submit\w*|object|be submitted)"
                r"(?:\s+for (?:responses|comment))?")
FILLER = re.compile(r"\b" + _FILLER_CORE + r"|\b(?:still|remains?) open for responses\b|\bresponses (?:are )?still open\b|"
                    r"\bwhile responses (?:are )?(?:still )?open\b|\bstill accepting responses\b", re.I)
_FILLER_CLAUSE = re.compile(r"(?:,\s*|\s+)(?:and|while|with|as|so)\s+(?:" + _FILLER_CORE + r"|responses (?:are )?still open)"
                            r"[^.;]*", re.I)
CODES = re.compile(r"\s*\(?\b(?:under |using |with |in )?(?:the )?(?:NAICS|PSC|product (?:and )?service code)"
                   r"(?: code)?\s*:?\s*[A-Z0-9]{2,6}\b\)?", re.I)
_SLASH = re.compile(r"\b([A-Za-z][a-z]{2,}|[a-z]{3,})/([A-Za-z][a-z]{2,}|and|or)\b")


def _sentences(s: str) -> list[str]:
    return [x for x in re.split(r"(?<=[.!?])\s+(?=[A-Z])", _squash(s)) if x]


def drop_filler(s: str) -> str:
    """s without sentences or clauses that only say responses are open (the deadline is shown beside each pick)."""
    out = []
    for sent in _sentences(s):
        if not FILLER.search(sent):
            out.append(sent)
            continue
        cut_ = _FILLER_CLAUSE.sub("", sent).strip()
        if cut_ and not FILLER.search(cut_) and len(cut_.split()) >= 4:
            out.append(cut_ if cut_.endswith((".", "!", "?")) else cut_ + ".")
    return " ".join(out)


def drop_codes(s: str) -> str:
    s = CODES.sub("", s)
    return re.sub(r"\s+([.,;:])", r"\1", _squash(s))


def plain_slashes(s: str) -> str:
    return _SLASH.sub(lambda m: "or" if (m.group(1).lower(), m.group(2)) == ("and", "or") else f"{m.group(1)} and {m.group(2)}", s)


def tidy(s: str) -> str:
    s = money(plain_slashes(drop_codes(drop_filler(_squash(s)))))
    return s[:1].upper() + s[1:]


def problems(s: str) -> list[str]:
    """What tidy() removes, if any is still there (the email test runs this over every pick)."""
    out = []
    for name, rx in (("filler", FILLER), ("code", CODES), ("slash", _SLASH)):
        if m := rx.search(s or ""):
            out.append(f"{name}: {m.group(0).strip()!r}")
    return out


# ── abbreviations ─────────────────────────────────────────────────────────

_ABBR = re.compile(r"\b[A-Z]{2,6}\b(?!-\d)")   # not "EA" in "EA-18G", a designator


def _expansion(abbr: str, text: str) -> str | None:
    """The words a notice spells an abbreviation out as ("International Narcotics and Law Enforcement Affairs (INL)"),
    taken back from the parenthesis to the nearest capitalised word starting with the abbreviation's first letter
    that leaves at least as many capitalised words as the abbreviation has letters."""
    m = re.search(r"((?:[A-Za-z][\w&’'.-]*\s+){1,12})\(\s*" + abbr + r"\s*\)", text)
    if not m:
        return None
    words = m.group(1).split()
    caps = 0
    for i in range(len(words) - 1, -1, -1):
        w = words[i].strip("’'")
        if w[:1].isupper():
            caps += 1
        elif w.lower() not in SMALL:
            return None
        if w[:1].upper() == abbr[0] and w[:1].isupper() and caps >= len(abbr):
            out = " ".join(words[i:]).strip(",;:")
            return title_case(out) if out.isupper() else out
    return None


def unexplained(s: str, known: str) -> list[str]:
    """Abbreviations in s that are neither in the keep list nor part of a name the reader sees (known)."""
    known_up = set(re.findall(r"\b[A-Z]{2,6}\b", known or ""))
    return sorted({a for a in _ABBR.findall(s or "") if a not in ABBREVIATIONS_OK and a not in known_up
                   and not re.search(re.escape(a) + r"\s*\)", s)})


def expand_acronyms(s: str, notice_text: str, known: str = "") -> str:
    """s with each unexplained abbreviation spelled out on first use, from the notice's own text; one the notice
    doesn't spell out is left as it is."""
    for a in unexplained(s, known):
        exp = _expansion(a, notice_text or "")
        if not exp:
            continue
        again = len(re.findall(r"\b" + a + r"\b", s)) > 1
        s = re.sub(r"\b" + a + r"\b", exp + (f" ({a})" if again else ""), s, count=1)
    return s
