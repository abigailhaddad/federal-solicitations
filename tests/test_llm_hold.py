"""A send never goes out when the run's model calls didn't all work (topic_mail.LLMCheck; the owner's rule,
2026-12-06): a failed extraction request, a failed opening or subject call, or a missing ANTHROPIC_API_KEY holds
the email. The draft is still saved and the step exits HELD_EXIT. No model or network is called here."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import topic_mail.core
import yaml
from topic_mail import HELD_EXIT

from solicitations import digest, email, run
from test_spend_limits import _digest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def buttondown(monkeypatch):
    """topic_mail's send runs for real up to the network; its draft call (made when a send is held) is recorded,
    and a send that got past the hold fails the test."""
    calls = []

    def fake(topic, subject, body, edition, mode="draft", **kw):
        if mode == "send":
            pytest.fail("the email was sent")
        calls.append({"mode": mode, "edition": edition})
        return {"action": "draft", "id": "d1", "status": "draft", "url": None}

    monkeypatch.setattr(topic_mail.core, "send", fake)   # the held path's draft call goes through this name
    return calls


def _failing(after: int | None = None):
    """A client whose first `after` calls answer (no picks, an empty opening) and whose later calls raise."""
    n = {"calls": 0}

    def create(**kw):
        n["calls"] += 1
        if after is not None and n["calls"] > after:
            raise RuntimeError("overloaded after retries")
        return SimpleNamespace(stop_reason="end_turn", usage=SimpleNamespace(input_tokens=1_000, output_tokens=0),
                               content=[SimpleNamespace(type="text", text=json.dumps({"picks": [], "sentences": []}))])
    return SimpleNamespace(messages=SimpleNamespace(create=create))


_client = lambda _tokens: _failing()  # noqa: E731 - every call answers


def _post(tmp_path) -> Path:
    return tmp_path / "posts" / "2026-11-16.json"


def test_a_failed_opening_call_holds_the_send_and_saves_the_draft(tmp_path, monkeypatch, buttondown):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    _digest(tmp_path, monkeypatch)
    assert digest.main(["publish", "--max-usd", "2"], client=_failing(after=1)) == 0   # picks answer; opening fails
    post = json.loads(_post(tmp_path).read_text())
    assert post["opening"]["status"] == "error"   # the post still goes without the opening
    assert post["model_calls"]["failed"] == 1 and "opening" in post["model_calls"]["problems"][0]
    assert email.main([str(_post(tmp_path)), "--send"]) == HELD_EXIT
    assert buttondown == [{"mode": "draft", "edition": "2026-11-16"}]


def test_a_failed_subject_call_holds_the_send():
    from solicitations import subject
    from test_plain_words import PICK
    from topic_mail import LLMCheck
    llm = LLMCheck(env=None)

    def boom(**kw):
        raise RuntimeError("no network")
    o = subject.write({"picks": [PICK]}, client=SimpleNamespace(messages=SimpleNamespace(create=boom)), llm=llm)
    assert o["source"] == "fallback"   # the draft still has the headline as its subject
    assert llm.problems and "subject" in llm.problems[0]


def test_a_turned_down_opening_or_subject_is_not_a_failure():
    from solicitations import subject
    from test_plain_words import PICK, fake_client
    from topic_mail import LLMCheck
    llm = LLMCheck(env=None)
    o = subject.write({"picks": [PICK]}, client=fake_client(["A subject with a slash / in it"]), llm=llm)
    assert o["source"] == "fallback" and o["turned_down"]
    assert not llm.problems and llm.calls == 1


def test_an_errored_extraction_request_holds_even_a_quiet_week(tmp_path, monkeypatch, buttondown):
    # run.py saves an errored batch request with answer null and exits 0; weekly.py lists it as unanswered
    answers = tmp_path / "answers.jsonl"
    answers.write_text("\n".join(json.dumps(r) for r in [
        {"notice_id": "n1", "profile": "solicitation", "prompt_version": run.fields.PROFILES["solicitation"]["version"],
         "answer": {"x": 1}},
        {"notice_id": "n2", "profile": "solicitation", "answer": None, "error": "batch request expired"},
    ]) + "\n")
    failures = run.unanswered(answers, ["n1", "n2", "n3"], "solicitation")
    assert [(f["notice_id"], f["error"]) for f in failures] == [("n2", "batch request expired"),
                                                               ("n3", "no answer (not sent)")]
    (tmp_path / "failures.json").write_text(json.dumps(failures))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    _digest(tmp_path, monkeypatch)
    # every call that is made works, and the model picks nothing: the post looks like a quiet week
    assert digest.main(["publish", "--max-usd", "2", "--model-failures", str(tmp_path / "failures.json")],
                       client=_client(1_000)) == 0
    post = json.loads(_post(tmp_path).read_text())
    assert post["picks"] == [] and post["model_calls"]["failed"] == 2
    assert email.main([str(_post(tmp_path)), "--send"]) == HELD_EXIT
    assert [c["mode"] for c in buttondown] == ["draft"]


def test_a_missing_key_holds(tmp_path, monkeypatch, buttondown):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    _digest(tmp_path, monkeypatch)
    assert digest.main(["publish", "--max-usd", "2"], client=_client(1_000)) == 0
    post = json.loads(_post(tmp_path).read_text())
    assert post["model_calls"]["missing_key"] and post["model_calls"]["problems"] == ["no ANTHROPIC_API_KEY"]
    assert email.main([str(_post(tmp_path)), "--send"]) == HELD_EXIT
    assert [c["mode"] for c in buttondown] == ["draft"]


def test_a_post_with_no_record_of_its_calls_holds_and_a_clean_one_does_not(tmp_path, monkeypatch):
    assert email.model_check({}).problems
    clean = {"model_calls": {"calls": 3, "failed": 0, "missing_key": False, "failures": [], "problems": []}}
    assert email.model_check(clean).problems == []
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    _digest(tmp_path, monkeypatch)
    assert digest.main(["publish", "--max-usd", "2"], client=_client(1_000)) == 0
    assert email.model_check(json.loads(_post(tmp_path).read_text())).problems == []


def test_a_draft_run_is_not_held(tmp_path, monkeypatch, buttondown):
    """Only --send is held; without it the checked draft is saved as before."""
    monkeypatch.setattr(email, "send", lambda *a, **kw: buttondown.append({"mode": kw["mode"]}) or {})
    p = tmp_path / "p.json"
    post = json.loads(next(p for p in sorted((ROOT / "data" / "posts").glob("2026-*.json"))
                           if "replaced" not in p.name).read_text())
    p.write_text(json.dumps(post))
    assert email.main([str(p)]) == 0 and buttondown == [{"mode": "draft"}]


def test_a_held_post_is_built_again_on_a_rerun_and_a_good_one_is_not(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    _digest(tmp_path, monkeypatch)
    assert digest.main(["publish", "--max-usd", "2"], client=_failing(after=1)) == 0
    assert json.loads(_post(tmp_path).read_text())["model_calls"]["problems"]
    assert digest.main(["publish", "--max-usd", "2"], client=_client(1_000)) == 0   # rebuilt, in place
    assert json.loads(_post(tmp_path).read_text())["model_calls"]["problems"] == []
    before = _post(tmp_path).read_text()
    boom = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: pytest.fail("a good post was rebuilt")))
    assert digest.main(["publish", "--max-usd", "2"], client=boom) == 0
    assert _post(tmp_path).read_text() == before
    assert list((tmp_path / "posts").iterdir()) == [_post(tmp_path)]   # no .replaced copy for the site to pick up


def test_the_held_exit_fails_the_email_step():
    """The workflow lets exit 3 fail the job (notify then opens an issue): no continue-on-error, no on-held:
    continue, and the email step is the last step, so nothing after it records the week as sent."""
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "weekly.yml").read_text())
    steps = wf["jobs"]["week"]["steps"]
    assert not any(s.get("continue-on-error") for s in steps)
    s = steps[-1]
    assert s["name"] == "Send the email" and s["with"].get("on-held", "fail") == "fail"
    assert "|| true" not in s["with"]["run"]


def test_weekly_passes_the_unanswered_notices_to_the_post(tmp_path, monkeypatch):
    """weekly.py does not stop for an unanswered notice (the dataset and site still go out); it lists it for
    digest.py, which records it in the post, so the email step holds the send."""
    from solicitations import weekly
    seen = {}

    def fake_call(cmd):
        mod = cmd[2]
        if mod == "solicitations.week":
            open(cmd[cmd.index("--out") + 1], "w").write("notice_id,type,psc\nn1,Solicitation,R408\nn2,Sources Sought,\n")
        if mod == "solicitations.run" and "--profile" in cmd and cmd[cmd.index("--profile") + 1] == "solicitation":
            with open(cmd[cmd.index("--out") + 1], "a") as fh:
                fh.write(json.dumps({"notice_id": "n1", "profile": "solicitation", "answer": None,
                                     "error": "batch request errored: overloaded_error: x"}) + "\n")
        if mod == "solicitations.run" and cmd[cmd.index("--profile") + 1] == "sources_sought":
            with open(cmd[cmd.index("--out") + 1], "a") as fh:
                fh.write(json.dumps({"notice_id": "n2", "profile": "sources_sought", "answer": {"x": 1},
                                     "prompt_version": run.fields.PROFILES["sources_sought"]["version"]}) + "\n")
        if mod == "solicitations.digest":
            seen["failures"] = json.loads(Path(cmd[cmd.index("--model-failures") + 1]).read_text())
        return 0

    monkeypatch.setattr(weekly, "download", lambda url, dest: dest)
    monkeypatch.setattr(weekly.subprocess, "call", fake_call)
    assert weekly.main(["--week", "2026-11-16", "--work", str(tmp_path), "--skip-piee", "--no-publish"]) == 0
    assert [(f["notice_id"], f["profile"]) for f in seen["failures"]] == [("n1", "solicitation")]
    assert json.loads((tmp_path / "weekly_2026-11-16.json").read_text())["unanswered"] == 1


# --- a held week holds everything (owner, 2026-12-06): no dataset upload, site, post or email ----------------------

def _week_run(tmp_path, monkeypatch, problems: list[str], args: list[str]):
    """weekly.main with every step faked; the digest step writes a post whose model_calls has these problems.
    Returns (exit code, the modules run)."""
    from solicitations import weekly
    calls = []
    monkeypatch.setattr(digest, "POSTS", tmp_path / "posts")

    def fake_call(cmd):
        mod = cmd[2]
        calls.append(mod if mod != "solicitations.hf" else f"hf {cmd[3]}")
        if mod == "solicitations.week":
            open(cmd[cmd.index("--out") + 1], "w").write("notice_id,type,psc\nn1,Solicitation,R408\n")
        if mod == "solicitations.digest":
            (tmp_path / "posts").mkdir(exist_ok=True)
            (tmp_path / "posts" / "2026-11-16.json").write_text(json.dumps(
                {"week_start": "2026-11-16", "model_calls": {"problems": problems}}))
        return 0

    monkeypatch.setattr(weekly, "download", lambda url, dest: dest)
    monkeypatch.setattr(weekly.subprocess, "call", fake_call)
    monkeypatch.setattr("huggingface_hub.snapshot_download", lambda *a, **k: calls.append("snapshot"))
    rc = weekly.main(["--week", "2026-11-16", "--work", str(tmp_path / "work"), "--skip-piee", *args])
    return rc, calls


FAILED = ["1 model call(s) failed after retries: opening: RuntimeError: overloaded"]


def test_a_sending_run_with_failed_calls_holds_the_whole_week(tmp_path, monkeypatch):
    rc, calls = _week_run(tmp_path, monkeypatch, FAILED, ["--sending"])
    assert rc == HELD_EXIT
    assert calls[-1] == "solicitations.digest" and not any(c.startswith("hf") for c in calls)   # no upload
    held = json.loads((tmp_path / "work" / "held.json").read_text())
    assert held == {"week": "2026-11-16", "problems": FAILED}
    assert json.loads((tmp_path / "work" / "weekly_2026-11-16.json").read_text())["held"] == FAILED


@pytest.mark.parametrize("problems", [["no ANTHROPIC_API_KEY"],
                                      ["2 model call(s) failed after retries: extraction solicitation n1: expired"]])
def test_a_missing_key_or_an_unanswered_notice_holds_the_whole_week(tmp_path, monkeypatch, problems):
    rc, calls = _week_run(tmp_path, monkeypatch, problems, ["--sending"])
    assert rc == HELD_EXIT and "hf publish" not in calls


def test_a_rerun_after_the_fix_publishes_normally(tmp_path, monkeypatch):
    assert _week_run(tmp_path, monkeypatch, FAILED, ["--sending"])[0] == HELD_EXIT
    rc, calls = _week_run(tmp_path, monkeypatch, [], ["--sending"])
    assert rc == 0 and calls[-1] == "hf publish"
    assert not (tmp_path / "work" / "held.json").exists()   # the workflow's held-draft step does not fire


def test_draft_mode_and_no_publish_runs_keep_going(tmp_path, monkeypatch):
    rc, calls = _week_run(tmp_path, monkeypatch, FAILED, [])   # RFP_EMAIL_SEND not true: draft mode
    assert rc == 0 and calls[-1] == "hf publish" and not (tmp_path / "work" / "held.json").exists()
    rc, calls = _week_run(tmp_path, monkeypatch, FAILED, ["--sending", "--no-publish"])
    assert rc == 0 and calls[-1] == "hf card"


def test_a_publishing_run_with_no_post_after_the_digest_stops(tmp_path, monkeypatch):
    from solicitations import weekly
    monkeypatch.setattr(digest, "POSTS", tmp_path / "nowhere")
    with pytest.raises(SystemExit, match="no post"):
        weekly.held_problems("2026-11-16")


def test_the_workflow_holds_a_week_whole_and_drafts_its_email():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "weekly.yml").read_text())
    steps = wf["jobs"]["week"]["steps"]
    names = [s.get("name") for s in steps]
    run_week = steps[names.index("Run the week")]["run"]
    assert 'if [ "${{ vars.RFP_EMAIL_SEND }}" = "true" ]; then ARGS+=(--sending); fi' in run_week
    draft = steps[names.index("Save a held week's email as a draft")]
    assert draft["if"] == "failure() && hashFiles('work/held.json') != ''"
    assert "--send" not in draft["run"] and "solicitations.email" in draft["run"]
    # the steps that publish come after the week step and have no status function, so a held (failed) week
    # step skips them
    for name in ("Build the site", "Deploy the site", "Save the post to the repository", "Send the email"):
        assert names.index(name) > names.index("Run the week")
        assert not any(f in steps[names.index(name)].get("if", "") for f in ("always()", "failure()"))
