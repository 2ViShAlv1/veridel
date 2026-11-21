"""Field-level discovery: which fields hold personal data, and of what type.

Rules first (value recognisers + Presidio NER + a column-name dictionary). Only the
*ambiguous* fields go to the LLM, and it gets profile statistics and masked samples,
never raw values.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from ..connectors.base import FieldProfile
from ..llm.gateway import LLM
from .masking import mask_samples
from .recognisers import extract, ner

ID_TYPES = ["EMAIL", "PHONE", "AADHAAR", "PAN", "GSTIN", "UPI", "IFSC", "PINCODE"]
ALL_TYPES = ID_TYPES + ["PERSON", "ADDRESS", "DOB", "USER_ID"]

NAME_DICT = [  # obvious column names any sensible rules baseline would know
    (r"(^|_)(e_?mail)($|_)", "EMAIL"), (r"(^|_)(phone|mobile|msisdn)($|_)", "PHONE"),
    (r"(^|_)(full_?name|first_?name|last_?name|billing_name|requester_name|cust_?name|name)$", "PERSON"),
    (r"(^|_)(address|line1|line2|street|billing_address)($|_)", "ADDRESS"), (r"(^|_)(pin_?code|zip)($|_)", "PINCODE"),
    (r"(^|_)(dob|date_of_birth|birth_?date)($|_)", "DOB"), (r"aadhaar|aadhar|uid", "AADHAAR"), (r"(^|_)pan($|_)", "PAN"),
    (r"gstin", "GSTIN"), (r"(^|_)upi", "UPI"), (r"(^|_)(user|customer)_?id$", "USER_ID"),
]
NOT_PERSONAL_CONTAINERS = {"products"}


@dataclass
class FieldClass:
    system: str
    container: str
    field: str
    rule_types: list[str]
    final_types: list[str]
    ratios: dict[str, float] = field(default_factory=dict)
    free_text: bool = False
    ambiguous: bool = False
    decided_by: str = "rules"         # rules | llm | rules (llm failed: needs review)
    needs_review: bool = False
    links_to: str | None = None
    rationale: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _leaf(field_name: str) -> str:
    return field_name.split(".")[-1].lower()


def rule_classify(p: FieldProfile) -> FieldClass:
    leaf = _leaf(p.field)
    name_types = {t for pat, t in NAME_DICT if re.search(pat, leaf)}
    if leaf.endswith("_id") and leaf not in ("user_id", "customer_id"):
        name_types = set()  # foreign keys like shipping_address_id are not personal data themselves
    if leaf in ("name", "sku") and p.container in NOT_PERSONAL_CONTAINERS:
        name_types = set()
    vals = [v for v in p.samples if v]
    n = max(len(vals), 1)
    counts: dict[str, int] = {}
    for v in vals:
        for t in {h.type for h in extract(v)}:
            counts[t] = counts.get(t, 0) + 1
    free_text = p.avg_len > 30 and p.distinct_ratio > 0.5
    # NER only for text-like fields; spaCy on numbers or ids is pure noise.
    if any(c.isalpha() for v in vals[:5] for c in v) and p.avg_len > 3 and p.container not in NOT_PERSONAL_CONTAINERS:
        for v in vals[:20]:
            for t in {t for t, *_ in ner(v)}:
                counts[t] = counts.get(t, 0) + 1
    ratios = {t: round(c / n, 2) for t, c in counts.items()}
    types = set(name_types)
    for t, r in ratios.items():
        thr = 0.05 if free_text else (0.3 if t in ("PERSON", "ADDRESS") else 0.1)
        if r >= thr:
            types.add(t)
    max_r = max(ratios.values(), default=0.0)
    ambiguous = (not name_types) and p.container not in NOT_PERSONAL_CONTAINERS and (
        free_text or "." in p.field or 0 < max_r < 0.9 or bool(re.search(r"ref|contact|meta|note|misc|c\d|info|data", leaf)))
    return FieldClass(p.system, p.container, p.field, sorted(types), sorted(types), ratios, free_text, ambiguous)


LLM_SYSTEM = """You classify database fields for a DPDP (India) data-erasure tool.
You NEVER see real values: samples are masked. <PHONE_n shape=...>, <EMAIL_n ...>, <PAN_n ...> etc. are
identifiers a rule engine already detected; <W:Xxxx> is an unknown word (often a name or a place);
<HI> is an unknown Hindi word; N is a digit.
For each field decide which personal-data types it holds. Use the field name, the statistics and the masked samples.
Types: EMAIL PHONE AADHAAR PAN GSTIN UPI IFSC PINCODE PERSON ADDRESS DOB USER_ID (a key that identifies a customer
in another table). Return an empty list for non-personal fields (e.g. courier tracking numbers, SKUs, amounts,
timestamps of system events). Be precise: a checksum-valid 12-digit number in a column called awb_no is a courier
airway-bill number, not an Aadhaar number."""

LLM_SCHEMA = {
    "type": "object",
    "properties": {"fields": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "field": {"type": "string"},
            "pii_types": {"type": "array", "items": {"type": "string", "enum": ALL_TYPES}},
            "free_text": {"type": "boolean"},
            "links_to": {"type": ["string", "null"]},
            "confidence": {"type": "number"},
            "rationale": {"type": "string"},
        },
        "required": ["field", "pii_types", "free_text", "links_to", "confidence", "rationale"],
        "additionalProperties": False}}},
    "required": ["fields"], "additionalProperties": False,
}


def classify_fields(profiles: list[FieldProfile], llm: LLM | None = None, mask_mode: str = "shape",
                    raw_samples: bool = False, only_ambiguous: bool = True) -> list[FieldClass]:
    """raw_samples=True is ONLY for the synthetic-data ablation (set-ups b' and c')."""
    classes = [rule_classify(p) for p in profiles]
    if not llm or not llm.enabled:
        return classes
    by_container: dict[tuple[str, str], list[tuple[FieldClass, FieldProfile]]] = {}
    for c, p in zip(classes, profiles):
        if c.ambiguous or not only_ambiguous:
            by_container.setdefault((c.system, c.container), []).append((c, p))
    for (system, container), items in by_container.items():
        lines = []
        for c, p in items:
            samples = [s[:200] for s in p.samples[:6]] if raw_samples else mask_samples(p.samples[:6], mask_mode)
            lines.append({"field": c.field, "dtype": p.dtype, "rows": p.n, "null_ratio": round(p.null_ratio, 2),
                          "distinct_ratio": round(p.distinct_ratio, 2), "avg_len": round(p.avg_len, 1),
                          "rule_engine_hits": c.ratios, "samples": samples})
        import json
        names = [c.field for c, _ in items]
        user = (f"System: {system}\nContainer: {container}\nFields:\n" + json.dumps(lines, ensure_ascii=False, indent=1)
                + f"\n\nReturn exactly {len(names)} entries, one per field, using these exact field names: "
                + ", ".join(names))
        res = llm.json("classify_fields", LLM_SYSTEM, user, LLM_SCHEMA, max_tokens=3000)
        got = {f["field"]: f for f in (res.data or {}).get("fields", [])} if res.ok else {}
        for c, _ in items:
            f = got.get(c.field)
            if f is None:
                c.needs_review, c.decided_by = True, "rules (llm failed: needs review)"
                continue
            c.final_types = sorted(set(f["pii_types"]))
            c.free_text = f["free_text"] or c.free_text
            c.links_to, c.rationale, c.decided_by = f["links_to"], f["rationale"][:300], "llm"
    return classes
