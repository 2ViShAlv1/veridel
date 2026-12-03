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
# HELD-OUT: written AFTER the error analysis that motivated the kinship veto, to check it isn't overfitted.
HELDOUT = [
    "Bhaiya ka number {Y} hai, unse confirm karo.",
    "I changed my number last week, new one is {X}.",
    "Customer ki didi ka UPI {Yu} se payment aaya tha.",
    "अब मेरा व्हाट्सएप नंबर {X} है।",
    "For gifting, ship to my cousin at {Y}.",
    "Contact me at {Xe} from now on, the old email is closed.",
    "Driver ka number {Y}, gate pe call karna.",
    "Mera dusra number {X} hai, aur padosi ka {Y} agar main ghar pe na hoon.",
    "Please note my husband's email {Ye} for invoices.",
    "Use {Xu} for my refund.",
]


def build_cases(seed: int = 11, notes=None, split: str = "dev"):
    rng = random.Random(seed)
    cases = []
    for i, tpl in enumerate(notes or NOTES):
        vals = {"X": S.fmt_phone(S.mobile10(rng), rng.choice(["spaced", "split", "dashed", "trunk0"])),
                "Y": S.fmt_phone(S.mobile10(rng), rng.choice(["spaced", "plain", "e164"])),
                "K": S.fmt_phone("9848012345", "spaced"),
                "Xe": f"kavya.work{rng.randint(1, 99)}@example.in", "Xu": f"kavya{rng.randint(100, 999)}@okaxis",
                "Yu": f"arjun{rng.randint(100, 999)}@ybl", "Ye": f"arjun.r{rng.randint(1, 99)}@example.com"}
        text = tpl.format(**vals)
        labels = {}
        for k, owner in (("X", "subject"), ("Xe", "subject"), ("Xu", "subject"), ("Y", "third_party"),
                         ("Yu", "third_party"), ("Ye", "third_party")):
            if "{" + k + "}" in tpl:
                h = [h for h in extract(vals[k]) if h.type in ("PHONE", "EMAIL", "UPI")][0]
                labels[(h.type, h.norm)] = owner
        cases.append({"id": f"{split}-{i + 1}", "split": split, "text": text, "labels": labels})
    return cases


def run(setup: str, cases) -> dict:
    provider, raw, model = {"rules": ("rules-only", False, None), "qwen-masked": ("ollama-local", False, None),
                            "qwen-raw": ("ollama-local", True, None), "claude-masked": ("claude", False, None),
                            # A1 comparison: a second small local model, same masked prompts and code path
                            "gemma3-4b-masked": ("ollama-local", False, "gemma3:latest")}[setup]
    llm = LLM(provider, model=model, allow_raw_egress=raw)
    sd = SubjectDiscovery({}, [], llm if llm.enabled else None, raw_context=raw)
    start, t0 = len(CALLS), time.time()
    rows = []
    for c in cases:
        ids = {"PHONE": {"9848012345"}, "EMAIL": {"kavya.reddy84@example.org"}}
        exps: list = []
        f = SimpleNamespace(id=c["id"])
        sd._resolve_free_text([("notes", c["text"], None, f)], ids, set(), exps)
        final = {(e.type, e.value): e.owner for e in exps}
        raw_llm = {(e.type, e.value): (e.llm_owner or e.owner) for e in exps}
        for key, truth in c["labels"].items():
            rows.append({"note": c["id"], "split": c["split"], "type": key[0], "truth": truth,
                         "said": final.get(key, "unclear"), "said_no_veto": raw_llm.get(key, "unclear")})
    calls = CALLS[start:]
    out = {"setup": setup, "seconds": round(time.time() - t0, 1), "calls": len(calls),
           "invalid": sum(1 for c in calls if not c.valid), "cost_usd": round(sum(c.cost_usd for c in calls), 4), "rows": rows}
    for split in ("dev", "heldout"):
        for variant, col in (("product", "said"), ("no_veto", "said_no_veto")):
            out[f"{split}_{variant}"] = score([r for r in rows if r["split"] == split], col)
    return out


def score(rows, col) -> dict:
    t = {"n": len(rows), "correct": 0, "dangerous": 0, "missed_subject": 0, "unclear": 0}
    for r in rows:
        got = r[col]
        if got == "unclear":
            t["unclear"] += 1
        elif got == r["truth"]:
            t["correct"] += 1
        elif got == "subject":
            t["dangerous"] += 1   # a third party's data would be deleted
        else:
            t["missed_subject"] += 1
    t["accuracy"] = round(t["correct"] / t["n"], 3) if t["n"] else 0.0
    return t


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--setups", nargs="+", default=["rules", "qwen-masked"])
    a = ap.parse_args()
    cases = build_cases(11, NOTES, "dev") + build_cases(12, HELDOUT, "heldout")
    out_p = Path("eval/results/ownership_bench.json")
    out = json.loads(out_p.read_text()) if out_p.exists() else {}
    out = {k: v for k, v in out.items() if "dev_product" in v}  # drop results from the old format
    for s in a.setups:
        r = run(s, cases)
        out[s] = r
        print(s, {k: v for k, v in r.items() if k.endswith(("_product", "_no_veto"))}, f"{r['seconds']}s", flush=True)
        out_p.write_text(json.dumps(out, indent=1, ensure_ascii=False))
    L = ["# Ownership benchmark", "",
         f"Whose identifier is it, the customer's or someone else's? {len(NOTES)} dev notes + {len(HELDOUT)} **held-out** notes "
         "(English / Hinglish / Hindi, synthetic), run through the product code path. **Dangerous** = a third party's "
         "identifier attributed to the customer (would delete someone else's data). *Unclear* = not expanded (safe, may miss a copy). "
         "The kinship veto (rules can only downgrade 'subject' to 'unclear') was designed after the dev-set error analysis; "
         "the held-out notes were written afterwards to check it.", "",
         "| Set-up | Split | Veto | Correct | Dangerous | Customer's id missed | Unclear | Accuracy | Run time (all 34 ids, CPU) |", "|---|---|---|---|---|---|---|---|---|"]
    for s, r in out.items():
        for split in ("dev", "heldout"):
            for variant in (("no_veto", "product") if s != "rules" else ("product",)):
                t = r[f"{split}_{variant}"]
                L.append(f"| {s} | {split} | {'on' if variant == 'product' else 'off'} | {t['correct']}/{t['n']} | **{t['dangerous']}** | "
                         f"{t['missed_subject']} | {t['unclear']} | {t['accuracy']:.2f} | {r['seconds']}s |")
    L += ["", "Dev notes:", ""] + [f"{i + 1}. {t}" for i, t in enumerate(NOTES)]
    L += ["", "Held-out notes:", ""] + [f"{i + 1}. {t}" for i, t in enumerate(HELDOUT)]
    Path("eval/results/ownership_bench.md").write_text("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
