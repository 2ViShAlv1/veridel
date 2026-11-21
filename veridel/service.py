"""Orchestration of the six steps, used by both the CLI and the API worker.

received -> identity_verified -> discovered -> plan_ready -> plan_approved -> executing
         -> verifying -> complete | incomplete | paused | needs_manual_action | rejected
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import smtplib
import time
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

from cryptography.fernet import Fernet
from sqlalchemy import func, select

from . import audit
from .config import settings
from .connectors import registry
from .connectors.base import ConnectorDown, PermanentError, TransientError, canonical_hash
from .discovery.recognisers import normalise
from .discovery.schema import FieldClass, classify_fields
from .discovery.subject import Finding, SubjectDiscovery
from .llm.gateway import CALLS, LLM
from .models import ErasureRequest, LLMCall, Plan, PlanStep, Suppression, Verification, init_db, now, session
from .planning import PlanDraft, Step, llm_plan, rules_plan, validate

STEPS = ["discover", "plan", "notify", "delete", "verify", "evidence"]
RESPONSE_DAYS = 90  # DPDP Rules 2025 r.14(3): respond within a period not exceeding ninety days


class RequestError(Exception):
    pass


# ------------------------------------------------------------------ helpers
def _fernet() -> Fernet:
    key = settings().fernet_key
    if not key:
        key = base64.urlsafe_b64encode(hashlib.sha256(("fernet:" + settings().hash_salt).encode()).digest()).decode()
    return Fernet(key)


def _enc(obj) -> str:
    return _fernet().encrypt(json.dumps(obj).encode()).decode()


def _dec(s: str):
    return json.loads(_fernet().decrypt(s.encode()))


def _loc_hash(system: str, locator: dict) -> str:
    return canonical_hash([settings().hash_salt, system, locator])[:24]


def _set_step(r: ErasureRequest, step: str, state: str, detail: str = "") -> None:
    st = dict(r.step_states or {s: {"state": "pending"} for s in STEPS})
    st[step] = {"state": state, "detail": detail, "at": now().isoformat()}
    r.step_states = st


def get_request(rid: str) -> ErasureRequest:
    with session() as s:
        r = s.get(ErasureRequest, rid)
        if r is None:
            raise RequestError(f"unknown request {rid}")
        return r


def _save(r: ErasureRequest) -> None:
    with session() as s:
        s.merge(r)
        s.commit()


def _flush_llm_log(rid: str | None, start: int) -> None:
    with session() as s:
        for c in CALLS[start:]:
            s.add(LLMCall(request_id=rid, purpose=c.purpose, provider=c.provider, model=c.model, valid=c.valid,
                          latency_ms=c.latency_ms, tokens_in=c.tokens_in, tokens_out=c.tokens_out,
                          cost_usd=c.cost_usd, prompt=c.prompt if settings().test_mode else None))
        s.commit()


def send_mail(to: str, subject: str, body: str) -> bool:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = "privacy@chaicart.example", to, subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(settings().smtp_host, settings().smtp_port, timeout=5) as smtp:
            smtp.send_message(msg)
        return True
    except OSError:
        return False


# ------------------------------------------------------------------ 0. request + identity
def create_request(identifiers: dict[str, list[str]], trigger: str = "A_request", provider: str | None = None,
                   send_otp: bool = True) -> ErasureRequest:
    init_db()
    norm = {}
    for t, vals in identifiers.items():
        for v in vals:
            n = normalise(t, v)
            if n:
                norm.setdefault(t.upper(), []).append(n)
    if not norm:
        raise RequestError("no valid email or phone number supplied")
    provider = provider or settings().llm_provider
    rid = f"ER-{datetime.now():%Y%m%d}-{secrets.token_hex(3).upper()}"
    first_t, first_v = next(iter(norm.items()))
    r = ErasureRequest(id=rid, trigger=trigger, status="received", subject_ref=audit.subject_hash(first_t, first_v[0])[:16],
                       identifiers_enc=_enc(norm), identifier_types=sorted(norm), llm_provider=provider,
                       received_at=now(), due_at=now() + timedelta(days=RESPONSE_DAYS),
                       step_states={s: {"state": "pending"} for s in STEPS})
    # Identity check: the identifiers must belong to a ChaiCart account. The OTP goes to the
    # REGISTERED email on that account, never to an address typed into the request.
    account = _find_account(norm)
    if account is None:
        r.status, r.status_detail = "rejected", "No ChaiCart account matches these identifiers. Nothing was searched or deleted."
        _save(r)
        audit.append("request_rejected", {"reason": "unknown_identity", "subject_ref": r.subject_ref,
                                          "identifier_types": r.identifier_types}, rid)
        return r
    _save(r)
    audit.append("request_received", {"trigger": trigger, "subject_ref": r.subject_ref,
                                      "identifier_hashes": {t: [audit.subject_hash(t, v)[:16] for v in vs] for t, vs in norm.items()},
                                      "due_at": r.due_at.isoformat(), "legal_basis": "DPDP Act s.12(3); Rules r.14(3)"}, rid)
    if send_otp:
        issue_otp(rid, account["email"])
    return r


def _find_account(norm: dict) -> dict | None:
    import psycopg
    with psycopg.connect(settings().chaicart_pg_dsn) as c:
        for e in norm.get("EMAIL", []):
            row = c.execute("select id, email from users where lower(email)=%s", (e,)).fetchone()
            if row:
                return {"id": row[0], "email": row[1]}
        for p in norm.get("PHONE", []):
            row = c.execute("select id, email from users where right(regexp_replace(phone,'\\D','','g'),10)=%s", (p,)).fetchone()
            if row:
                return {"id": row[0], "email": row[1]}
    return None


def issue_otp(rid: str, email: str) -> str:
    otp = f"{secrets.randbelow(10**6):06d}"
    r = get_request(rid)
    r.otp_hash = hashlib.sha256((rid + otp).encode()).hexdigest()
    _save(r)
    sent = send_mail(email, "ChaiCart: confirm your data-erasure request",
                     f"Your one-time code is {otp}. (SIMULATED identity check: demo, Mailpit captures this email.)")
    audit.append("identity_otp_sent", {"channel": "registered_email", "delivered": sent, "simulated": True}, rid)
    return otp


def verify_identity(rid: str, otp: str | None = None, demo_bypass: bool = False) -> ErasureRequest:
    r = get_request(rid)
    if r.status == "rejected":
        raise RequestError(r.status_detail)
    ok = demo_bypass or (otp is not None and r.otp_hash == hashlib.sha256((rid + otp).encode()).hexdigest())
    if not ok:
        audit.append("identity_failed", {"reason": "bad_otp"}, rid)
        raise RequestError("one-time code does not match")
    r.identity_verified_at, r.status = now(), "identity_verified"
    _save(r)
    audit.append("identity_verified", {"method": "demo_bypass" if demo_bypass else "otp_registered_email"}, rid)
    return r


# ------------------------------------------------------------------ 1. discover
def field_classes(provider: str, refresh: bool = False) -> list[FieldClass]:
    """Schema classification is per-company, not per-request, so it's cached per provider."""
    cache = Path(settings().data_dir) / f"field_classes_{provider}.json"
    if cache.exists() and not refresh:
        return [FieldClass(**d) for d in json.loads(cache.read_text())]
    conns = registry()
    profiles = []
    for c in conns.values():
        try:
            profiles += c.profile()
        except ConnectorDown:
            continue
    # Evidence-driven choice: on our ablation Qwen 2.5 3B LOWERED field-level F1 (0.844 -> 0.822), so in
    # local mode the LLM is used only where it measurably helps (identifier ownership). Override: VERIDEL_LLM_FIELDS=on.
    mode = settings().llm_fields
    use_llm = mode == "on" or (mode == "auto" and provider == "claude")
    cls = classify_fields(profiles, LLM(provider) if use_llm else None)
    cache.write_text(json.dumps([c.to_dict() for c in cls], ensure_ascii=False, indent=1))
    return cls


def discover(rid: str) -> dict:
    r = get_request(rid)
    if r.identity_verified_at is None:
        raise RequestError("identity not verified")
    _set_step(r, "discover", "running")
    r.status = "discovering"
    _save(r)
    start = len(CALLS)
    t0 = time.time()
    ids = _dec(r.identifiers_enc)
    llm = LLM(r.llm_provider)
    res = SubjectDiscovery(registry(), field_classes(r.llm_provider), llm).run(ids)
    _flush_llm_log(rid, start)
    if res.errors:
        r.status, r.status_detail = "paused", "Systems unreachable during discovery: " + ", ".join(res.errors) + \
            ". The request is paused; resume when they're back. No partial evidence is produced."
        _set_step(r, "discover", "paused", r.status_detail)
        _save(r)
        audit.append("discovery_paused", {"unreachable": sorted(res.errors)}, rid)
        return res.to_dict()
    d = res.to_dict()
    for e in d["expansions"]:  # keep raw derived identifiers encrypted, show only hashes
        e["value_hash"] = audit.subject_hash(e["type"], e.pop("value"))[:16]
    d["identifiers"] = {t: len(v) for t, v in d["identifiers"].items()}
    d["near_misses"] = [{k: v for k, v in n.items() if k != "locator"} for n in d["near_misses"]]
    d["elapsed_s"] = round(time.time() - t0, 2)
    r.discovery = d
    r.identifiers_enc = _enc({"ids": res.identifiers, "user_ids": res.user_ids, "seed": ids})
    r.status = "discovered"
    systems = sorted({f.system for f in res.findings})
    _set_step(r, "discover", "done", f"{len(res.findings)} records in {len(systems)} systems")
    _save(r)
    audit.append("discovery_complete", {
        "records": len(res.findings), "systems": systems,
        "per_system": {s: sum(1 for f in res.findings if f.system == s) for s in systems},
        "record_hashes": [_loc_hash(f.system, f.locator) for f in res.findings],
        "expansions": [{"type": e["type"], "decided_by": e["decided_by"], "owner": e["owner"]} for e in d["expansions"]],
        "near_misses_not_linked": len(res.near_misses), "llm_provider": r.llm_provider}, rid)
    return d


def _findings(r: ErasureRequest) -> list[Finding]:
    return [Finding(**f) for f in r.discovery["findings"]]


# ------------------------------------------------------------------ 2. plan
def _store_plan(rid: str, draft: PlanDraft, report: dict, status: str, version: int) -> Plan:
    with session() as s:
        p = Plan(request_id=rid, version=version, status=status, drafted_by=draft.drafted_by, plan_json=draft.to_dict(),
                 validator_report=report)
        s.add(p)
        s.flush()
        for st in draft.steps:
            s.add(PlanStep(plan_id=p.id, ord=st.order, finding_id=st.finding_id, system=st.system,
                           container=st.container, locator=st.locator, action=st.action, fields=st.fields,
                           legal_basis=st.legal_basis, retain_until=st.retain_until, rationale=st.rationale,
                           idempotency_key=st.idempotency_key))
        s.commit()
        return p


def make_plan(rid: str, inject_bad_step: bool = False) -> Plan:
    r = get_request(rid)
    findings = _findings(r)
    conns = registry()
    _set_step(r, "plan", "running")
    _save(r)
    start = len(CALLS)
    llm = LLM(r.llm_provider)
    # Evidence-driven: Qwen 3B drafts changed no actions vs the policy, ordered steps worse, failed validation
    # 1 in 3 times and took 3-5 min on CPU. So in local mode the plan comes from the policy engine.
    mode = settings().llm_plan
    use_llm = llm.enabled and (mode == "on" or (mode == "auto" and r.llm_provider == "claude"))
    draft = llm_plan(findings, conns, llm) if use_llm else rules_plan(findings, conns)
    if inject_bad_step:  # failure-injection test: the LLM "targets another customer's record"
        draft.steps.append(Step("F999", "postgres", "users", {"table": "users", "pk": {"id": 4}}, "delete",
                                rationale="(injected) delete the other Kavya Reddy too"))
    _flush_llm_log(rid, start)
    report = validate(draft, findings, conns)
    with session() as s:
        version = (s.execute(select(func.max(Plan.version)).where(Plan.request_id == rid)).scalar() or 0) + 1
    if report["ok"]:
        plan = _store_plan(rid, draft, report, "draft", version)
    else:
        _store_plan(rid, draft, report, "rejected", version)
        audit.append("plan_rejected", {"drafted_by": draft.drafted_by, "errors": report["errors"][:20]}, rid)
        fallback = rules_plan(findings, conns)
        fallback.drafted_by = "rules (fallback: previous draft was rejected by the validator)"
        rep2 = validate(fallback, findings, conns)
        plan = _store_plan(rid, fallback, rep2, "draft" if rep2["ok"] else "rejected", version + 1)
    r = get_request(rid)
    r.status = "plan_ready"
    _set_step(r, "plan", "awaiting_approval", f"{len(plan.plan_json['steps'])} steps, drafted by {plan.drafted_by}")
    _save(r)
    audit.append("plan_drafted", {"plan_id": plan.id, "drafted_by": plan.drafted_by, "steps": len(plan.plan_json["steps"]),
                                  "validator_ok": plan.validator_report["ok"],
                                  "plan_hash": canonical_hash(plan.plan_json)}, rid)
    return plan


def latest_plan(rid: str) -> Plan | None:
    with session() as s:
        return s.execute(select(Plan).where(Plan.request_id == rid).order_by(Plan.version.desc()).limit(1)).scalar_one_or_none()


def approve_plan(rid: str, approver: str = "dpo@chaicart") -> Plan:
    with session() as s:
        p = s.execute(select(Plan).where(Plan.request_id == rid, Plan.status == "draft").order_by(Plan.version.desc())).scalars().first()
        if p is None:
            raise RequestError("no valid draft plan to approve")
        if not p.validator_report.get("ok"):
            raise RequestError("plan failed validation; it cannot be approved")
        p.status, p.approved_by, p.approved_at = "approved", approver, now()
        s.commit()
        pid, phash = p.id, canonical_hash(p.plan_json)
    r = get_request(rid)
    r.status = "plan_approved"
    _set_step(r, "plan", "done", f"approved by {approver}")
    _save(r)
    audit.append("plan_approved", {"plan_id": pid, "approver": approver, "plan_hash": phash}, rid)
    return p


# ------------------------------------------------------------------ 4. execute
def _approved_plan_id(rid: str) -> int:
    with session() as s:
        p = s.execute(select(Plan).where(Plan.request_id == rid, Plan.status == "approved").order_by(Plan.version.desc())).scalars().first()
        if p is None:
            raise RequestError("no approved plan")
        return p.id


def execute(rid: str, dry_run: bool = False, max_attempts: int = 4, base_delay: float = 0.5) -> dict:
    """Runs every pending step. Idempotent: re-running skips finished steps, and each connector
    action is itself idempotent, so a crash mid-step is safe to resume."""
    r = get_request(rid)
    pid = _approved_plan_id(rid)
    conns = registry()
    secrets_ = _dec(r.identifiers_enc)
    r.status = "executing" if not dry_run else r.status
    _set_step(r, "delete", "running", "dry run" if dry_run else "")
    _save(r)
    with session() as s:
        steps = s.execute(select(PlanStep).where(PlanStep.plan_id == pid).order_by(PlanStep.ord)).scalars().all()
    summary = {"done": 0, "retained": 0, "suppressed": 0, "failed_manual": 0, "skipped": 0, "dry_run": dry_run, "paused": False}
    for st in steps:
        if st.status in ("done", "retained", "suppressed", "failed_manual"):
            summary[st.status] = summary.get(st.status, 0) + 1
            continue
        if dry_run:
            summary["skipped"] += 1
            continue
        if st.action == "retain":
            _finish(st, "retained", {"detail": f"retained until {st.retain_until}", "legal_basis": st.legal_basis}, rid)
            summary["retained"] += 1
            continue
        if st.action == "suppress":
            with session() as s:
                for t, vals in secrets_["ids"].items():
                    for v in vals:
                        s.add(Suppression(identifier_hash=audit.subject_hash(t, v), source=f"backup:{st.locator['file']}",
                                          request_id=rid, expires_at=now() + timedelta(days=settings().backup_rotation_days)))
                s.commit()
            rc = conns["backup"].apply("suppress", st.locator)
            _finish(st, "suppressed", rc.to_dict() | {"expires_in_days": settings().backup_rotation_days}, rid)
            summary["suppressed"] += 1
            continue
        conn = conns[st.system]
        for attempt in range(1, max_attempts + 1):
            st.attempts += 1
            try:
                rc = conn.apply(st.action, st.locator, st.fields)
                _finish(st, "done", rc.to_dict(), rid)
                summary["done"] += 1
                break
            except TransientError as e:
                st.last_error = str(e)
                _save_step(st)
                audit.append("step_retry", {"step": st.ord, "system": st.system, "attempt": attempt,
                                            "error": str(e)[:120], "next_wait_s": base_delay * 2 ** (attempt - 1)}, rid)
                if attempt < max_attempts:
                    time.sleep(base_delay * 2 ** (attempt - 1))  # exponential backoff
            except ConnectorDown as e:
                st.status, st.last_error = "pending", str(e)
                _save_step(st)
                r = get_request(rid)
                r.status, r.status_detail = "paused", f"{st.system} is unreachable ({e}). Paused at step {st.ord}; resume to continue."
                _set_step(r, "delete", "paused", r.status_detail)
                _save(r)
                audit.append("execution_paused", {"step": st.ord, "system": st.system, "reason": "connector_down"}, rid)
                summary["paused"] = True
                return summary
            except PermanentError as e:
                st.last_error = str(e)
                break
        else:
            pass
        if st.status not in ("done",):
            st.status = "failed_manual"
            _save_step(st)
            audit.append("step_failed_manual", {"step": st.ord, "system": st.system, "attempts": st.attempts,
                                                "error": st.last_error[:120]}, rid)
            summary["failed_manual"] += 1
    r = get_request(rid)
    if not dry_run:
        r.status = "needs_manual_action" if summary["failed_manual"] else "executed"
        _set_step(r, "delete", "failed" if summary["failed_manual"] else "done",
                  f"{summary['done']} erased, {summary['retained']} retained, {summary['suppressed']} suppressed, "
                  f"{summary['failed_manual']} need manual action")
        _save(r)
    return summary


def _save_step(st: PlanStep) -> None:
    with session() as s:
        s.merge(st)
        s.commit()


def _finish(st: PlanStep, status: str, receipt: dict, rid: str) -> None:
    st.status, st.receipt = status, receipt
    st.receipt_hash = canonical_hash(receipt)
    _save_step(st)
    audit.append("step_" + status, {"step": st.ord, "system": st.system, "container": st.container, "action": st.action,
                                    "record_hash": _loc_hash(st.system, st.locator), "attempts": st.attempts,
                                    "receipt_hash": st.receipt_hash,
                                    "vendor_receipt_id": (receipt.get("vendor_receipt") or {}).get("receipt_id")}, rid)


def resume(rid: str) -> dict:
    r = get_request(rid)
    if r.discovery is None or r.status == "paused" and r.step_states.get("discover", {}).get("state") == "paused":
        return discover(rid)
    return execute(rid)


def retry_failed(rid: str) -> dict:
    """Operator retry for steps marked failed_manual (e.g. after the vendor recovers)."""
    pid = _approved_plan_id(rid)
    with session() as s:
        for st in s.execute(select(PlanStep).where(PlanStep.plan_id == pid, PlanStep.status == "failed_manual")).scalars():
            st.status = "pending"
        s.commit()
    return execute(rid)


# ------------------------------------------------------------------ 5. verify
def verify(rid: str) -> dict:
    """Full re-scan for every identifier (seed + accepted expansions). Anything still found is
    either expected (a retained record, or a suppressed backup) or a RESIDUAL, which blocks the green tick."""
    r = get_request(rid)
    _set_step(r, "verify", "running")
    r.status = "verifying"
    _save(r)
    sec = _dec(r.identifiers_enc)
    conns = registry()
    rescan = SubjectDiscovery(conns, field_classes("rules-only"), None).run(
        sec["ids"], user_ids=sec["user_ids"], expand=False, near_misses=False)
    pid = _approved_plan_id(rid)
    with session() as s:
        steps = s.execute(select(PlanStep).where(PlanStep.plan_id == pid)).scalars().all()
    expected = {}
    for st in steps:
        if st.action == "retain" and st.status == "retained":
            expected[st.system + ":" + json.dumps(st.locator, sort_keys=True, default=str)] = f"retained: {st.legal_basis[:90]}"
    failed_systems = {st.system for st in steps if st.status in ("failed_manual", "pending", "running")}
    per: dict[str, dict] = {}
    for sysname in sorted({st.system for st in steps} | set(conns) - {"backup"} | {"backup"}):
        per[sysname] = {"residual": [], "expected": [], "unreachable": sysname in rescan.errors}
    for f in rescan.findings:
        key = f.system + ":" + json.dumps(f.locator, sort_keys=True, default=str)
        item = {"container": f.container, "record_hash": _loc_hash(f.system, f.locator),
                "fields": sorted(f.pii_fields)[:6]}
        if f.system == "backup":
            per["backup"]["expected"].append(item | {"reason": "suppressed: expires with backup rotation"})
        elif key in expected:
            per[f.system]["expected"].append(item | {"reason": expected[key]})
        else:
            per.setdefault(f.system, {"residual": [], "expected": [], "unreachable": False})["residual"].append(item)
    with session() as s:
        for sysname, v in per.items():
            passed = not v["residual"] and not v["unreachable"] and sysname not in failed_systems
            v["passed"] = passed
            v["failed_steps"] = sysname in failed_systems
            s.add(Verification(request_id=rid, system=sysname, passed=passed, residual=v["residual"],
                               expected_remaining=v["expected"]))
        s.commit()
    all_ok = all(v["passed"] for v in per.values())
    r = get_request(rid)
    r.status = "verified" if all_ok else "incomplete"
    n_res = sum(len(v["residual"]) for v in per.values())
    r.status_detail = "" if all_ok else (f"{n_res} residual record(s) and/or failed steps in: " +
                                         ", ".join(k for k, v in per.items() if not v["passed"]))
    _set_step(r, "verify", "done" if all_ok else "failed", "0 residual" if all_ok else r.status_detail)
    _save(r)
    audit.append("verification_" + ("passed" if all_ok else "failed"), {
        "per_system": {k: {"passed": v["passed"], "residual": len(v["residual"]), "expected_remaining": len(v["expected"])}
                       for k, v in per.items()}}, rid)
    return {"passed": all_ok, "per_system": per}


# ------------------------------------------------------------------ 3/6. notify + evidence
def notify_completion(rid: str) -> None:
    r = get_request(rid)
    sec = _dec(r.identifiers_enc)
    emails = sec["seed"].get("EMAIL") or []
    account = _find_account(sec["seed"]) or {}
    to = account.get("email") or (emails[0] if emails else None)
    ok = bool(to) and send_mail(to, "ChaiCart: your personal data has been erased",
                                f"Request {rid} is complete. Records kept because the law requires it are listed in "
                                f"your evidence summary with their legal basis. (Demo: SIMULATED email.)")
    _set_step(r, "notify", "done" if ok else "failed", "confirmation sent to registered email" if ok else "mail failed")
    _save(r)
    audit.append("notice_sent", {"kind": "erasure_confirmation", "delivered": ok, "channel": "registered_email"}, rid)


def produce_evidence(rid: str) -> Path:
    from .evidence import render_pdf

    r = get_request(rid)
    if r.status not in ("verified", "incomplete"):
        raise RequestError(f"evidence needs a verification result first (status: {r.status})")
    _set_step(r, "evidence", "running")
    _save(r)
    path = render_pdf(rid)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    r = get_request(rid)
    r.evidence_sha256 = digest
    complete = r.status == "verified"
    r.status = "complete" if complete else "incomplete"
    if complete:
        r.closed_at = now()
        r.identifiers_enc = None  # purge raw identifiers: the request is closed
    _set_step(r, "evidence", "done", f"sha256 {digest[:12]}…")
    _save(r)
    audit.append("evidence_generated", {"pdf_sha256": digest, "complete": complete,
                                        "raw_identifiers_purged": complete}, rid)
    return path


def run_all(identifiers: dict, provider: str | None = None, auto_approve: bool = True, verbose=print) -> ErasureRequest:
    r = create_request(identifiers, provider=provider)
    verbose(f"[{r.id}] received ({r.status})")
    if r.status == "rejected":
        verbose(f"[{r.id}] REJECTED: {r.status_detail}")
        return r
    verify_identity(r.id, demo_bypass=True)
    d = discover(r.id)
    if get_request(r.id).status == "paused":
        verbose(f"[{r.id}] PAUSED: {get_request(r.id).status_detail}")
        return get_request(r.id)
    verbose(f"[{r.id}] discovered {len(d['findings'])} records in {len({f['system'] for f in d['findings']})} systems")
    p = make_plan(r.id)
    verbose(f"[{r.id}] plan: {len(p.plan_json['steps'])} steps by {p.drafted_by}; validator ok={p.validator_report['ok']}")
    if not auto_approve:
        return get_request(r.id)
    approve_plan(r.id, "cli-auto-approve")
    ex = execute(r.id)
    verbose(f"[{r.id}] executed: {ex}")
    if ex.get("paused"):
        return get_request(r.id)
    v = verify(r.id)
    verbose(f"[{r.id}] verify passed={v['passed']}")
    if v["passed"]:
        notify_completion(r.id)
    path = produce_evidence(r.id)
    verbose(f"[{r.id}] evidence: {path}")
    return get_request(r.id)
