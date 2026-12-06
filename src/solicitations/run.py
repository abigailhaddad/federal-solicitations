"""Send notices to Claude Haiku 5.5 as one Message Batch and save the answers.

    uv run python -m solicitations.run work/week.csv --ids work/pilot_ids.txt --out work/answers.jsonl --max-usd 1 [--dry-run]

Spending limit, --max-usd: exits 1 without sending if the estimated cost (prompt length, and output like the J&A
runs) is over it, and exits 1 after the batch if the batch's actual cost is over it (the answers are saved first).
Either way weekly.py stops the run there, so nothing is published or emailed for the week.
A request in the batch that errors or gives no usable answer is saved with "answer": null and its error; the run
still exits 0, and weekly.py lists those notices (unanswered) so the post records them (one doesn't hold the week; more than half do).
Notices already in --out with this prompt version are skipped. The batch id is printed when created;
if the run dies after that, --resume-batch ID fetches the answers without sending anything again.
"""
import argparse
import json
import sys
from pathlib import Path

from federal_ja.analysis import llm

from . import fields, prepare
from .config import CONFIG

MODEL = CONFIG["extraction"]["model"]          # prompts.yaml
EFFORT = CONFIG["extraction"]["effort"]
MAX_TOKENS = CONFIG["extraction"]["max_tokens"]
EST_OUTPUT_TOKENS = 4_500   # p90 of measured output per notice was ~4,300 (solicitations)


# Prompt size is capped in prepare.py (130,000 characters) so every prompt stays under Haiku's
# long-prompt price point; the estimate below assumes the densest text seen (1.4 characters a token).
def fit(doc, instr, profile):
    p, f = prepare.prompt(doc, instr)
    return p, {**f, "tokens": None}


def accepted(r: dict, profile: str) -> bool:
    """An answer that counts for this profile: the current prompt version, or an earlier version whose input was
    not cut (the excerpt change can't affect it). check.py reads answers the same way."""
    if r.get("answer") is None:
        return False
    version = fields.PROFILES[profile]["version"]
    return r.get("prompt_version") == version or (
        r.get("prompt_version") in fields.PROFILES[profile].get("accept_uncut", [])
        and not (r.get("input") or {}).get("cut"))


def unanswered(answers: Path, ids: list[str], profile: str) -> list[dict]:
    """The notices in ids with no accepted answer in answers: the batch request errored, expired or gave no usable
    answer, or the notice was never sent (no fetched text). Each one is missing from the week's tables, so
    digest.py records it in the post (topic_mail.LLMCheck): kind "refused" for a request that came back with no
    usable answer and no error, else "item_failed" (a request that errored or expired, or text that wasn't
    fetched). One such notice does not hold the week; more than half of the week's notices do (2026-12-05 rule)."""
    errors, ok, empty = {}, set(), set()
    if Path(answers).exists():
        for line in Path(answers).read_text().splitlines():
            r = json.loads(line)
            if r.get("profile") not in (None, profile):
                continue
            if accepted(r, profile):
                ok.add(r["notice_id"])
            elif r.get("error"):
                errors[r["notice_id"]] = r["error"]
            elif r.get("answer") is None:
                empty.add(r["notice_id"])
    return [{"notice_id": nid, "profile": profile,
             "kind": "refused" if nid in empty and nid not in errors else "item_failed",
             "error": errors.get(nid, "no usable answer" if nid in empty else "no answer (not sent)")}
            for nid in ids if nid not in ok]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("week_csv")
    ap.add_argument("--ids", required=True)
    ap.add_argument("--profile", required=True, choices=list(fields.PROFILES))
    ap.add_argument("--text", default="work/text")
    ap.add_argument("--out", default="work/answers.jsonl")
    ap.add_argument("--max-usd", type=float, required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--resume-batch", default=None)
    a = ap.parse_args(argv)
    version = fields.PROFILES[a.profile]["version"]
    want = Path(a.ids).read_text().split()
    out = Path(a.out)
    done = set()
    if out.exists():
        for line in out.read_text().splitlines():
            r = json.loads(line)
            if accepted(r, a.profile):
                done.add(r["notice_id"])
    rows = {r["notice_id"]: r for r in prepare.rows(a.week_csv)}
    text = Path(a.text)
    instr = fields.instructions(a.profile)
    prompts, facts, missing = {}, {}, []
    for nid in want:
        if nid in done:
            continue
        if not (text / f"{nid}.json.gz").exists():
            missing.append(nid)
            continue
        doc = prepare.load(text, rows[nid])
        p, f = fit(doc, instr, a.profile)
        prompts[nid], facts[nid] = p, f
    def tokens(nid):   # exact when counted; else at the densest rate seen (1.4 characters a token)
        return facts[nid]["tokens"] or int(len(prompts[nid][0] + prompts[nid][1]) / 1.4)
    est = sum(llm.cost_usd(MODEL, tokens(n), EST_OUTPUT_TOKENS, price_mult=llm.BATCH_PRICE_MULT) for n in prompts)
    big = sum(1 for n in prompts if tokens(n) > llm.LONG_PROMPT_TOKENS)
    print(json.dumps({"to_send": len(prompts), "already_done": len(done & set(want)), "not_fetched": len(missing),
                      "estimated_usd": round(est, 3), "prompts_over_100k_tokens": big,
                      "cut_packages": sum(f["cut"] for f in facts.values())}))
    if a.dry_run or not prompts:
        return 0
    if est > a.max_usd:
        print(f"over the spending limit: estimate ${est:.2f} is over --max-usd {a.max_usd}; nothing sent", file=sys.stderr)
        return 1
    res = llm.batch_call(prompts, schema=fields.schema(a.profile), tool_name="record_notice", model=MODEL,
                         max_tokens=MAX_TOKENS, effort=EFFORT, resume_id=a.resume_batch)
    spent, failed = 0.0, 0
    with out.open("a") as fh:
        for nid, r in res.items():
            if isinstance(r, Exception):
                failed += 1
                fh.write(json.dumps({"notice_id": nid, "prompt_version": version, "profile": a.profile, "model": MODEL,
                                     "answer": None, "error": str(r)[:300]}) + "\n")
                continue
            answer, usage = r
            spent += usage.get("cost_usd") or 0
            fh.write(json.dumps({"notice_id": nid, "prompt_version": version, "profile": a.profile, "model": MODEL,
                                 "effort": EFFORT, "answer": answer, "usage": usage, "input": facts[nid]}) + "\n")
    print(json.dumps({"answered": len(res) - failed, "failed": failed, "spent_usd": round(spent, 4)}))
    if spent > a.max_usd:
        print(f"over the spending limit: spent ${spent:.2f}, --max-usd {a.max_usd}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
