"""Repeat-run stability and the tamper test.

repeat: the same request on a freshly re-seeded environment N times. Compares the findings set,
        the plan (system, container, action) and the verification result across runs.
tamper: edit one audit row in the DB; verify_chain must name exactly that row.

    python -m eval.repeat_and_tamper repeat --provider ollama-local --subject u0003 --runs 3
    python -m eval.repeat_and_tamper tamper
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from sqlalchemy import select, text

RESULTS = Path("eval/results")


def repeat(provider: str, subject: str, runs: int) -> dict:
    from eval.completeness import score
    from eval.independent_check import check
    from veridel import service
    from veridel.models import Plan, PlanStep, init_db, session

    init_db()
    m = json.loads(Path("demo/data/manifest.json").read_text())
    p = next(x for x in m["people"] if x["key"] == subject)
    out = []
    for i in range(runs):
        subprocess.run([sys.executable, "-m", "demo.seed.generate"], check=True, capture_output=True)
        t0 = time.time()
        r = service.run_all({"EMAIL": [p["email"]], "PHONE": [p["phone"]]}, provider=provider, verbose=lambda *_: None)
        r = service.get_request(r.id)
        with session() as s:
            plan = s.execute(select(Plan).where(Plan.request_id == r.id, Plan.status == "approved")).scalars().first()
            steps = s.execute(select(PlanStep).where(PlanStep.plan_id == plan.id)).scalars().all()
        findings = sorted(f"{f['system']}:{json.dumps(f['locator'], sort_keys=True)}" for f in r.discovery["findings"])
        plan_sig = sorted(f"{st.system}/{st.container}/{st.action}" for st in steps)
        residual = score(check([subject]))[subject]["residual"]
        exp = sorted(f"{e['type']}:{e['owner']}" for e in r.discovery["expansions"])
        out.append({"run": i + 1, "request": r.id, "status": r.status, "findings": len(findings), "plan_steps": len(steps),
                    "drafted_by": plan.drafted_by, "independent_residual": residual, "expansions": exp,
                    "_findings": findings, "_plan": plan_sig, "seconds": round(time.time() - t0, 1)})
        print(f"run {i + 1}: {r.status} findings={len(findings)} steps={len(steps)} residual={residual} "
              f"expansions={exp} ({out[-1]['seconds']}s)", flush=True)
    same_f = all(o["_findings"] == out[0]["_findings"] for o in out)
    same_p = all(o["_plan"] == out[0]["_plan"] for o in out)
    same_e = all(o["expansions"] == out[0]["expansions"] for o in out)
    res = {"provider": provider, "subject": subject, "runs": [{k: v for k, v in o.items() if not k.startswith("_")} for o in out],
           "identical_findings": same_f, "identical_plan": same_p, "identical_expansions": same_e,
           "all_complete": all(o["status"] == "complete" for o in out)}
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"repeat_{provider}_{subject}.json").write_text(json.dumps(res, indent=1))
    return res


def tamper() -> dict:
    from veridel import audit
    from veridel.models import init_db, session

    init_db()
    for i in range(5):
        audit.append("tamper_demo_event", {"i": i, "note": "synthetic"})
    before = audit.verify_chain()
    target = before.entries - 2
    with session() as s:
        orig = s.execute(text("select payload::text from audit_log where seq=:s"), {"s": target}).scalar()
        s.execute(text("update audit_log set payload = (:p)::json where seq=:s"),
                  {"p": json.dumps({"i": 999, "note": "edited by an insider"}), "s": target})
        s.commit()
    after = audit.verify_chain()
    with session() as s:
        s.execute(text("update audit_log set payload = (:p)::json where seq=:s"), {"p": orig, "s": target})
        s.commit()
    restored = audit.verify_chain()
    res = {"entries": before.entries, "tampered_row": target, "before_ok": before.ok, "detected": not after.ok,
           "reported_row": after.broken_at, "reason": after.reason, "exact_row": after.broken_at == target,
           "after_restore_ok": restored.ok}
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "tamper.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["repeat", "tamper"])
    ap.add_argument("--provider", default="rules-only")
    ap.add_argument("--subject", default="u0003")
    ap.add_argument("--runs", type=int, default=3)
    a = ap.parse_args()
    if a.what == "repeat":
        print(json.dumps({k: v for k, v in repeat(a.provider, a.subject, a.runs).items() if k != "runs"}, indent=1))
    else:
        tamper()
