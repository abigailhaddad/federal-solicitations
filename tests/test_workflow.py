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


def test_failed_or_cancelled_publishing_run_opens_an_issue_from_a_separate_job():
    # a step with `if: failure()` inside the job never ran on a timeout or cancel; a separate job does
    n = WF["jobs"]["notify"]
    assert n["needs"] == "week" and n["permissions"] == {"issues": "write"}
    cond = n["if"]
    assert "always()" in cond and "needs.week.result == 'failure'" in cond and "needs.week.result == 'cancelled'" in cond
    assert "github.event_name == 'schedule' || inputs.publish" in cond   # not --no-publish test dispatches
    run = n["steps"][0]["run"]
    assert "gh issue comment" in run and "gh issue create" in run and 'title="Weekly run failed"' in run
    assert not any("if" in s and "failure()" in s["if"] for s in STEPS)
    assert WF["permissions"] == {"contents": "write", "issues": "write"}
