"""Deletion plan: policy engine -> (optional) LLM draft -> rule validator -> human approval.

The validator is the safety net. Whatever the LLM writes, a plan is rejected if it:
  * targets a record that discovery did not attribute to the subject (wrong person),
  * skips any finding or any system found during discovery,
  * deletes a record that carries a legal retention flag,
  * asks a connector for an action it can't do (e.g. editing an immutable backup).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta

from .connectors.base import Connector
from .discovery.subject import Finding
from .llm.gateway import LLM

ACTIONS = ["delete", "anonymise", "rewrite", "redact", "retain", "suppress"]
TODAY = date(2026, 11, 21)

# ------------------------------------------------------------------ retention policy (ChaiCart defaults)
POLICY = {
    "tax_invoice": {
        "applies": lambda f: f.system == "postgres" and f.container == "invoices",
        "legal_basis": "Tax record: CGST Act 2017 s.36 requires accounts and invoices to be kept until 72 months "
                       "after the annual-return due date (verify before relying on it). DPDP Act s.8(7)/s.12(3) allow "
                       "retention 'necessary for compliance with any law'.",
        "retain_days": 72 * 30 + 270,
    },
    "processing_logs": {
        "applies": lambda f: f.system == "logs" and f.date and date.fromisoformat(f.date) >= TODAY - timedelta(days=365),
        "legal_basis": "DPDP Rules 2025 r.8(3): personal data, traffic data and logs of processing kept for at least one "
                       "year from the date of processing (r.8 applies from 13 May 2027; enabled here in readiness mode). "
                       "Access restricted; erased when the year ends.",
        "retain_days": 365,
    },
}


@dataclass
class Step:
    finding_id: str
    system: str
    container: str
    locator: dict
    action: str
    fields: list[str] = field(default_factory=list)
    order: int = 0
    legal_basis: str = ""
    retain_until: str | None = None
    rationale: str = ""

    @property
    def idempotency_key(self) -> str:
        return hashlib.sha256(json.dumps([self.system, self.locator, self.action, self.fields], sort_keys=True,
                                         default=str).encode()).hexdigest()[:32]


@dataclass
class PlanDraft:
    steps: list[Step]
    drafted_by: str
    summary: str = ""
    llm_error: str = ""

    def to_dict(self) -> dict:
        return {"drafted_by": self.drafted_by, "summary": self.summary, "llm_error": self.llm_error,
                "steps": [asdict(s) | {"idempotency_key": s.idempotency_key} for s in self.steps]}


def retention_flag(f: Finding) -> tuple[str, dict] | None:
    for name, rule in POLICY.items():
        if rule["applies"](f):
            return name, rule
    return None


def _retain_until(f: Finding, rule: dict) -> str:
    start = date.fromisoformat(f.date) if f.date else TODAY
    return (start + timedelta(days=rule["retain_days"])).isoformat()


def _pii_cols(f: Finding) -> list[str]:
    return sorted(p for p, t in f.pii_fields.items() if t and t != ["USER_ID"])


def policy_action(f: Finding, connectors: dict[str, Connector], retained_keys: set[str]) -> Step:
    """The deterministic default for one finding."""
    s = Step(f.id, f.system, f.container, f.locator, "delete")
    flag = retention_flag(f)
    if flag:
        name, rule = flag
        s.action, s.legal_basis, s.retain_until = "retain", rule["legal_basis"], _retain_until(f, rule)
        s.rationale = f"Retention rule '{name}' applies."
        return s
    conn = connectors.get(f.system)
    if f.system == "backup":
        s.action, s.locator = "suppress", {"file": f.locator["file"]}
        s.rationale = "Backups are immutable; suppress and let the copy expire with rotation."
    elif f.system == "s3" and "row" in f.locator:
        s.action, s.rationale = "rewrite", "Shared export file: remove only the subject's row."
    elif f.system == "logs":
        s.action, s.rationale = "redact", "Log line older than the r.8(3) one-year window: redact in place."
    elif f.system == "postgres" and conn is not None:
        children = conn.referencing(f.locator["table"], f.locator["pk"])
        child_keys = {"postgres:" + json.dumps({"table": t, "pk": pk}, sort_keys=True, default=str) for t, pk in children}
        if child_keys & retained_keys:
            s.action, s.fields = "anonymise", [c for c in _pii_cols(f) if c not in ("user_id",)] + ["user_id"]
            s.rationale = "Row is referenced by a retained tax record: erase its personal fields, keep the row."
        else:
            s.rationale = "Personal data with no retention need: delete the row."
    else:
        s.rationale = "Personal data with no retention need: delete."
    return s


ORDER = {"helpdesk": 10, "crm": 11, "mongo": 20, "s3": 30, "logs": 40, "postgres": 50, "backup": 90}
PG_ORDER = {"invoices": 0, "orders": 1, "addresses": 2, "legacy_customers": 3, "users": 9}


def _order(s: Step) -> int:
    base = ORDER.get(s.system, 60) * 10
    if s.system == "postgres":
        base += PG_ORDER.get(s.container, 5)
    return base


def rules_plan(findings: list[Finding], connectors: dict[str, Connector]) -> PlanDraft:
    retained = {f.loc_key for f in findings if retention_flag(f)}
    steps, seen_backup = [], set()
    for f in findings:
        st = policy_action(f, connectors, retained)
        if f.via == "llm_expansion":
            st.rationale = ("CONFIRM: linked only through an identifier the AI attributed to this customer. " + st.rationale)
        if st.action == "suppress":
            if st.locator["file"] in seen_backup:
                continue
            seen_backup.add(st.locator["file"])
        steps.append(st)
    steps.sort(key=_order)
    for i, s in enumerate(steps, start=1):
        s.order = i
    return PlanDraft(steps, "rules", f"{len(steps)} steps from the retention policy.")


# ------------------------------------------------------------------ LLM draft
PLAN_SYSTEM = """You draft data-erasure plans for a DPDP (India) compliance tool. You see only metadata about
findings (system, container, which fields hold which personal-data types, dates), never values.
For EVERY finding choose one action: delete | anonymise (null the listed personal fields, keep the row) |
rewrite (remove the subject's row from a shared file) | redact (blank a log line) | retain (keep, with legal basis) |
suppress (immutable backup). A policy engine proposes a default per finding; follow it unless you have a clear
reason, and explain any change. Never drop a finding. Order steps so that children are processed before parents
(e.g. users last) and vendors early. Give a short plain-English rationale per step for the human approver."""

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "steps": {"type": "array", "items": {"type": "object", "properties": {
            "finding_id": {"type": "string"}, "action": {"type": "string", "enum": ACTIONS},
            "fields": {"type": "array", "items": {"type": "string"}}, "order": {"type": "integer"},
            "legal_basis": {"type": "string"}, "rationale": {"type": "string"}},
            "required": ["finding_id", "action", "fields", "order", "legal_basis", "rationale"],
            "additionalProperties": False}}},
    "required": ["summary", "steps"], "additionalProperties": False,
}


def llm_plan(findings: list[Finding], connectors: dict[str, Connector], llm: LLM) -> PlanDraft:
    base = rules_plan(findings, connectors)
    if not llm.enabled:
        return base
    by_id = {s.finding_id: s for s in base.steps}
    rows = []
    for f in findings:
        d = by_id.get(f.id)
        if d is None:
            continue  # duplicate backup lines collapse into one suppress step
        rows.append({"finding_id": f.id, "system": f.system, "container": f.container, "found_via": f.via,
                     "personal_fields": f.pii_fields, "free_text_fields": f.free_text_fields, "date": f.date,
                     "policy_default": {"action": d.action, "fields": d.fields, "legal_basis": d.legal_basis[:160]}})
    user = "Findings:\n" + json.dumps(rows, ensure_ascii=False, indent=1)
    res = llm.json("draft_plan", PLAN_SYSTEM, user, PLAN_SCHEMA, max_tokens=6000)
    if not res.ok:
        base.drafted_by, base.llm_error = "rules (llm draft failed: needs review)", res.error
        return base
    steps = []
    for s in res.data["steps"]:
        d = by_id.get(s["finding_id"])
        if d is None:  # unknown id: keep it so the validator can reject the plan visibly
            steps.append(Step(s["finding_id"], "?", "?", {}, s["action"], s["fields"], s["order"], s["legal_basis"],
                              None, s["rationale"]))
            continue
        locator = {"file": d.locator["file"]} if d.system == "backup" else d.locator
        steps.append(Step(d.finding_id, d.system, d.container, locator, s["action"],
                          s["fields"] or d.fields, s["order"], s["legal_basis"] or d.legal_basis,
                          d.retain_until if s["action"] == "retain" else None, s["rationale"]))
    steps.sort(key=lambda x: x.order)
    return PlanDraft(steps, f"llm:{llm.provider}", res.data["summary"][:500])


# ------------------------------------------------------------------ validator
CAPS = {"postgres": {"delete", "anonymise"}, "mongo": {"delete", "anonymise"}, "s3": {"delete", "rewrite"},
        "logs": {"redact"}, "crm": {"delete"}, "helpdesk": {"delete"}, "backup": {"suppress"}}


def validate(plan: PlanDraft, findings: list[Finding], connectors: dict[str, Connector] | None = None) -> dict:
    errors, warnings = [], []
    by_id = {f.id: f for f in findings}
    covered: dict[str, int] = {}
    backup_files = {f.locator["file"] for f in findings if f.system == "backup"}
    for s in plan.steps:
        f = by_id.get(s.finding_id)
        if f is None:
            errors.append(f"step targets {s.finding_id}, which discovery did not attribute to this subject")
            continue
        if s.system != f.system or (s.system != "backup" and s.locator != f.locator):
            errors.append(f"step for {s.finding_id} points at a different record than the finding")
        covered[s.finding_id] = covered.get(s.finding_id, 0) + 1
        caps = connectors[s.system].capabilities | {"retain"} if connectors and s.system in connectors else CAPS.get(s.system, set()) | {"retain"}
        if s.action not in caps:
            errors.append(f"{s.finding_id}: {s.system} cannot '{s.action}' (capabilities: {sorted(caps)})")
        flag = retention_flag(f)
        if flag and s.action != "retain":
            errors.append(f"{s.finding_id}: retention rule '{flag[0]}' applies, but the plan says '{s.action}'")
        if s.action == "retain" and not s.legal_basis.strip():
            errors.append(f"{s.finding_id}: 'retain' needs a recorded legal basis")
        if s.action == "anonymise" and not s.fields:
            errors.append(f"{s.finding_id}: 'anonymise' must list the fields to erase")
    for f in findings:
        if f.system == "backup":
            continue
        if f.id not in covered:
            errors.append(f"finding {f.id} ({f.system}/{f.container}) is not covered by any step")
        elif covered[f.id] > 1:
            warnings.append(f"finding {f.id} has {covered[f.id]} steps")
    planned_backups = {s.locator.get("file") for s in plan.steps if s.system == "backup"}
    for b in backup_files - planned_backups:
        errors.append(f"backup {b} contains the subject's data but has no suppress step")
    systems_found = {f.system for f in findings}
    systems_planned = {s.system for s in plan.steps}
    for missing in sorted(systems_found - systems_planned):
        errors.append(f"system '{missing}' was found during discovery but the plan never touches it")
    pg = [s for s in plan.steps if s.system == "postgres" and s.action == "delete"]
    users = [s.order for s in pg if s.container == "users"]
    if users and any(s.order > min(users) for s in pg if s.container in ("addresses", "legacy_customers")):
        warnings.append("child rows are scheduled after the users row (works because of FK cascades, but is fragile)")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "checked_at": datetime.now().isoformat()}
