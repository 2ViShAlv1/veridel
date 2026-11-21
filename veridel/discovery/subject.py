"""Subject discovery: every record, in every system, that belongs to one Data Principal.

1. Direct matches: a record contains one of the subject's identifiers (normalised, so
   "098480 12345", "+91-98480-12345" and "919848012345" all match).
2. Links: Postgres foreign keys (orders -> invoices) and ID reuse across systems
   (Mongo chats.user_id = users.id).
3. Identity expansion: identifiers found inside the subject's records. Those in structured
   fields (orders.upi_id, legacy ref_no) are accepted. Those in FREE TEXT are ambiguous:
   "naya number X" is the subject's, "pati ka number Y" is her husband's. Rules-only mode
   never expands from free text (it can't tell these apart). LLM mode asks the model to judge
   ownership from MASKED context, and expanded identifiers are shown for human approval.
4. Name-only matches never link (two customers can share a name). They're reported as near-misses.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field

from ..connectors.base import Connector, Record, container_family, field_family
from ..llm.gateway import LLM
from .masking import mask_text
from .recognisers import extract, normalise
from .schema import FieldClass

LINK_TYPES = ("EMAIL", "PHONE", "UPI", "PAN", "AADHAAR", "GSTIN")

# Relationship words. If one appears just before an identifier, an LLM verdict of "subject" is
# downgraded to "unclear": rules may only make the AI MORE cautious, never less.
KIN = re.compile(
    r"(?i)\b(husband|wife|son|daughter|brother|sister|mother|father|mom|mum|mummy|dad|papa|friend|neighbou?r|colleague|"
    r"boss|office|reception|driver|maid|relative|cousin|uncle|aunt|pati|patni|beta|beti|bhai|bhaiya|didi|behen|maa|"
    r"dost|padosi|chacha|mama|nana|nani|dada|dadi)\b|पति|पत्नी|बेटा|बेटी|भाई|बहन|माँ|मां|पिता|पापा|दोस्त|पड़ोसी|दीदी")


def kin_before(text: str, start: int, window: int = 45) -> str | None:
    """A relationship word in the same clause, shortly before the identifier at `start`."""
    seg = text[max(0, start - window):start]
    cut = max(seg.rfind(ch) for ch in ".।!?\n;")
    if cut >= 0:
        seg = seg[cut + 1:]
    m = KIN.search(seg)
    return m.group(0) if m else None
FREE_TEXT_FAMILIES = {"notes", "messages.body", "transcript.text", "line", "content", "description", "gift_msg"}


@dataclass
class Finding:
    id: str
    system: str
    container: str
    locator: dict
    via: str                                   # direct | fk | id_link
    matched_by: list[str]
    pii_fields: dict[str, list[str]]
    free_text_fields: list[str] = field(default_factory=list)
    date: str | None = None
    third_party_refs: int = 0
    record_fields: list[str] = field(default_factory=list)

    @property
    def loc_key(self) -> str:
        return self.system + ":" + json.dumps(self.locator, sort_keys=True, default=str, ensure_ascii=False)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Expansion:
    type: str
    value: str          # raw normalised identifier: stays in the company DB, never in the audit log
    source: str         # finding id
    field: str
    decided_by: str     # structured | llm | llm + rules veto | rules (unresolved)
    owner: str          # subject | third_party | unclear
    rationale: str = ""
    llm_owner: str | None = None  # the model's raw verdict, before any rules veto


@dataclass
class DiscoveryResult:
    findings: list[Finding]
    identifiers: dict[str, list[str]]
    expansions: list[Expansion]
    near_misses: list[dict]
    llm_calls: int = 0
    rounds: int = 0
    errors: dict[str, str] = field(default_factory=dict)
    user_ids: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"findings": [f.to_dict() for f in self.findings], "identifiers": self.identifiers,
                "user_ids": self.user_ids,
                "expansions": [asdict(e) for e in self.expansions], "near_misses": self.near_misses,
                "llm_calls": self.llm_calls, "rounds": self.rounds, "errors": self.errors}


OWNERSHIP_SYSTEM = """You help a DPDP (India) erasure tool decide who an identifier belongs to.
The customer who asked for erasure is called THE SUBJECT. You see a MASKED support note from one of the
subject's own records: <PHONE_n ...>, <EMAIL_n ...>, <UPI_n ...> are identifiers (values hidden);
<W:Xxxx> and <HI> are unknown words (often names). Text may be English, Hindi or Hinglish.
Some identifiers are already known to be the subject's (marked KNOWN_SUBJECT). For each UNKNOWN identifier
decide its owner: "subject" if the text says it is the subject's own (e.g. "mera naya number", "her new number",
"naya number ... pe WhatsApp karo"), "third_party" if it belongs to someone else (husband/pati, wife/patni,
friend, office, emergency contact), "unclear" otherwise. Be conservative: wrongly attributing a number to the
subject would delete another person's data."""

OWNERSHIP_SCHEMA = {
    "type": "object",
    "properties": {"decisions": {"type": "array", "items": {
        "type": "object",
        "properties": {"ref": {"type": "string"}, "owner": {"type": "string", "enum": ["subject", "third_party", "unclear"]},
                       "relation": {"type": "string"}, "rationale": {"type": "string"}},
        "required": ["ref", "owner", "relation", "rationale"], "additionalProperties": False}}},
    "required": ["decisions"], "additionalProperties": False,
}


def _hid(t: str, v: str) -> str:
    return hashlib.sha256(f"{t}:{v}".encode()).hexdigest()[:10]


class SubjectDiscovery:
    def __init__(self, connectors: dict[str, Connector], field_classes: list[FieldClass],
                 llm: LLM | None = None, mask_mode: str = "shape", raw_context: bool = False):
        self.connectors, self.llm, self.mask_mode, self.raw_context = connectors, llm, mask_mode, raw_context
        self.classes = {(c.system, c.container, c.field): c for c in field_classes}
        self.llm_calls = 0
        self.llm_ids: set[tuple[str, str]] = set()  # identifiers accepted ONLY because the LLM attributed them

    # ------------------------------------------------------------------ helpers
    def _class(self, rec: Record, path: str) -> FieldClass | None:
        fam = field_family(path)
        return self.classes.get((rec.system, container_family(rec.system, rec.container), fam))

    def _is_free_text(self, rec: Record, path: str) -> bool:
        c = self._class(rec, path)
        fam = field_family(path)
        return (c is not None and c.free_text) or fam in FREE_TEXT_FAMILIES or fam.split(".")[-1] in FREE_TEXT_FAMILIES

    def _hits(self, rec: Record):
        for path, v in rec.fields.items():
            if isinstance(v, str) and v:
                for h in extract(v):
                    if h.type in LINK_TYPES:
                        yield path, h

    def _pii_fields(self, rec: Record) -> dict[str, list[str]]:
        out: dict[str, set[str]] = {}
        for path, v in rec.fields.items():
            if v in (None, ""):
                continue
            c = self._class(rec, path)
            types = set(c.final_types) if c else set()
            if isinstance(v, str):
                types |= {h.type for h in extract(v)}
            if types:
                out.setdefault(path, set()).update(types)
        return {k: sorted(v) for k, v in out.items()}

    def _user_link_fields(self, rec: Record) -> list[str]:
        out = []
        for path in rec.fields:
            c = self._class(rec, path)
            if c and ("USER_ID" in c.final_types or (c.links_to or "").endswith("users.id")):
                out.append(path)
        return out

    # ------------------------------------------------------------------ main
    def run(self, identifiers: dict[str, list[str]], max_rounds: int = 3, user_ids: list | None = None,
            expand: bool = True, near_misses: bool = True) -> DiscoveryResult:
        ids: dict[str, set[str]] = {}
        for t, vals in identifiers.items():
            for v in vals:
                n = normalise(t, v)
                if n:
                    ids.setdefault(t.upper(), set()).add(n)
        user_ids: set = set(user_ids or [])
        names: set[str] = set()
        findings: dict[str, Finding] = {}
        expansions: list[Expansion] = []
        decided: set[tuple[str, str]] = set()
        errors: dict[str, str] = {}
        rounds = 0

        def add(rec: Record, via: str, matched: list[str]) -> Finding:
            k = rec.loc_key
            if k in findings:
                f = findings[k]
                f.matched_by = sorted(set(f.matched_by) | set(matched))
                return f
            f = Finding(f"F{len(findings) + 1:03d}", rec.system, rec.container, rec.locator, via, sorted(set(matched)),
                        self._pii_fields(rec), [p for p in rec.fields if self._is_free_text(rec, p)],
                        rec.meta.get("date"), record_fields=list(rec.fields))
            findings[k] = f
            return f

        records_by_key: dict[str, Record] = {}
        for rounds in range(1, max_rounds + 1):
            before = sum(len(v) for v in ids.values()) + len(user_ids)
            for name, conn in self.connectors.items():
                try:
                    for rec in conn.find(ids):
                        mhits = [h for _, h in self._hits(rec) if h.norm in ids.get(h.type, ())]
                        matched = sorted({h.type for h in mhits})
                        only_llm = bool(mhits) and all((h.type, h.norm) in self.llm_ids for h in mhits)
                        link = [p for p in self._user_link_fields(rec) if rec.fields.get(p) in user_ids]
                        if matched or link:
                            records_by_key[rec.loc_key] = rec
                            add(rec, ("llm_expansion" if only_llm else "direct") if matched else "id_link", matched or ["USER_ID"])
                            if rec.system == "postgres" and rec.container == "users":
                                user_ids.add(rec.fields.get("id"))
                                if rec.fields.get("full_name"):
                                    names.add(rec.fields["full_name"])
                except Exception as e:  # noqa: BLE001 - one system down must not hide the others
                    errors[name] = f"{type(e).__name__}: {e}"
            # Postgres foreign keys: rows that reference the subject's rows (orders -> invoices, ...)
            pg = self.connectors.get("postgres")
            if pg is not None and "postgres" not in errors:
                frontier = [f for f in findings.values() if f.system == "postgres"]
                seen = {f.loc_key for f in frontier}
                while frontier:
                    f = frontier.pop()
                    for child, pk in pg.referencing(f.locator["table"], f.locator["pk"]):
                        rec = pg.get({"table": child, "pk": pk})
                        if rec and rec.loc_key not in seen:
                            seen.add(rec.loc_key)
                            records_by_key[rec.loc_key] = rec
                            nf = add(rec, "fk", [f"FK:{f.locator['table']}"])
                            frontier.append(nf)
            if not expand:
                break
            # Identity expansion
            pending: dict[str, list[tuple[str, str, object, Finding]]] = {}
            for k, f in list(findings.items()):
                rec = records_by_key.get(k)
                if rec is None or f.system == "backup":  # a backup is a copy: expand from the primary only
                    continue
                for path, h in self._hits(rec):
                    if h.norm in ids.get(h.type, ()) or (h.type, h.norm) in decided:
                        continue
                    if self._is_free_text(rec, path):
                        pending.setdefault(k, []).append((path, rec.fields[path], h, f))
                    else:
                        decided.add((h.type, h.norm))
                        ids.setdefault(h.type, set()).add(h.norm)
                        expansions.append(Expansion(h.type, h.norm, f.id, path, "structured", "subject",
                                                    "found in a structured field of the subject's own record"))
            for k, items in pending.items():
                self._resolve_free_text(items, ids, decided, expansions)
            if sum(len(v) for v in ids.values()) + len(user_ids) == before:
                break

        # Near-misses: same full name, but no identifier or link. Never deleted.
        near = []
        if names and near_misses:
            for name, conn in self.connectors.items():
                if name in errors or conn.kind == "backup":
                    continue
                try:
                    for rec in conn.records():
                        if rec.loc_key in findings:
                            continue
                        for path, v in rec.fields.items():
                            if isinstance(v, str) and any(n in v for n in names):
                                near.append({"system": rec.system, "container": rec.container, "locator": rec.locator,
                                             "field": path, "reason": "same name only: not linked"})
                                break
                except Exception:  # noqa: BLE001
                    pass
        return DiscoveryResult(list(findings.values()), {t: sorted(v) for t, v in ids.items()}, expansions, near,
                               self.llm_calls, rounds, errors, sorted(user_ids))

    def _resolve_free_text(self, items, ids, decided, expansions) -> None:
        """One LLM call per record: who owns each unknown identifier in this free text?"""
        unknown_refs: dict[str, tuple] = {}
        texts = []
        values = {path: value for path, value, *_ in items}
        counters: dict = {}  # shared, so refs are unique across the record's fields
        for path, value, _h, f in items:
            if path in {p for p, *_ in texts}:
                continue
            m = mask_text(value, self.mask_mode, counters)
            text = m.text
            for ref, hit in m.refs.items():
                if hit.type not in LINK_TYPES:
                    continue
                known = hit.norm in ids.get(hit.type, ())
                text = text.replace(f"<{ref} ", f"<{ref} {'KNOWN_SUBJECT' if known else 'UNKNOWN'} ", 1)
                if not known:
                    unknown_refs[f"{path}|{ref}"] = (hit, f, path)
            if self.raw_context:  # ablation only: unmasked text, synthetic data
                text = value + "\n(identifiers in order: " + ", ".join(
                    f"{r}={'KNOWN_SUBJECT' if h.norm in ids.get(h.type, ()) else 'UNKNOWN'}"
                    for r, h in m.refs.items()) + ")"
            texts.append((path, text))
        if not unknown_refs:
            return
        if not self.llm or not self.llm.enabled:
            for hit, f, path in unknown_refs.values():
                decided.add((hit.type, hit.norm))
                expansions.append(Expansion(hit.type, hit.norm, f.id, path, "rules (unresolved)", "unclear",
                                            "identifier in free text; rules cannot tell whose it is, so it is not expanded"))
            return
        user = "\n\n".join(f"Field `{p}`:\n{t}" for p, t in texts)
        user += "\n\nDecide the owner of every UNKNOWN identifier. Use refs like " + ", ".join(
            sorted({k.split('|')[1] for k in unknown_refs}))
        res = self.llm.json("identifier_ownership", OWNERSHIP_SYSTEM, user, OWNERSHIP_SCHEMA, max_tokens=1500)
        self.llm_calls += 1
        dec = {d["ref"]: d for d in (res.data or {}).get("decisions", [])} if res.ok else {}
        for key, (hit, f, path) in unknown_refs.items():
            ref = key.split("|")[1]
            d = dec.get(ref)
            decided.add((hit.type, hit.norm))
            if d is None:
                expansions.append(Expansion(hit.type, hit.norm, f.id, path, "llm (failed: needs review)", "unclear",
                                            res.error or "no decision returned"))
                continue
            owner, by = d["owner"], "llm"
            kin = kin_before(values.get(path, ""), hit.start) if owner == "subject" else None
            if kin:
                owner, by = "unclear", "llm + rules veto"
            expansions.append(Expansion(hit.type, hit.norm, f.id, path, by, owner,
                                        (f"vetoed: '{kin}' just before it. " if kin else "") +
                                        f"{d['relation']}: {d['rationale']}"[:280], llm_owner=d["owner"]))
            if owner == "subject":
                ids.setdefault(hit.type, set()).add(hit.norm)
                self.llm_ids.add((hit.type, hit.norm))
