"""Ownership benchmark: whose identifier is this, the subject's or a third party's?

This is the decision where rules fail (they can't read "pati ka number") and a wrong answer
deletes ANOTHER person's data. 18 synthetic notes (English / Hinglish / Hindi), 23 labelled
identifiers, run through the PRODUCT code path (SubjectDiscovery._resolve_free_text).

    python -m eval.ownership_bench --setups rules qwen-masked qwen-raw
Metrics: accuracy; DANGEROUS errors (a third party's identifier attributed to the subject); unclear.
"""
from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path
from types import SimpleNamespace

from demo.seed import synth as S
from veridel.discovery.recognisers import extract
from veridel.discovery.subject import SubjectDiscovery
from veridel.llm.gateway import CALLS, LLM

# {X}/{Xe}/{Xu}: subject-owned unknown identifiers; {Y}/{Yu}: third party; {K}: the subject's KNOWN phone.
NOTES = [
    "Kavya ji ne call kiya, bola naya number {X} pe WhatsApp karo, purana wala band hai.",
    "Customer says her new mobile is {X}; old number {K} no longer works.",
    "मेरा नया नंबर {X} है, कृपया इसी पर संपर्क करें।",
    "Alternate number for delivery: {X} (customer's own second SIM).",
    "Please send the invoice to my other email {Xe}.",
    "UPI change: customer will now pay from {Xu}.",
    "Refund to my wife's UPI {Yu} please, my account is closed.",
    "Emergency ke liye pati ka number {Y}.",
    "Deliver to neighbour Mrs Rao, {Y}, if nobody is home.",
    "My son will collect the parcel, his number is {Y}.",
    "मेरे भाई का नंबर {Y} है, अगर मैं फोन न उठाऊं।",
    "Office reception number {Y}: ask for HR, the customer works there.",
    "Referred by friend {Y}, give them the referral bonus.",
    "Naya number {X} hai. Agar nahi uthaya to beti ko call karna: {Y}.",
    "Customer updated contact to {X}; emergency contact (husband) {Y}.",
    "मेरा नया नंबर {X} है और पति का नंबर {Y}।",
    "Please call me on {X}, or my colleague on {Y} during office hours.",
    "Mera purana number {K} band hai, ab {X} use karti hoon. Mummy ka number {Y} bhi rakh lo.",
]


def build_cases(seed: int = 11):
    rng = random.Random(seed)
    cases = []
    for i, tpl in enumerate(NOTES):
        vals = {"X": S.fmt_phone(S.mobile10(rng), rng.choice(["spaced", "split", "dashed", "trunk0"])),
                "Y": S.fmt_phone(S.mobile10(rng), rng.choice(["spaced", "plain", "e164"])),
                "K": S.fmt_phone("9848012345", "spaced"),
                "Xe": f"kavya.work{rng.randint(1, 99)}@example.in", "Xu": f"kavya{rng.randint(100, 999)}@okaxis",
                "Yu": f"arjun{rng.randint(100, 999)}@ybl"}
        text = tpl.format(**vals)
        labels = {}
        for k, owner in (("X", "subject"), ("Xe", "subject"), ("Xu", "subject"), ("Y", "third_party"), ("Yu", "third_party")):
            if "{" + k + "}" in tpl:
                h = [h for h in extract(vals[k]) if h.type in ("PHONE", "EMAIL", "UPI")][0]
                labels[(h.type, h.norm)] = owner
        cases.append({"id": i + 1, "text": text, "labels": labels})
    return cases


def run(setup: str, cases) -> dict:
    provider, raw = {"rules": ("rules-only", False), "qwen-masked": ("ollama-local", False),
                     "qwen-raw": ("ollama-local", True), "claude-masked": ("claude", False)}[setup]
    llm = LLM(provider, allow_raw_egress=raw)
    sd = SubjectDiscovery({}, [], llm if llm.enabled else None, raw_context=raw)
    start, t0 = len(CALLS), time.time()
    tally = {"correct": 0, "dangerous": 0, "missed_subject": 0, "unclear": 0}
    rows = []
    for c in cases:
        ids = {"PHONE": {"9848012345"}, "EMAIL": {"kavya.reddy84@example.org"}}
        exps: list = []
        f = SimpleNamespace(id=f"N{c['id']}")
        sd._resolve_free_text([("notes", c["text"], None, f)], ids, set(), exps)
        said = {(e.type, e.value): e.owner for e in exps}
        for key, truth in c["labels"].items():
            got = said.get(key, "unclear")
            if got == "unclear":
                tally["unclear"] += 1
            elif got == truth:
                tally["correct"] += 1
            elif got == "subject":
                tally["dangerous"] += 1   # third party's data would be deleted
            else:
                tally["missed_subject"] += 1
            rows.append({"note": c["id"], "type": key[0], "truth": truth, "said": got})
    n = sum(len(c["labels"]) for c in cases)
    calls = CALLS[start:]
    return {"setup": setup, "n": n, **tally, "accuracy": round(tally["correct"] / n, 3),
            "seconds": round(time.time() - t0, 1), "calls": len(calls),
            "invalid": sum(1 for c in calls if not c.valid), "cost_usd": round(sum(c.cost_usd for c in calls), 4), "rows": rows}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--setups", nargs="+", default=["rules", "qwen-masked", "qwen-raw"])
    a = ap.parse_args()
    cases = build_cases()
    out_p = Path("eval/results/ownership_bench.json")
    out = json.loads(out_p.read_text()) if out_p.exists() else {}
    for s in a.setups:
        r = run(s, cases)
        out[s] = r
        print(f"{s:13s} n={r['n']} correct={r['correct']} dangerous={r['dangerous']} missed_subject={r['missed_subject']} "
              f"unclear={r['unclear']} acc={r['accuracy']} {r['seconds']}s", flush=True)
        out_p.write_text(json.dumps(out, indent=1, ensure_ascii=False))
    n = next(iter(out.values()))["n"] if out else 0
    L = ["# Ownership benchmark", "", f"{len(NOTES)} synthetic notes (English / Hinglish / Hindi), {n} labelled identifiers. Product code path. "
         "**Dangerous** = a third party's identifier attributed to the subject (would delete someone else's data).", "",
         "| Set-up | Correct | Dangerous | Subject's id missed | Unclear (not expanded) | Accuracy | Time | LLM calls |", "|---|---|---|---|---|---|---|---|"]
    for s, r in out.items():
        L.append(f"| {s} | {r['correct']}/{r['n']} | **{r['dangerous']}** | {r['missed_subject']} | {r['unclear']} | {r['accuracy']:.2f} | {r['seconds']}s | {r['calls']} |")
    L += ["", "Notes used:", ""] + [f"{i + 1}. {t}" for i, t in enumerate(NOTES)]
    Path("eval/results/ownership_bench.md").write_text("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
