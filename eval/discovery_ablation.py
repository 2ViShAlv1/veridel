"""Key ablation: discovery accuracy against the ground-truth manifest.

Set-ups:
  rules           Presidio + Indian recognisers + column-name dictionary (no AI)
  qwen-masked     rules + local Qwen 2.5 3B, masked inputs         (product, local mode)
  qwen-raw        rules + local Qwen, UNMASKED samples              (local mode may do this; synthetic data)
  claude-masked   rules + Claude, masked inputs                     (product, Claude mode)
  claude-raw      rules + Claude, UNMASKED samples. EVAL ONLY, synthetic data: measures what masking costs

Two levels:
  field level    which fields hold personal data, and which types (Postgres + Mongo schema truth)
  subject level  which records belong to each subject (record-level P/R/F1 per system)

    python -m eval.discovery_ablation --setups rules qwen-masked [--subjects 10]
Writes eval/results/discovery_ablation.{json,md}.
"""
from __future__ import annotations

import argparse
import json
import random
import time
from collections import defaultdict
from pathlib import Path

from veridel.config import settings
from veridel.connectors import registry
from veridel.discovery.schema import classify_fields
from veridel.discovery.subject import SubjectDiscovery
from veridel.llm.gateway import CALLS, LLM

RESULTS = Path("eval/results")
SETUPS = {
    "rules": ("rules-only", False), "qwen-masked": ("ollama-local", False), "qwen-raw": ("ollama-local", True),
    "claude-masked": ("claude", False), "claude-raw": ("claude", True),
    "qwen-ownership-only": ("ollama-local", False),  # rules fields + Qwen ownership: the product's local default
}


def prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 1.0
    r = tp / (tp + fn) if tp + fn else 1.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(p, 3), "recall": round(r, 3), "f1": round(f, 3)}


def field_level(classes, truth) -> dict:
    pred: dict[tuple, set] = defaultdict(set)
    decided: dict[tuple, str] = {}
    for c in classes:
        if c.system not in ("postgres", "mongo"):
            continue
        top = c.field.split(".")[0] if c.system == "postgres" else c.field
        pred[(c.system, c.container, top)] |= set(c.final_types)
        decided[(c.system, c.container, top)] = c.decided_by
    tp = fp = fn = 0
    per_type: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    diffs = []
    for t in truth:
        k = (t["system"], t["container"], t["field"])
        want, got = set(t["pii_types"]), pred.get(k, set())
        for ty in want | got:
            idx = 0 if (ty in want and ty in got) else (1 if ty in got else 2)
            per_type[ty][idx] += 1
        tp += len(want & got)
        fp += len(got - want)
        fn += len(want - got)
        if want != got:
            diffs.append({"field": ".".join(k[1:]), "truth": sorted(want), "predicted": sorted(got),
                          "decided_by": decided.get(k, "?")})
    return {"overall": prf(tp, fp, fn), "per_type": {t: prf(*v) for t, v in sorted(per_type.items())}, "errors": diffs}


def norm_loc(system: str, loc: dict) -> str:
    if system == "backup":
        loc = {"file": loc["file"]}
    loc = {k: v for k, v in loc.items() if k != "field"}
    return system + ":" + json.dumps(loc, sort_keys=True, default=str)


def subject_level(conns, classes, llm, manifest, keys, raw: bool) -> dict:
    people = {p["key"]: p for p in manifest["people"]}
    tot = defaultdict(lambda: [0, 0, 0])
    per_subject, own = {}, {"correct": 0, "wrong": 0, "unresolved": 0, "details": []}
    owner_of = {}
    for p in manifest["people"]:
        for k in ("phone", "alt_phone", "email", "upi", "pan", "aadhaar", "gstin"):
            if p.get(k):
                owner_of[p[k] if k != "email" and k != "upi" else p[k].lower()] = p["key"]
    t0 = time.time()
    for key in keys:
        p = people[key]
        res = SubjectDiscovery(conns, classes, llm, raw_context=raw).run({"EMAIL": [p["email"]], "PHONE": [p["phone"]]})
        truth = {norm_loc(l["system"], l["locator"]) for l in manifest["locations"] if l["owner"] == key}
        got = {norm_loc(f.system, f.locator) for f in res.findings}
        for loc in truth | got:
            s = loc.split(":", 1)[0]
            tot[s][0 if (loc in truth and loc in got) else (1 if loc in got else 2)] += 1
        per_subject[key] = prf(len(truth & got), len(got - truth), len(truth - got)) | {
            "missed": sorted(truth - got), "extra": sorted(got - truth)}
        for e in res.expansions:
            if e.decided_by == "structured":
                continue
            true_owner = owner_of.get(e.value)
            correct_owner = "subject" if true_owner == key else "third_party"
            if e.owner == "unclear":
                own["unresolved"] += 1
            elif e.owner == correct_owner:
                own["correct"] += 1
            else:
                own["wrong"] += 1
            own["details"].append({"subject": key, "type": e.type, "decided_by": e.decided_by, "said": e.owner,
                                   "truth": correct_owner})
    overall = [sum(v[i] for v in tot.values()) for i in range(3)]
    return {"overall": prf(*overall), "per_system": {s: prf(*v) for s, v in sorted(tot.items())},
            "per_subject": per_subject, "ownership": own, "seconds": round(time.time() - t0, 1)}


def pick_subjects(manifest, n: int) -> list[str]:
    fixed = ["u0001", "u0002", "u0003"]
    rng = random.Random(7)
    pool = [p["key"] for p in manifest["people"] if p["key"] not in fixed + ["u0004", "u0005", "u0006"]]
    # bias towards people with free-text notes (where the interesting cases are)
    noted = {l["owner"] for l in manifest["locations"] if l["system"] == "postgres" and "legacy" in json.dumps(l["locator"])}
    pool = sorted(set(pool) & noted) + sorted(set(pool) - noted)
    return fixed + rng.sample(pool[:40], max(0, n - 3))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--setups", nargs="+", default=["rules", "qwen-masked"])
    ap.add_argument("--subjects", type=int, default=10)
    a = ap.parse_args()
    manifest = json.loads((Path(settings().data_dir) / "manifest.json").read_text())
    conns = registry()
    profiles = [p for c in conns.values() for p in c.profile()]
    keys = pick_subjects(manifest, a.subjects)
    out_path = RESULTS / "discovery_ablation.json"
    results = json.loads(out_path.read_text()) if out_path.exists() else {}
    for name in a.setups:
        provider, raw = SETUPS[name]
        llm = LLM(provider, allow_raw_egress=raw)
        start = len(CALLS)
        t0 = time.time()
        use_fields_llm = llm.enabled and name != "qwen-ownership-only"
        classes = classify_fields(profiles, llm if use_fields_llm else None, raw_samples=raw)
        t_cls = time.time() - t0
        if name == "qwen-ownership-only":  # the product's own local setting: reuse as the app's schema cache
            (Path(settings().data_dir) / "field_classes_ollama-local.json").write_text(
                json.dumps([c.to_dict() for c in classes], ensure_ascii=False, indent=1))
        fl = field_level(classes, manifest["schema_truth"])
        sl = subject_level(conns, classes, llm if llm.enabled else None, manifest, keys, raw)
        calls = CALLS[start:]
        results[name] = {
            "provider": provider, "model": llm.model if llm.enabled else None, "raw_inputs": raw,
            "field_level": fl, "subject_level": sl, "subjects": keys,
            "latency": {"classify_s": round(t_cls, 1), "subject_discovery_s": sl["seconds"]},
            "llm": {"calls": len(calls), "invalid_responses": sum(1 for c in calls if not c.valid),
                    "tokens_in": sum(c.tokens_in for c in calls), "tokens_out": sum(c.tokens_out for c in calls),
                    "cost_usd": round(sum(c.cost_usd for c in calls), 4)},
        }
        print(f"{name:14s} field F1={fl['overall']['f1']:.3f} subject F1={sl['overall']['f1']:.3f} "
              f"R={sl['overall']['recall']:.3f} P={sl['overall']['precision']:.3f} "
              f"ownership={sl['ownership']['correct']}/{sl['ownership']['correct'] + sl['ownership']['wrong'] + sl['ownership']['unresolved']} "
              f"classify={t_cls:.0f}s calls={len(calls)}", flush=True)
        RESULTS.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(results, indent=1, ensure_ascii=False))
    write_markdown(results)


def write_markdown(results: dict) -> None:
    L = ["# Discovery ablation", "", "Ground truth: `demo/data/manifest.json` (synthetic). Generated by `eval/discovery_ablation.py`.", "",
         "| Set-up | Inputs to LLM | Field P | Field R | Field F1 | Subject P | Subject R | Subject F1 | Ownership correct | Classify time | LLM calls | Cost |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for n, r in results.items():
        f, s, o = r["field_level"]["overall"], r["subject_level"]["overall"], r["subject_level"]["ownership"]
        tot = o["correct"] + o["wrong"] + o["unresolved"]
        L.append(f"| {n} | {'—' if r['provider'] == 'rules-only' else ('RAW (eval only)' if r['raw_inputs'] else 'masked')} | "
                 f"{f['precision']:.2f} | {f['recall']:.2f} | **{f['f1']:.2f}** | {s['precision']:.2f} | {s['recall']:.2f} | **{s['f1']:.2f}** | "
                 f"{o['correct']}/{tot} ({o['unresolved']} unresolved, {o['wrong']} wrong) | {r['latency']['classify_s']}s | {r['llm']['calls']} | ${r['llm']['cost_usd']} |")
    for n, r in results.items():
        L += ["", f"## {n}: field-level errors", "", "| Field | Truth | Predicted | Decided by |", "|---|---|---|---|"]
        for e in r["field_level"]["errors"]:
            L.append(f"| `{e['field']}` | {', '.join(e['truth']) or '—'} | {', '.join(e['predicted']) or '—'} | {e['decided_by']} |")
        L += ["", f"Subject-level misses: " + "; ".join(f"{k}: {', '.join(v['missed']) or 'none'}" for k, v in r["subject_level"]["per_subject"].items() if v["missed"]) or "none"]
    (RESULTS / "discovery_ablation.md").write_text("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
