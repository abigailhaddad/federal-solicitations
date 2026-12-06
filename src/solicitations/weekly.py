"""Run one week end to end: SAM.gov files, documents, extraction, checks, tables, dataset, post.

    uv run python -m solicitations.weekly [--week 2026-11-09] [--max-usd 15] [--no-publish]

Default week: the last full Monday–Sunday week before today (UTC). Steps, each one a module of this package:
  1. download SAM.gov's active-notices CSV and the fiscal-year archive(s) that can hold the week
  2. week     pick the week's notices (one per solicitation number, latest posting)
  3. tracks   services solicitations (types Solicitation and Combined Synopsis/Solicitation, PSC starts with a
              letter) and all sources-sought notices
  4. fetch    attachments from SAM.gov;  piee: documents for Defense notices hosted on PIEE
  5. run      Claude Haiku 5.5, one batch per track; fails if the estimate or the batch's actual cost is over --max-usd
  6. check    quotes and rules;  table: this week's files;  sample: this week's check samples
  7. digest   the week's post; fails if its estimate or actual cost is over --post-max-usd
  8. hf       the dataset (this week's files and the card)
Nothing is published with --no-publish. Each step's summary goes to work/weekly_<week>.json.
A model call that fails after its retries (the picks, opening or subject call), a missing ANTHROPIC_API_KEY, or
more than half of the week's extraction requests left with no answer is recorded in the post (model_calls).
One notice with no answer (a request that errored, text that wasn't fetched, no usable answer) does not hold the
week: it is listed in the post's model_calls and the run's log, and the notice is left out of the tables (owner,
2026-12-05; topic_mail.LLMCheck.item_failed). With --sending (the workflow passes it when the
email would be sent), such a week is held whole (owner, 2026-12-06): this run exits 3 (HELD_EXIT) after the
digest step, before the dataset upload, so the workflow's site, post and email steps are skipped; it then saves
the email as a Buttondown draft only, and the failed run opens an issue. A rerun once the problem is fixed builds
the post again and publishes normally. Without --sending (draft-mode and --no-publish runs) the run carries on as
before, and email.py still holds a --send. A failed picks call stops the run at the digest step, with no post.
A SAM.gov archive that cannot be downloaded fails the run (except the new fiscal year's file in October, before
SAM.gov writes it; see download_archives). A step over its spending limit exits nonzero. Either way this run fails
before the dataset upload and before the workflow's site, post and email steps: no email goes out for that week,
and the failed run opens an issue.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

import requests

# the same S3 files the J&A collection reads (federal_ja.collect.config)
from federal_ja.collect.config import ACTIVE_CSV_URL as ACTIVE, ARCHIVE_CSV_URL_TEMPLATE as ARCHIVE  # noqa: E402
from solicitations.hf_retry import hf_retry  # noqa: E402
from topic_mail import HELD_EXIT  # noqa: E402
from solicitations.week import tracks  # noqa: E402

HF_REPO_ID = "abigailhaddad/federal-solicitations"


def last_week(today: dt.date) -> str:
    monday = today - dt.timedelta(days=today.weekday())
    return (monday - dt.timedelta(days=7)).isoformat()


def fiscal_years(start: dt.date) -> list[int]:
    end = start + dt.timedelta(days=6)
    return sorted({d.year + (1 if d.month >= 10 else 0) for d in (start, end)})


def download(url: str, dest: Path) -> Path:
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    tmp = dest.with_suffix(".part")
    with requests.get(url, stream=True, timeout=(30, 600), headers={"User-Agent": "federal-solicitations weekly"}) as r:
        r.raise_for_status()
        with open(tmp, "wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)
    tmp.rename(dest)
    return dest


# SAM.gov writes a fiscal year's archive file (notices posted in that year that are no longer active) once the year
# has archived notices; its S3 bucket answers 403 AccessDenied, not 404, for a file that is not there (checked
# 2026-12-01: FY2028 gives 403; FY2020-FY2027 give 200, all rewritten Sunday 2026-11-29 15:32-15:39 UTC). FY2027's
# file (by PostedDate: only Oct-Nov 2026 notices) was there by 2026-10-16, when the J&A repo's first commit read it
# (its collection runs of 2026-10-17 and 2026-10-18 found it unchanged). When in October SAM.gov first writes the new
# year's file is not known, so a missing file for the year that has just started is accepted through October 31;
# after that, or for any earlier year, it is a gap.
NEW_FY_GRACE_DAYS = 31
NOT_THERE = (403, 404)


def archive_missing_ok(fy: int, status: int | None, today: dt.date) -> bool:
    """True only for the expected case: SAM.gov has not written the archive for the fiscal year that started within
    the last NEW_FY_GRACE_DAYS days (status 403/404). Any other year, a later date, or another error is a gap."""
    fy_start = dt.date(fy - 1, 10, 1)
    return status in NOT_THERE and fy_start <= today < fy_start + dt.timedelta(days=NEW_FY_GRACE_DAYS)


def download_archives(start: dt.date, dest: Path, today: dt.date, log: dict) -> list[Path]:
    """The fiscal-year archive(s) that can hold the week. A missing archive fails the run (SystemExit) unless it is
    the new fiscal year's file early in October (archive_missing_ok), which is recorded under archives_missing.
    Without the archive, the week's notices that SAM.gov has already archived are in no file we read, so the
    week's tables and email would leave them out without saying so."""
    files = []
    for fy in fiscal_years(start):
        try:
            files.append(download(ARCHIVE.format(fy=fy), dest / f"FY{fy}.csv"))
        except requests.HTTPError as e:
            status = e.response.status_code if e.response is not None else None
            if not archive_missing_ok(fy, status, today):
                raise SystemExit(f"SAM.gov's FY{fy} archive could not be downloaded ({e}); the week's archived "
                                 "notices would be missing, so the run stops: no dataset upload, post or email")
            log.setdefault("archives_missing", []).append(f"FY{fy}: {e} (new fiscal year, not written yet)")
    return files


def check_week_not_empty(week: str, n_records: int, n_tracked: int) -> None:
    """Stop when SAM.gov's files gave no notices for the week. Every real week has hundreds; none means a
    truncated or empty download, and the run would otherwise go green having published nothing.
    ALLOW_EMPTY_WEEK=1 lets a genuinely empty week through."""
    if n_tracked == 0 and os.environ.get("ALLOW_EMPTY_WEEK", "").strip().lower() not in {"1", "true", "yes"}:
        raise SystemExit(f"week {week}: {n_records} records in SAM.gov's files and no solicitations or "
                         "sources-sought notices; stopping (set ALLOW_EMPTY_WEEK=1 if that is right)")


def held_problems(week: str) -> list[str]:
    """Why the week's post must be held: its model_calls problems (digest.py). A publishing run always has a post
    here (digest.py writes one or finds one already built), so a missing post is an error, not a pass."""
    from solicitations import digest
    path = digest.POSTS / f"{week}.json"
    if not path.exists():
        raise SystemExit(f"no post at {path} after the digest step; stopping before anything is published")
    return digest.post_problems(path)


def step(name: str, args: list[str], log: dict, ok=(0,)) -> int:
    print(f"== {name}: {' '.join(args)}", flush=True)
    rc = subprocess.call([sys.executable, "-m", *args])
    log[name] = {"exit": rc}
    if rc not in ok:
        raise SystemExit(f"{name} failed (exit {rc})")
    return rc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="solicitations.weekly")
    ap.add_argument("--week", default=None, help="Monday the week starts (default: last full week)")
    ap.add_argument("--work", type=Path, default=Path("work"))
    # Spending limits (2026-12-01; the owner: set them so a run is unlikely to hit them, and a run that does fails
    # with no email). Evidence, weekly.yml runs 43883487862, 43923986244, 43944454830 (Nov 16), 45273619174 (Nov 23),
    # 46067250509 (Nov 27), 46532463327 (Nov 30). Largest observed, one track: solicitation, 475-477 notices,
    # estimate $1.98, actual $1.06; sources sought, 543-560 notices, estimate $1.13, actual $0.34. Per notice:
    # solicitation estimate ~$0.0042, actual ~$0.0022; sources sought estimate ~$0.0020, actual ~$0.0006.
    # Seasonal peak: SAM.gov's FY2025-FY2027 archives plus the active file (downloaded 2026-12-01), counted the way
    # week.py and this module pick tracks, give at most 1,068 solicitations (week of 2026-08-17; spring weeks
    # 2026-03..05 run 744-975) and 618 sources sought (2026-08-03) a week, against 381-479 and 353-550 in the
    # November weeks above (the counts for those weeks match the runs within 4%). Peak week, solicitation track:
    # estimate ~1,068 x $0.0042 = $4.5, actual ~$2.4. $15 is about 3.3x the peak estimate and 6x its actual cost.
    ap.add_argument("--max-usd", type=float, default=15.0,
                    help="limit on each track's extraction, checked on the estimate before sending and on the actual cost after")
    # The post: the picks call (Opus 5.5; largest 2026-11-02, 104,616 in / 853 out: $0.54 recorded at the $5/$25 then
    # in prompts.yaml, $0.44 at the $4/$20 list price), the opening call (2026-11-23, 21,990 / 1,665: $0.15 recorded,
    # $0.12 at list) and the subject call (under $0.01). Largest total at list prices about $0.57; candidates grow
    # with the week's notices (about 2.2x at the peak week), so about $1.3 at peak. $4 is about 3x that peak and 7x
    # the largest observed.
    ap.add_argument("--post-max-usd", type=float, default=4.0,
                    help="limit on the post's model calls (picks, opening, subject), estimate and actual")
    ap.add_argument("--no-publish", action="store_true")
    ap.add_argument("--sending", action="store_true",
                    help="the email will be sent (RFP_EMAIL_SEND): a post whose model calls failed holds the whole "
                         "week (no dataset upload; exit 3, so the workflow builds, deploys and saves nothing)")
    ap.add_argument("--skip-piee", action="store_true")
    ap.add_argument("--skip-if-published", action="store_true",
                    help="exit 0 before any download or model call when the week's post is already saved and was not "
                         "held (the workflow passes it on scheduled runs, so an automatic second run does not re-extract "
                         "the week and overwrite the dataset files already published and emailed)")
    ap.add_argument("--piee-minutes", type=float, default=150, help="time budget for PIEE (about 105 s a notice)")
    a = ap.parse_args(argv)
    week = a.week or last_week(dt.datetime.now(dt.timezone.utc).date())
    start = dt.date.fromisoformat(week)
    if start.weekday() != 0:
        raise SystemExit(f"{week} is not a Monday")
    end = (start + dt.timedelta(days=6)).isoformat()
    w = a.work / week
    (w / "csv").mkdir(parents=True, exist_ok=True)
    log: dict = {"week": week, "started": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    if a.skip_if_published and not a.no_publish:
        from solicitations import digest
        post = digest.POSTS / f"{week}.json"
        if post.exists() and not digest.held_post(post):
            # data/posts/<week>.json is committed only after the dataset upload, site deploy and a good post, so the
            # week is published. The workflow's later steps still run: they rebuild the same site, commit nothing,
            # and the email step skips an edition already sent (or sends one an earlier run never got to).
            print(f"{post} is already saved and was not held: the week is published; no download, extraction "
                  "or upload", flush=True)
            return 0
    held_file = a.work / "held.json"
    held_file.unlink(missing_ok=True)   # left by an earlier held run of this work folder

    files = [download(ACTIVE, w / "csv" / "active.csv")]
    files += download_archives(start, w / "csv", dt.datetime.now(dt.timezone.utc).date(), log)
    week_csv = w / "week.csv"
    step("week", ["solicitations.week", "--from", week, "--to", end, *map(str, files), "--out", str(week_csv)], log)

    rows = list(csv.DictReader(open(week_csv)))
    sol, ss = tracks(rows)
    for name, ids in (("solicitation", sol), ("sources_sought", ss), ("tracks", sol + ss)):
        (w / f"ids_{name}.txt").write_text("\n".join(ids) + "\n")
    log["tracks"] = {"week_records": len(rows), "solicitation": len(sol), "sources_sought": len(ss)}
    check_week_not_empty(week, len(rows), len(sol) + len(ss))

    text = w / "text"
    step("fetch", ["solicitations.fetch", str(week_csv), "--out", str(text), "--only", str(w / "ids_tracks.txt")], log)
    if not a.skip_piee:
        # exit 2 = PIEE unreachable or asking for a login: carry on without it, and say so
        rc = step("piee", ["solicitations.piee", str(week_csv), "--text", str(text), "--only", str(w / "ids_tracks.txt"),
                           "--max-minutes", str(a.piee_minutes)],
                  log, ok=(0, 2))
        log["piee"]["note"] = "stopped: PIEE unreachable or asked for a login" if rc == 2 else "ok"

    answers = w / "answers.jsonl"
    for profile in ("solicitation", "sources_sought"):
        step(f"run_{profile}", ["solicitations.run", str(week_csv), "--ids", str(w / f"ids_{profile}.txt"),
                                "--profile", profile, "--text", str(text), "--out", str(answers),
                                "--max-usd", str(a.max_usd)], log)
    # Notices the extraction gave no answer for (a batch request that errored or expired) drop out of the tables;
    # digest.py records each as an item failure in the post: one doesn't hold the week, more than half do.
    from solicitations.run import unanswered
    ids_by_profile = {p: (w / f"ids_{p}.txt").read_text().split() for p in ("solicitation", "sources_sought")}
    failures = [f for p, ids in ids_by_profile.items() for f in unanswered(answers, ids, p)]
    n_asked = sum(len(ids) for ids in ids_by_profile.values())   # the denominator for "more than half failed"
    failures_file = w / "model_failures.json"
    failures_file.write_text(json.dumps({"items": n_asked, "failures": failures}, indent=1))
    log["unanswered"] = len(failures)
    log["extraction_asked"] = n_asked
    if failures:
        print(f"{len(failures)} of {n_asked} notice(s) have no extraction answer (the week is held only if more "
              f"than half do)", file=sys.stderr)
    checked = w / "checked.jsonl"
    step("check", ["solicitations.check", str(week_csv), str(answers), "--text", str(text), "--out", str(checked)], log)

    publish = a.work / "publish"
    if not a.no_publish:
        from huggingface_hub import snapshot_download
        hf_retry(snapshot_download, HF_REPO_ID, repo_type="dataset", local_dir=str(publish),
                 allow_patterns=["data/*/*.parquet", "data/*/*.csv"])
    step("table", ["solicitations.table", str(week_csv), str(checked), "--week", week, "--text", str(text), "--out", str(publish)], log)
    step("sample", ["solicitations.sample", str(week_csv), str(checked), "--text", str(text), "--out", str(w / "checks"),
                    "--seed", week.replace("-", "")], log)
    # the post before the upload, so a post over its spending limit stops the run before anything is published
    step("digest", ["solicitations.digest", str(publish), "--week", week, "--max-usd", str(a.post_max_usd),
                    "--model-failures", str(failures_file)]
         + (["--dry-run"] if a.no_publish else []), log)
    if a.sending and not a.no_publish:
        problems = held_problems(week)
        if problems:
            # the owner's rule (2026-12-06): a held week holds everything, not only the email
            log["held"] = problems
            log["finished"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
            (a.work / f"weekly_{week}.json").write_text(json.dumps(log, indent=1))
            held_file.write_text(json.dumps({"week": week, "problems": problems}, indent=1))
            print("HELD: the week's model calls did not all work; no dataset upload, site, post or email: "
                  + " | ".join(problems), file=sys.stderr)
            return HELD_EXIT
    if a.no_publish:
        step("card", ["solicitations.hf", "card", str(publish)], log)
    else:
        step("hf", ["solicitations.hf", "publish", str(publish), "--message", f"Add week of {week}"], log)
    log["finished"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    (a.work / f"weekly_{week}.json").write_text(json.dumps(log, indent=1))
    print(json.dumps(log, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
