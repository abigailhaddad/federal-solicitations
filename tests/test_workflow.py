"""The weekly workflow's email and failure-notice wiring (2026-11-28 review). 2026-11-29: the email's arguments come
from topic-mail's send-mode action, and failures open issues through its notify workflow."""
from pathlib import Path

import yaml

WF = yaml.safe_load((Path(__file__).resolve().parent.parent / ".github/workflows/weekly.yml").read_text())
STEPS = WF["jobs"]["week"]["steps"]
TOPIC_MAIL = "abigailhaddad/topic-mail/.github/"
PIN = "@8d24c394a3452ce4b65a9f5e5da492d1d0c4ae3e"


def step(name):
    return next(s for s in STEPS if s.get("name") == name)


def test_missing_buttondown_key_fails_the_run_instead_of_skipping_the_email():
    # the email step used to be guarded by `env.BUTTONDOWN_API_KEY != ''`, so a missing secret skipped it silently
    s = step("Send the email")
    assert "BUTTONDOWN_API_KEY" not in s["if"]
    assert s["if"] == "github.event_name == 'schedule' || inputs.scheduled || inputs.publish"
    run = s["with"]["run"]
    guard = run.index('if [ -z "$BUTTONDOWN_API_KEY" ]')
    assert "exit 1" in run[guard:run.index("fi", guard)]
    assert guard < run.index("solicitations.email")
    assert s["with"].get("skip-if-unconfigured", "false") == "false"


def test_email_sends_only_with_rfp_email_send():
    # scheduled runs and publishing dispatches both send with RFP_EMAIL_SEND "true", else save a draft
    s = step("Send the email")
    assert s["uses"] == TOPIC_MAIL + "actions/send-mode" + PIN
    w = s["with"]
    assert w["automatic-events"] == "schedule workflow_dispatch"
    assert w["send-enabled"] == "${{ vars.RFP_EMAIL_SEND }}"
    assert w["send-args"] == "--send" and w["draft-args"] == "none"
    assert 'uv run python -m solicitations.email "$post" "$@"' in w["run"]


def test_failed_or_cancelled_publishing_run_opens_an_issue_from_a_separate_job():
    # a step with `if: failure()` inside the job never ran on a timeout or cancel; a separate job does
    n = WF["jobs"]["notify"]
    assert n["uses"] == TOPIC_MAIL + "workflows/notify.yml" + PIN
    assert n["needs"] == "week" and n["permissions"] == {"issues": "write"} and n["if"] == "always()"
    w = n["with"]
    assert w["result"] == "${{ needs.week.result }}" and w["title"] == "Weekly run failed"
    assert w["test"] == "${{ !inputs.publish && !inputs.scheduled }}"   # not --no-publish test dispatches
    assert w["body_suffix"].startswith(". The run's log and check samples are attached as weekly-${{ github.run_id }}.")
    # the one failure() step saves a held week's email as a draft; it is not how a failure is reported
    assert [s["name"] for s in STEPS if "failure()" in s.get("if", "")] == ["Save a held week's email as a draft"]
    assert WF["permissions"] == {"contents": "write", "issues": "write"}


def test_a_scheduled_dispatch_acts_as_the_scheduled_run():
    # The newsletter-cron Worker (abigailhaddad/topic-mail cron-trigger/) starts the Monday run with a dispatch,
    # scheduled: true, because GitHub's schedule fired hours late or not at all. It must publish, deploy, save the
    # post, send and notify exactly as the scheduled run does, even if publish were false.
    on = WF[True]
    assert list(on) == ["workflow_dispatch"]   # no GitHub schedule: only the Worker's dispatch starts the run
    assert on["workflow_dispatch"]["inputs"]["scheduled"] == {
        "description": "Act as the scheduled run (used by the newsletter-cron Worker)", "type": "boolean", "default": False}
    gated = [s for s in STEPS if "inputs.publish" in s.get("if", "")]
    assert [s["name"] for s in gated] == ["Build the site", "Deploy the site", "Save the post to the repository",
                                          "Send the email"]
    for s in gated:
        assert s["if"] == "github.event_name == 'schedule' || inputs.scheduled || inputs.publish"
    run = step("Run the week")["run"]
    assert '[ "${{ inputs.scheduled }}" != "true" ]; then ARGS+=(--no-publish)' in run
    assert step("Send the email")["with"]["scheduled"] == "${{ inputs.scheduled }}"
    assert WF["jobs"]["notify"]["with"]["scheduled"] == "${{ inputs.scheduled == true }}"


def test_scheduled_run_skips_a_week_already_published():
    # an automatic second run of the scheduled workflow must not re-extract and overwrite a published week
    run = step("Run the week")["run"]
    assert 'inputs.scheduled }}" = "true" ]; then ARGS+=(--skip-if-published)' in run
