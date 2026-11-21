"""Deletion completeness and the manual-script baseline, both scored by the INDEPENDENT checker.

For each subject, on a freshly re-seeded environment:
  manual   what a busy backend dev typically runs: DELETE the users row (FK cascades take addresses)
           and delete the CRM contact found by email. Nothing else.
  veridel  the full 6-step flow (auto-approved plan) with the chosen AI provider.
Then eval/independent_check.py counts every place the subject's identifiers still appear,
split into EXPECTED (retained by law, suppressed backup) and RESIDUAL (missed copies).

    python -m eval.completeness --provider ollama-local --subjects u0001 u0002 u0003
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import httpx
import psycopg

from eval.independent_check import check

RESULTS = Path("eval/results")
PG = "postgresql://veridel:veridel@localhost:55432/chaicart"
LOG_CUTOFF = date(2025, 11, 21)  # DPDP Rules r.8(3): log lines newer than 1 year are retained


def reseed() -> None:
    subprocess.run([sys.executable, "-m", "demo.seed.generate"], check=True, capture_output=True)


def manual_script(email: str) -> float:
    t0 = time.time()
    with psycopg.connect(PG, autocommit=True) as c:
        uid = c.execute("select id from users where email=%s", (email,)).fetchone()
        if uid:
            c.execute("update orders set user_id=null where user_id=%s", uid)
            c.execute("delete from users where id=%s", uid)
    for item in httpx.get("http://localhost:58101/contacts", params={"q": email}).json()["data"]:
        httpx.delete(f"http://localhost:58101/contacts/{item['id']}")
    return time.time() - t0


def classify_hit(system: str, loc: str) -> str:
    """expected (allowed to remain, with a reason) vs residual (a missed copy)."""
    if system == "backup":
        return "expected:suppressed backup"
    if system == "postgres" and loc.startswith("invoices"):
        return "expected:tax retention"
    if system == "logs":
        m = re.match(r"app-(\d{4}-\d{2}-\d{2})\.log", loc)
        if m and date.fromisoformat(m.group(1)) >= LOG_CUTOFF:
            return "expected:r.8(3) log retention"
    return "residual"


def score(report: dict) -> dict:
    out = {}
    for key, r in report.items():
        exp, res = {}, {}
        for system, hits in r["hits"].items():
            for h in hits:
                c = classify_hit(system, h)
                bucket = exp if c.startswith("expected") else res
                bucket.setdefault(system, []).append(h)
        out[key] = {"residual": sum(len(v) for v in res.values()), "expected": sum(len(v) for v in exp.values()),
                    "residual_by_system": {k: len(v) for k, v in res.items()},
                    "residual_locations": res, "expected_by_system": {k: len(v) for k, v in exp.items()}}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="rules-only")
    ap.add_argument("--subjects", nargs="+", default=["u0001", "u0002", "u0003"])
    ap.add_argument("--skip-manual", action="store_true")
    a = ap.parse_args()
    from veridel import service
    from veridel.models import init_db

    init_db()
    m = json.loads(Path("demo/data/manifest.json").read_text())
    people = {p["key"]: p for p in m["people"]}
    results = {"provider": a.provider, "subjects": {}}
    for key in a.subjects:
        p = people[key]
        row = {"name": p["name"]}
        reseed()
        row["before"] = score(check([key]))[key]
        if not a.skip_manual:
            secs = manual_script(p["email"])
            row["manual"] = score(check([key]))[key] | {"seconds": round(secs, 2)}
            reseed()
        t0 = time.time()
        r = service.run_all({"EMAIL": [p["email"]], "PHONE": [p["phone"]]}, provider=a.provider, verbose=lambda *_: None)
        row["veridel"] = score(check([key]))[key] | {"seconds": round(time.time() - t0, 1), "request": r.id,
                                                     "status": r.status}
        results["subjects"][key] = row
        print(f"{key} {p['name']}: copies before={row['before']['residual'] + row['before']['expected']} | "
              f"manual missed={row.get('manual', {}).get('residual', '-')} | veridel residual={row['veridel']['residual']} "
              f"(expected kept={row['veridel']['expected']}, status={r.status}, {row['veridel']['seconds']}s)", flush=True)
    RESULTS.mkdir(exist_ok=True, parents=True)
    out = RESULTS / f"completeness_{a.provider}.json"
    out.write_text(json.dumps(results, indent=1, ensure_ascii=False))
    L = [f"# Deletion completeness ({a.provider})", "",
         "Counted by `eval/independent_check.py` (brute force, no shared code). *Expected* = kept on purpose "
         "(tax invoices, r.8(3) recent logs, suppressed backup). *Residual* = a missed copy.", "",
         "| Subject | Copies before | Manual script: missed | Veridel: residual | Veridel: kept on purpose | Veridel status | Veridel time |",
         "|---|---|---|---|---|---|---|"]
    for k, r in results["subjects"].items():
        before = r["before"]["residual"] + r["before"]["expected"]
        L.append(f"| {k} {r['name']} | {before} | {r.get('manual', {}).get('residual', '—')} "
                 f"({', '.join(f'{s}:{n}' for s, n in r.get('manual', {}).get('residual_by_system', {}).items())}) | "
                 f"**{r['veridel']['residual']}** | {r['veridel']['expected']} | {r['veridel']['status']} | {r['veridel']['seconds']}s |")
    (RESULTS / f"completeness_{a.provider}.md").write_text("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
