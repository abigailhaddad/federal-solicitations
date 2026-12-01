"""Spending limits (2026-12-01, the owner): a run that hits a limit, on the estimate before sending or on the
actual cost after, fails, and no post, dataset upload or email follows. No model is called in these tests."""
import json
from types import SimpleNamespace

import pytest

from solicitations import digest, run, weekly
from test_opening import SOL, SS


# --- run.py: one track's extraction ---------------------------------------------------------------------------

def _track(tmp_path, monkeypatch, tokens):
    (tmp_path / "text").mkdir()
    (tmp_path / "text" / "n1.json.gz").write_bytes(b"")
    (tmp_path / "ids.txt").write_text("n1\n")
    monkeypatch.setattr(run.prepare, "rows", lambda _: [{"notice_id": "n1"}])
    monkeypatch.setattr(run.prepare, "load", lambda text, row: None)
    monkeypatch.setattr(run, "fit", lambda doc, instr, profile: (("sys", "user"), {"cut": False, "tokens": tokens}))
    return ["week.csv", "--ids", str(tmp_path / "ids.txt"), "--profile", "solicitation", "--text", str(tmp_path / "text"),
            "--out", str(tmp_path / "answers.jsonl"), "--max-usd", "1"]


def test_extraction_over_the_limit_on_the_estimate_sends_nothing_and_fails(tmp_path, monkeypatch, capsys):
    args = _track(tmp_path, monkeypatch, tokens=90_000_000)   # far over $1 at any price
    monkeypatch.setattr(run.llm, "batch_call", lambda *a, **k: pytest.fail("a batch was sent over the limit"))
    assert run.main(args) == 1
    assert "over the spending limit" in capsys.readouterr().err
    assert not (tmp_path / "answers.jsonl").exists()


def test_extraction_over_the_limit_on_the_actual_cost_fails(tmp_path, monkeypatch, capsys):
    args = _track(tmp_path, monkeypatch, tokens=1_000)
    monkeypatch.setattr(run.llm, "batch_call", lambda *a, **k: {"n1": ({"x": 1}, {"cost_usd": 1.5})})
    assert run.main(args) == 1
    assert "spent $1.50" in capsys.readouterr().err
    assert (tmp_path / "answers.jsonl").exists()   # the paid-for answers are kept for a re-run


def test_extraction_under_the_limit_passes(tmp_path, monkeypatch):
    args = _track(tmp_path, monkeypatch, tokens=1_000)
    monkeypatch.setattr(run.llm, "batch_call", lambda *a, **k: {"n1": ({"x": 1}, {"cost_usd": 0.5})})
    assert run.main(args) == 0


# --- digest.py: the post's model calls ---------------------------------------------------------------------------

def _digest(tmp_path, monkeypatch):
    rows = lambda rs: [{**r, "week_start": "2026-11-16"} for r in rs]  # noqa: E731
    monkeypatch.setattr(digest, "load", lambda publish, week=None: (rows(SOL), rows(SS)))
    monkeypatch.setattr(digest, "POSTS", tmp_path / "posts")
    monkeypatch.setattr(digest, "ROOT", tmp_path)


def _client(input_tokens):
    def create(**kw):
        return SimpleNamespace(stop_reason="end_turn", usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=0),
                               content=[SimpleNamespace(type="text", text=json.dumps({"picks": []}))])
    return SimpleNamespace(messages=SimpleNamespace(create=create))


def test_post_over_the_limit_on_the_estimate_calls_no_model_and_writes_no_post(tmp_path, monkeypatch, capsys):
    _digest(tmp_path, monkeypatch)
    boom = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: pytest.fail("model called over the limit")))
    assert digest.main(["publish", "--max-usd", "0.01"], client=boom) == 1
    assert "over the spending limit" in capsys.readouterr().err
    assert not (tmp_path / "posts").exists()


def test_post_over_the_limit_on_the_actual_cost_writes_no_post(tmp_path, monkeypatch, capsys):
    _digest(tmp_path, monkeypatch)
    # the estimate passes; the calls then report a million input tokens each (several dollars)
    assert digest.main(["publish", "--max-usd", "2"], client=_client(1_000_000)) == 1
    assert "the post's model calls cost" in capsys.readouterr().err
    assert not (tmp_path / "posts").exists()


def test_post_under_the_limit_is_written(tmp_path, monkeypatch):
    _digest(tmp_path, monkeypatch)
    assert digest.main(["publish", "--max-usd", "2"], client=_client(1_000)) == 0
    assert (tmp_path / "posts" / "2026-11-16.json").exists()


def test_spent_counts_every_call():
    assert digest.spent_usd({"cost_usd": 1}, {"usage": {"cost_usd": 0.5}}, {"usage": {"cost_usd": 0.25}}) == 1.75
    assert digest.spent_usd({}, None, {"usage": {}}) == 0


# --- weekly.py: a step over its limit stops the run before anything is published ------------------------------

def _weekly(tmp_path, monkeypatch, failing):
    calls = []

    def fake_call(cmd):
        mod = cmd[2]
        calls.append(mod if mod != "solicitations.run" else f"run_{cmd[cmd.index('--profile') + 1]}")
        if mod == "solicitations.week":
            out = cmd[cmd.index("--out") + 1]
            open(out, "w").write("notice_id,type,psc\nn1,Solicitation,R408\nn2,Sources Sought,\n")
        return 1 if calls[-1] == failing else 0

    monkeypatch.setattr(weekly, "download", lambda url, dest: dest)
    monkeypatch.setattr(weekly.subprocess, "call", fake_call)
    monkeypatch.setattr("huggingface_hub.snapshot_download", lambda *a, **k: None)
    with pytest.raises(SystemExit, match=f"{failing.replace('solicitations.', '')} failed"):
        weekly.main(["--week", "2026-11-16", "--work", str(tmp_path), "--skip-piee"])
    return calls


@pytest.mark.parametrize("failing", ["run_solicitation", "run_sources_sought", "solicitations.digest"])
def test_a_step_over_its_limit_stops_the_run_before_the_upload(tmp_path, monkeypatch, failing):
    calls = _weekly(tmp_path, monkeypatch, failing)
    assert calls[-1] == failing
    assert "solicitations.hf" not in calls
    if failing.startswith("run_"):
        assert "solicitations.digest" not in calls


def test_defaults_are_the_evidence_based_limits():
    src = open(weekly.__file__).read()
    assert 'ap.add_argument("--max-usd", type=float, default=15.0' in src
    assert 'ap.add_argument("--post-max-usd", type=float, default=4.0' in src


def test_a_failed_run_step_skips_the_site_post_and_email():
    # GitHub adds success() to an `if` without a status function, so these steps are skipped after the week
    # step fails (as it does over a spending limit)
    from test_workflow import STEPS
    names = [s.get("name") for s in STEPS]
    for name in ("Build the site", "Deploy the site", "Save the post to the repository", "Send the email"):
        s = STEPS[names.index(name)]
        assert names.index(name) > names.index("Run the week")
        assert not any(f in s.get("if", "") for f in ("always()", "failure()", "cancelled()")), name
