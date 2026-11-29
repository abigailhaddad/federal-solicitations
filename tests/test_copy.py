"""2026-11-28: every word a reader sees in the email, on the site and in the feed lives in prompts.yaml (text:),
once, including the name (the Buttondown tag and subject line). Fails if a text value is also typed into the code
as a string, or if a text key is never used (topic_mail.checks). Comments and docstrings may name a section. The
email footer's words are topic-mail's (its text.yaml)."""
from pathlib import Path

from topic_mail import checks

from solicitations.config import CONFIG

ROOT = Path(__file__).resolve().parent.parent
TEXT = CONFIG["text"]
CODE = sorted((ROOT / "src").rglob("*.py"))


def test_every_text_key_is_used():
    assert not checks.unused_text_keys(TEXT, CODE)


def test_no_text_typed_into_code():
    # eval_labels are left out: the same terms are part of the extraction questions (fields.py), the sampling
    # patterns (sample.py) and the dataset's column notes (hf.py). A value under 15 characters counts only as a whole
    # string, as before: "Sources sought" is also a column of the dataset card's table (hf.py).
    assert not checks.text_in_code_problems(TEXT, CODE, whole_under=15, ignore=["eval_labels"])


def test_the_name_is_typed_only_in_the_yaml():
    for p in CODE:
        assert not any(TEXT["name"] in s for s in checks.string_literals(p.read_text(encoding="utf-8"))), p.name
