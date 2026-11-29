"""2026-11-28: README.md stays short and states nothing that drifts (no model ids, dollar amounts, counts,
thresholds or dates outside links, code and the license). It must link the site, the methods page, the sign-up
and the Hugging Face dataset, and every relative link must point at a file in the repo (topic_mail.checks)."""
from pathlib import Path

from topic_mail import checks

ROOT = Path(__file__).resolve().parent.parent
MUST_LINK = ["https://huggingface.co/datasets/abigailhaddad/federal-solicitations", "https://rfp-watch.abigailhaddad.com",
             "https://rfp-watch.abigailhaddad.com/about", "https://rfp-watch.abigailhaddad.com/#subscribe"]


def test_readme():
    assert not checks.readme_problems(ROOT / "README.md", must_link=MUST_LINK)
