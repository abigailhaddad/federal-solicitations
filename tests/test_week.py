"""Which notices a week keeps, and which go to the solicitation track (2026-12-01).

SAM.gov posts a solicitation as "Solicitation" or as "Combined Synopsis/Solicitation" (FAR 12.603: the notice is
the solicitation). Until 2026-12-01 week.py kept only the first, and about 400 services and construction
solicitations a week never reached the email (Nov 16-22: 396 beside 478 "Solicitation")."""
import csv

import pandas as pd

from solicitations import hf, week

CS = "Combined Synopsis/Solicitation"


def notice(nid, typ, posted, sol="", psc="R499", sub="NAVY"):
    return {"NoticeId": nid, "Title": f"title {nid}", "Sol#": sol, "Department/Ind.Agency": "DEPT OF DEFENSE",
            "Sub-Tier": sub, "Office": "OFFICE", "PostedDate": posted, "Type": typ, "SetASide": "",
            "ResponseDeadLine": "", "NaicsCode": "541330", "ClassificationCode": psc, "PopState": "VA",
            "Link": f"https://sam.gov/opp/{nid}/view", "Description": "This is a combined synopsis/solicitation."}


def run_week(tmp_path, notices):
    src = tmp_path / "active.csv"
    with open(src, "w", newline="", encoding="latin-1") as fh:
        w = csv.DictWriter(fh, fieldnames=list(notices[0]))
        w.writeheader()
        w.writerows(notices)
    out = tmp_path / "week.csv"
    week.main(["--from", "2026-11-23", "--to", "2026-11-29", str(src), "--out", str(out)])
    return {r["notice_id"]: r for r in csv.DictReader(open(out))}


def test_combined_synopsis_is_kept_and_goes_to_the_solicitation_track(tmp_path):
    rows = run_week(tmp_path, [
        notice("cs_service", CS, "2026-11-24 09:00:00", sol="FA449727Q0009", psc="S222"),
        notice("cs_goods", CS, "2026-11-24 09:00:00", sol="SPE7M127Q0001", psc="5340"),
        notice("sol_service", "Solicitation", "2026-11-25 09:00:00", sol="N0040627R0002"),
        notice("ss", "Sources Sought", "2026-11-25 09:00:00", sol="SS1", psc="6515"),
        notice("presol", "Presolicitation", "2026-11-25 09:00:00", sol="P1"),
        notice("award", "Award Notice", "2026-11-25 09:00:00", sol="A1"),
    ])
    assert set(rows) == {"cs_service", "cs_goods", "sol_service", "ss", "presol"}
    assert rows["cs_service"]["type"] == CS
    sol, ss = week.tracks(list(rows.values()))
    assert sorted(sol) == ["cs_service", "sol_service"]   # goods (PSC starting with a digit) stay out
    assert ss == ["ss"]


def test_presolicitation_followed_by_combined_synopsis_is_one_solicitation(tmp_path):
    rows = run_week(tmp_path, [
        notice("p", "Presolicitation", "2026-11-10 09:00:00", sol="70Z0G127QPLA00100"),
        notice("c", CS, "2026-11-26 09:00:00", sol="70Z0G127QPLA00100"),
    ])
    assert list(rows) == ["c"]
    assert rows["c"]["type"] == CS and rows["c"]["new_in_week"] == "False" and rows["c"]["first_posted"] == "2026-11-10"
    assert week.tracks(list(rows.values()))[0] == ["c"]


def test_combined_synopsis_posted_outside_the_week_is_not_kept(tmp_path):
    rows = run_week(tmp_path, [notice("old", CS, "2026-11-10 09:00:00", sol="X1"),
                               notice("new", "Solicitation", "2026-11-24 09:00:00", sol="X2")])
    assert list(rows) == ["new"]


def test_card_names_the_weeks_collected_before_combined_synopses_were_kept():
    sol = pd.DataFrame({"week_start": ["2026-11-23", "2026-11-23", "2026-11-30", "2026-11-30"],
                        "notice_type": ["Solicitation", "Solicitation", "Solicitation", CS]})
    assert hf.solicitation_only_weeks(sol) == ["2026-11-23"]
    assert hf.solicitation_only_weeks(sol[sol.week_start == "2026-11-30"]) == []
