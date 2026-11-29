"""The weekly workflow's email and failure-notice wiring (2026-11-28 review)."""
from pathlib import Path

import yaml

WF = yaml.safe_load((Path(__file__).resolve().parent.parent / ".github/workflows/weekly.yml").read_text())
STEPS = WF["jobs"]["week"]["steps"]


def step(name):
    return next(s for s in STEPS if s.get("name") == name)


def test_missing_buttondown_key_fails_the_run_instead_of_skipping_the_email():
    # the email step used to be guarded by `env.BUTTONDOWN_API_KEY != ''`, so a missing secret skipped it silently
    s = step("Send the email")
    assert "BUTTONDOWN_API_KEY" not in s["if"]
    run = s["run"]
    guard = run.index('if [ -z "$BUTTONDOWN_API_KEY" ]')
    assert "exit 1" in run[guard:run.index("fi", guard)]
    assert guard < run.index("solicitations.email")
