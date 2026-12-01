"""SAM.gov's fiscal-year archives: a missing one fails the run, except the new year's file in October."""
import datetime as dt
from pathlib import Path

import pytest
import requests

from solicitations import weekly


def http_error(status):
    r = requests.Response()
    r.status_code = status
    r.url = "https://s3.amazonaws.com/falextracts/x.csv"
    return requests.HTTPError(f"{status} Client Error", response=r)


def fake_download(missing: dict[int, int]):
    def download(url, dest):
        for fy, status in missing.items():
            if f"FY{fy}_" in url:
                raise http_error(status)
        return dest
    return download


def run(monkeypatch, week, today, missing):
    monkeypatch.setattr(weekly, "download", fake_download(missing))
    log = {}
    files = weekly.download_archives(dt.date.fromisoformat(week), Path("csv"), dt.date.fromisoformat(today), log)
    return files, log


def test_all_archives_there_downloads_each_year(monkeypatch):
    files, log = run(monkeypatch, "2026-09-28", "2026-12-01", {})
    assert files == [Path("csv/FY2026.csv"), Path("csv/FY2027.csv")]
    assert "archives_missing" not in log


def test_new_fiscal_year_file_not_written_yet_in_october_is_recorded_not_fatal(monkeypatch):
    # S3 answers 403 AccessDenied for a missing key (FY2028 on 2026-12-01); 404 is accepted too
    for status in (403, 404):
        files, log = run(monkeypatch, "2026-09-28", "2026-10-05", {2027: status})
        assert files == [Path("csv/FY2026.csv")]
        assert log["archives_missing"][0].startswith("FY2027:")
    files, log = run(monkeypatch, "2026-10-19", "2026-10-26", {2027: 403})
    assert files == [] and len(log["archives_missing"]) == 1


def test_new_fiscal_year_file_still_missing_after_october_fails(monkeypatch):
    with pytest.raises(SystemExit, match="FY2027"):
        run(monkeypatch, "2026-10-26", "2026-11-02", {2027: 403})


def test_previous_fiscal_year_missing_is_a_gap_even_in_october(monkeypatch):
    with pytest.raises(SystemExit, match="FY2026"):
        run(monkeypatch, "2026-09-28", "2026-10-05", {2026: 403})


def test_backfill_of_an_old_week_with_a_missing_archive_fails(monkeypatch):
    with pytest.raises(SystemExit, match="FY2027"):
        run(monkeypatch, "2026-10-05", "2026-12-01", {2027: 404})


def test_server_error_is_a_gap_even_for_the_new_year(monkeypatch):
    with pytest.raises(SystemExit, match="FY2027"):
        run(monkeypatch, "2026-09-28", "2026-10-05", {2027: 503})


def test_grace_window_edges():
    ok = weekly.archive_missing_ok
    assert ok(2027, 403, dt.date(2026, 10, 1)) and ok(2027, 403, dt.date(2026, 10, 31))
    assert not ok(2027, 403, dt.date(2026, 11, 1))
    assert not ok(2027, 403, dt.date(2026, 9, 30))
    assert not ok(2027, None, dt.date(2026, 10, 2))
