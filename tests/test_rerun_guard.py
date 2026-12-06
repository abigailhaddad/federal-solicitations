"""An automatic second scheduled run (hours after the first) must not redo a week that is already published
(weekly.py --skip-if-published), and the pipeline's model calls go through topic_mail.anthropic_client."""
import json
import types

import pytest

from solicitations import digest, opening, subject, weekly


def run_guard(tmp_path, monkeypatch, post, extra=()):
    monkeypatch.setattr(digest, "POSTS", tmp_path / "posts")
    (tmp_path / "posts").mkdir(exist_ok=True)
    if post is not None:
        (tmp_path / "posts" / "2026-11-30.json").write_text(json.dumps(post))
    def boom(*a, **k):
        raise AssertionError("downloaded")
    monkeypatch.setattr(weekly, "download", boom)
    return weekly.main(["--week", "2026-11-30", "--work", str(tmp_path / "work"), "--skip-if-published", *extra])


def test_published_week_exits_before_any_download(tmp_path, monkeypatch):
    assert run_guard(tmp_path, monkeypatch, {"week_start": "2026-11-30", "model_calls": {"problems": []}}) == 0


def test_held_or_missing_post_does_not_skip(tmp_path, monkeypatch):
    with pytest.raises(AssertionError, match="downloaded"):
        run_guard(tmp_path, monkeypatch, None)
    with pytest.raises(AssertionError, match="downloaded"):
        run_guard(tmp_path, monkeypatch, {"week_start": "2026-11-30", "model_calls": {"problems": ["picks: x"]}})


@pytest.mark.parametrize("mod", [digest, subject, opening])
def test_model_calls_use_the_retrying_client(mod, monkeypatch):
    import topic_mail
    seen = {}
    class Stop(Exception):
        pass
    def fake(**kw):
        seen.update(kw)
        raise Stop
    monkeypatch.setattr(topic_mail, "anthropic_client", fake)
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "ws_1")
    arg = {"picks": [], "headline": "h"} if mod is subject else "x"
    with pytest.raises(Stop):
        mod.call_model(arg)
    assert seen["default_headers"] == {"anthropic-workspace-id": "ws_1"}
