"""hf_retry: retries HF 429/5xx/connection errors, re-raises everything else. No network."""


import pytest


from solicitations import hf_retry as hr


class _Resp:
    def __init__(self, status):
        self.status_code = status


class _HTTPError(Exception):
    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.response = _Resp(status)


def _flaky(errors):
    calls = []

    def fn(**kw):
        calls.append(kw)
        if len(calls) <= len(errors):
            raise errors[len(calls) - 1]
        return "ok"
    return fn, calls


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(hr.time, "sleep", lambda s: None)


def test_retries_429_5xx_and_connection_errors_then_succeeds():
    fn, calls = _flaky([_HTTPError(429), _HTTPError(503), ConnectionError("reset")])
    assert hr.hf_retry(fn, path_in_repo="x") == "ok"
    assert len(calls) == 4


def test_gives_up_after_last_try():
    fn, calls = _flaky([_HTTPError(502)] * 4)
    with pytest.raises(_HTTPError):
        hr.hf_retry(fn)
    assert len(calls) == 4


def test_does_not_retry_client_errors():
    fn, calls = _flaky([_HTTPError(401)])
    with pytest.raises(_HTTPError):
        hr.hf_retry(fn)
    assert len(calls) == 1


def test_an_empty_week_stops_the_run_unless_allowed(monkeypatch):
    from solicitations.weekly import check_week_not_empty
    monkeypatch.delenv("ALLOW_EMPTY_WEEK", raising=False)
    check_week_not_empty("2026-11-16", 2000, 900)          # a normal week passes
    with pytest.raises(SystemExit):
        check_week_not_empty("2026-11-16", 0, 0)
    with pytest.raises(SystemExit):
        check_week_not_empty("2026-11-16", 50, 0)
    monkeypatch.setenv("ALLOW_EMPTY_WEEK", "1")
    check_week_not_empty("2026-11-16", 0, 0)
