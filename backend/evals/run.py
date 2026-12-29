"""Measure the real agents against the expected answers. Uses Lyzr credit.

  uv run python -m evals.run                 all samples
  uv run python -m evals.run 01 08           only samples starting with 01 or 08
Set LYZR_MODEL to compare models. Results go to evals/results/<model>.json.
"""
import json
import os
import sys
import tempfile
import time
from datetime import date
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent
os.environ["DATABASE_URL"] = "sqlite:///" + (Path(tempfile.mkdtemp()) / "eval.db").as_posix()
os.environ["DAILY_RUN_CAP"] = "200"

from sqlalchemy import select  # noqa: E402

from app import config, facts, inbox, worker  # noqa: E402
from app.agents.verify import _norm  # noqa: E402
from app.models import AgentRun, Job, Session, Submission, init_db  # noqa: E402


facts.today = lambda: date(2026, 12, 29)     # when the samples were written


def grade(s: Submission, want: dict) -> dict:
    if want.get("manual"):
        return {"checks": {"passed to a person": s.status == "manual"}}
    if not s.assessment:
        return {"checks": {"prepared": False}, "problem": s.problem}
    x, a, checks = s.extraction, s.assessment, {}
    for field, expected in want["fields"].items():
        got = x["fields"][field]["value"]
        checks[field] = facts.money(got) == expected if field in facts.MONEY else _norm(str(expected)) in _norm(got)
    loss = facts.losses(x, {})
    checks |= {
        "location count": len(x["locations"]) == want["locations"], "schedule total": facts.schedule_total(x) == want["schedule_total"],
        "states": sorted({l["state"] for l in x["locations"]}) == want["states"], "claim count": (loss["claims"] or 0) == want["claims"],
        "incurred": (loss["incurred"] or 0) == want["incurred"], "loss run status": x["loss_history"]["status"] == want["loss_history"],
        "class": a["business_class"] == want["business_class"], "recommendation (agent alone)": a["agent_recommendation"] == want["recommendation"],
        "recommendation (as shown)": a["recommendation"] == want["recommendation"],
        "open items": sorted(i["id"] for i in s.flags) == sorted(want["items"]),
    }
    everything = [f for f in x["fields"].values() if f["value"]] + x["locations"] + x["losses"]
    reasons = a["reasons_for"] + a["concerns"]
    return {"checks": checks, "evidence": [sum(e["verified"] for e in everything), len(everything)],
            "reasons_with_valid_basis": [sum(r["basis_ok"] for r in reasons), len(reasons)],
            "unproven": [{k: e.get(k) for k in ("value", "doc", "loc", "quote")} for e in everything if not e["verified"]],
            "got": {"class": a["business_class"], "agent": a["agent_recommendation"], "items": [i["id"] for i in s.flags],
                    "tools": [c["tool"] for c in a["looked_up"]], "summary": a["summary"]}}


def main() -> None:
    wanted = json.loads((HERE / "expected.json").read_text(encoding="utf-8"))
    chosen = [m for m in inbox.manifest() if not sys.argv[1:] or m["key"].startswith(tuple(sys.argv[1:]))]
    config.SEED_ON_START = False
    init_db()
    inbox.seed()
    with Session() as db:
        for m in chosen:
            inbox.receive_sample(db, m)
        db.commit()
        jobs = db.scalars(select(Job).order_by(Job.id)).all()
    started = time.monotonic()
    late = [j for j, m in zip(jobs, chosen) if "duplicate" in m["key"]]      # needs the original to be read first
    work = lambda j: worker.run_job(j.id, j.submission_id, j.kind)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(work, [j for j in jobs if j not in late]))
    for j in late:
        work(j)
    results, right, total = {}, 0, 0
    with Session() as db:
        for s in db.scalars(select(Submission).order_by(Submission.id)):
            g = results[s.sample_key] = grade(s, wanted[s.sample_key])
            right, total = right + sum(g["checks"].values()), total + len(g["checks"])
            wrong = [k for k, ok in g["checks"].items() if not ok]
            print(f"{s.sample_key:26} {sum(g['checks'].values())}/{len(g['checks'])}  evidence {g.get('evidence', '-')}  "
                  f"wrong: {', '.join(wrong) or 'none'}  {g.get('problem') or ''}")
        runs = [{"submission": r.submission_id, "agent": r.agent, "seconds": r.seconds, "tools": len(r.tool_calls), "error": r.error}
                for r in db.scalars(select(AgentRun))]
    failed = sum(bool(r["error"]) for r in runs)
    print(f"\n{config.LYZR_MODEL}: {right}/{total} checks right, {len(runs)} runs, {failed} failed, {time.monotonic() - started:.0f}s")
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    name = config.LYZR_MODEL.replace("/", "_") + ("" if not sys.argv[1:] else "_partial")
    (out / f"{name}.json").write_text(json.dumps({"model": config.LYZR_MODEL, "right": right, "total": total, "results": results, "runs": runs}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
