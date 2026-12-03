"""End-to-end and failure-handling tests against the running demo stack (docker compose).

Each row of the failure table in the README has a test here. Skipped automatically if the
stack is not running. Re-seeds the demo data once per module (~20 s).
"""
import json
import re
from pathlib import Path

import httpx
import psycopg
import pytest

from veridel import audit, service
from veridel.connectors.base import ConnectorDown
from veridel.connectors.others import MongoConnector
from veridel.llm.gateway import LLM
from veridel.models import PlanStep, Suppression, init_db, session

HD = "http://localhost:58102"


def _stack_up() -> bool:
    try:
        httpx.get(f"{HD}/healthz", timeout=2)
        psycopg.connect("postgresql://veridel:veridel@localhost:55432/chaicart", connect_timeout=2).close()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _stack_up(), reason="demo stack not running")


@pytest.fixture(scope="module")
def manifest():
    import subprocess
    import sys
    subprocess.run([sys.executable, "-m", "demo.seed.generate"], check=True, capture_output=True)
    init_db()
    return json.loads(Path("demo/data/manifest.json").read_text())


_used: set[str] = {"u0001", "u0002", "u0003", "u0004", "u0005", "u0006", "u0007"}


def subject(manifest, needs: set[str]) -> dict:
    """An unused synthetic person who has data in all `needs` systems."""
    by = {}
    for l in manifest["locations"]:
        by.setdefault(l["owner"], set()).add(l["system"])
    for p in manifest["people"]:
        if p["key"] not in _used and needs <= by.get(p["key"], set()):
            _used.add(p["key"])
            return p
    pytest.skip(f"no unused subject with {needs}")


def ids(p):
    return {"EMAIL": [p["email"]], "PHONE": [p["phone"]]}


def run_to_plan(p, provider="rules-only"):
    r = service.create_request(ids(p), provider=provider, send_otp=False)
    service.verify_identity(r.id, demo_bypass=True)
    service.discover(r.id)
    service.make_plan(r.id)
    service.approve_plan(r.id, "pytest")
    return r.id


def steps(rid):
    pid = service._approved_plan_id(rid)
    with session() as s:
        return s.query(PlanStep).filter(PlanStep.plan_id == pid).order_by(PlanStep.ord).all()


def set_helpdesk(mode):
    httpx.post(f"{HD}/admin/config", json={"mode": mode}).raise_for_status()


# ------------------------------------------------------------------ ordinary cases
def test_ordinary_case_complete_and_independently_clean(manifest):
    from eval.completeness import score
    from eval.independent_check import check
    p = subject(manifest, {"postgres", "mongo", "crm"})
    r = service.run_all(ids(p), provider="rules-only", verbose=lambda *_: None)
    assert r.status == "complete"
    s = score(check([p["key"]]))[p["key"]]
    assert s["residual"] == 0, s["residual_locations"]


def test_rerun_is_idempotent(manifest):
    p = subject(manifest, {"postgres", "crm"})
    rid = run_to_plan(p)
    first = service.execute(rid)
    # Simulate a crash/re-run: mark every step pending again and execute the same plan twice more.
    for _ in range(2):
        with session() as s:
            for st in s.query(PlanStep).filter(PlanStep.plan_id == service._approved_plan_id(rid)):
                if st.status == "done":
                    st.status = "pending"
            s.commit()
        again = service.execute(rid)
        assert again["failed_manual"] == 0 and again["done"] == first["done"]
    details = [st.receipt["detail"] for st in steps(rid) if st.receipt and st.status == "done"]
    assert any("idempotent" in d or "already" in d or "not found" in d for d in details)
    assert service.verify(rid)["passed"]


# ------------------------------------------------------------------ failure table
def test_flaky_vendor_is_retried_with_backoff(manifest):
    set_helpdesk("first_n:2")
    p = subject(manifest, {"helpdesk"})
    rid = run_to_plan(p)
    service.execute(rid, base_delay=0.1)
    hd = [st for st in steps(rid) if st.system == "helpdesk"]
    assert hd and all(st.status == "done" for st in hd)
    assert max(st.attempts for st in hd) == 3
    retries = [e for e in audit.entries_for(rid) if e.event == "step_retry"]
    assert len(retries) >= 2


def test_vendor_down_becomes_failed_manual_and_blocks_green_tick(manifest):
    p = subject(manifest, {"helpdesk"})
    rid = run_to_plan(p)
    set_helpdesk("down")
    try:
        summary = service.execute(rid, max_attempts=3, base_delay=0.05)
        assert summary["failed_manual"] >= 1
        assert service.get_request(rid).status == "needs_manual_action"
        v = service.verify(rid)
        assert not v["passed"] and not v["per_system"]["helpdesk"]["passed"]
        service.produce_evidence(rid)
        assert service.get_request(rid).status == "incomplete"
    finally:
        set_helpdesk("off")
    service.retry_failed(rid)
    assert service.verify(rid)["passed"]


def test_db_down_pauses_and_resumes(manifest, monkeypatch):
    p = subject(manifest, {"mongo", "postgres"})
    rid = run_to_plan(p)
    real = MongoConnector.apply

    def down(self, *a, **k):
        raise ConnectorDown("mongo unreachable (simulated)")
    monkeypatch.setattr(MongoConnector, "apply", down)
    summary = service.execute(rid)
    assert summary["paused"] and service.get_request(rid).status == "paused"
    with pytest.raises(service.RequestError):
        service.produce_evidence(rid)  # never an evidence pack with gaps
    monkeypatch.setattr(MongoConnector, "apply", real)
    service.resume(rid)
    assert service.verify(rid)["passed"]


def test_discovery_with_system_down_is_paused(manifest, monkeypatch):
    p = subject(manifest, {"mongo"})
    monkeypatch.setattr(MongoConnector, "records", lambda self: (_ for _ in ()).throw(ConnectorDown("mongo down")))
    r = service.create_request(ids(p), send_otp=False)
    service.verify_identity(r.id, demo_bypass=True)
    service.discover(r.id)
    r = service.get_request(r.id)
    assert r.status == "paused" and "mongo" in r.status_detail


def test_invalid_llm_json_retries_once_then_needs_review(monkeypatch):
    schema = {"type": "object", "properties": {"x": {"type": "integer"}}, "required": ["x"], "additionalProperties": False}
    llm = LLM("ollama-local")
    replies = iter(["not json at all", '{"x": "nope"}'])
    monkeypatch.setattr(llm, "_ollama", lambda *a, **k: (next(replies), 10, 5))
    res = llm.json("test", "sys", "user", schema)
    assert not res.ok and res.needs_review and res.attempts == 2
    replies2 = iter(["{bad", '{"x": 3}'])
    monkeypatch.setattr(llm, "_ollama", lambda *a, **k: (next(replies2), 10, 5))
    res = llm.json("test", "sys", "user", schema)
    assert res.ok and res.data == {"x": 3} and res.attempts == 2


def test_plan_targeting_another_person_is_rejected(manifest):
    p = subject(manifest, {"postgres"})
    r = service.create_request(ids(p), send_otp=False)
    service.verify_identity(r.id, demo_bypass=True)
    service.discover(r.id)
    plan = service.make_plan(r.id, inject_bad_step=True)
    from veridel.models import Plan
    with session() as s:
        rejected = s.query(Plan).filter(Plan.request_id == r.id, Plan.status == "rejected").all()
    assert rejected and any("F999" in e for e in rejected[0].validator_report["errors"])
    assert plan.validator_report["ok"] and "fallback" in plan.drafted_by


def test_residual_after_delete_makes_request_incomplete(manifest):
    from pymongo import MongoClient
    p = subject(manifest, {"postgres"})
    rid = run_to_plan(p)
    service.execute(rid)
    # A nightly sync job re-creates a support ticket for the subject after deletion.
    MongoClient("mongodb://localhost:57017")["support"]["tickets"].insert_one(
        {"_id": "T-RESYNC", "customer_email": p["email"], "subject": "resync", "messages": []})
    v = service.verify(rid)
    assert not v["passed"] and v["per_system"]["mongo"]["residual"]
    service.produce_evidence(rid)
    assert service.get_request(rid).status == "incomplete"


def test_tampered_audit_row_is_detected_exactly(manifest):
    from sqlalchemy import text
    for i in range(3):
        audit.append("test_event", {"i": i})
    rep = audit.verify_chain()
    assert rep.ok
    target = rep.entries - 1
    with session() as s:
        orig = s.execute(text("select event from audit_log where seq=:s"), {"s": target}).scalar()
        s.execute(text("update audit_log set event='EDITED' where seq=:s"), {"s": target})
        s.commit()
    try:
        bad = audit.verify_chain()
        assert not bad.ok and bad.broken_at == target
    finally:
        with session() as s:
            s.execute(text("update audit_log set event=:e where seq=:s"), {"e": orig, "s": target})
            s.commit()
    assert audit.verify_chain().ok


def test_cli_tamper_then_verify_chain_names_the_row(manifest):
    """The exact commands shown in the demo video: `veridel tamper --seq N`, then `veridel verify-chain`."""
    from sqlalchemy import text
    from typer.testing import CliRunner
    from veridel.cli import app
    for i in range(2):
        audit.append("test_event", {"i": i})
    target = audit.verify_chain().entries
    with session() as s:
        orig = s.execute(text("select event from audit_log where seq=:s"), {"s": target}).scalar()
    run = CliRunner()
    try:
        r = run.invoke(app, ["tamper", "--seq", str(target)])
        assert r.exit_code == 0, r.output
        r = run.invoke(app, ["verify-chain"])
        assert r.exit_code == 1 and f"CHAIN BROKEN at entry #{target}" in r.output
    finally:
        with session() as s:
            s.execute(text("update audit_log set event=:e where seq=:s"), {"e": orig, "s": target})
            s.commit()
    assert run.invoke(app, ["verify-chain"]).exit_code == 0


def test_rewritten_history_is_caught_by_an_external_anchor(manifest):
    """An insider edits an old row AND recomputes every later hash: verify_chain passes, the PDF's anchor does not."""
    from sqlalchemy import text
    for i in range(3):
        audit.append("test_event", {"i": i})
    rep = audit.verify_chain()
    assert rep.ok
    anchor_seq, anchor_hash = rep.entries, rep.head          # what an evidence PDF printed
    audit.append("test_event", {"i": "after"})               # normal growth after the PDF was issued
    assert audit.check_anchor(anchor_seq, anchor_hash)[0]

    target = anchor_seq - 1
    with session() as s:
        orig = s.execute(text("select seq, event, prev_hash, hash from audit_log where seq >= :s order by seq"),
                         {"s": target}).all()
        prev = orig[0].prev_hash
        for seq, event, _, _ in orig:                         # rewrite + recompute the rest of the chain
            row = s.execute(audit.select(audit.AuditEntry).where(audit.AuditEntry.seq == seq)).scalar_one()
            ev = "EDITED" if seq == target else event
            h = audit.compute_hash(prev, audit._canonical(seq, row.ts, row.request_id, ev, row.payload))
            s.execute(text("update audit_log set event=:e, prev_hash=:p, hash=:h where seq=:s"),
                      {"e": ev, "p": prev, "h": h, "s": seq})
            prev = h
        s.commit()
    try:
        assert audit.verify_chain().ok                        # the chain alone can't see it
        ok, msg = audit.check_anchor(anchor_seq, anchor_hash)
        assert not ok and "rewritten" in msg
    finally:
        with session() as s:
            for seq, event, p, h in orig:
                s.execute(text("update audit_log set event=:e, prev_hash=:p, hash=:h where seq=:s"),
                          {"e": event, "p": p, "h": h, "s": seq})
            s.commit()
    assert audit.verify_chain().ok and audit.check_anchor(anchor_seq, anchor_hash)[0]


def test_worker_loop_survives_a_database_error(monkeypatch):
    """A demo reset drops the tables under a running worker; the loop must log it and keep serving, not die."""
    from veridel import worker
    calls = {"n": 0}

    def flaky_work_once():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError('relation "job" does not exist')
        return False
    monkeypatch.setattr(worker, "work_once", flaky_work_once)
    monkeypatch.setattr(worker, "check_retention", lambda: None)
    monkeypatch.setattr(worker.time, "sleep", lambda s: None)
    worker.loop(poll=0, max_iterations=3)
    assert calls["n"] == 3


def test_unknown_identity_is_rejected():
    r = service.create_request({"EMAIL": ["nobody.here@example.com"]}, send_otp=False)
    assert r.status == "rejected"
    with pytest.raises(service.RequestError):
        service.verify_identity(r.id, demo_bypass=True)


def test_retention_and_backup_handling(manifest):
    p = subject(manifest, {"postgres", "backup"})
    with psycopg.connect("postgresql://veridel:veridel@localhost:55432/chaicart") as c:
        has_inv = c.execute("select count(*) from invoices i join orders o on o.id=i.order_id where o.user_id=%s",
                            (p["id"],)).fetchone()[0]
    rid = run_to_plan(p)
    service.execute(rid)
    st = steps(rid)
    if has_inv:
        kept = [s for s in st if s.system == "postgres" and s.container == "invoices"]
        assert kept and all(s.action == "retain" and s.status == "retained" and "CGST" in s.legal_basis for s in kept)
    assert any(s.system == "backup" and s.status == "suppressed" for s in st)
    with session() as s:
        assert s.query(Suppression).filter(Suppression.request_id == rid).count() >= 1
    assert service.verify(rid)["passed"]


def test_audit_log_contains_no_raw_identifiers(manifest):
    from veridel.models import AuditEntry
    vals = [v for p in manifest["people"] for v in (p["email"], p["phone"], p.get("pan"), p.get("aadhaar")) if v]
    pat = re.compile("|".join(re.escape(v) for v in vals))
    with session() as s:
        blob = "\n".join(json.dumps(e.payload, ensure_ascii=False) for e in s.query(AuditEntry))
    assert not pat.search(blob)


def test_llm_prompts_never_contain_raw_values(manifest, monkeypatch):
    """Run discovery in LLM mode with a capturing fake provider and check every prompt sent."""
    from veridel.discovery import schema as schema_mod
    from veridel.connectors import registry
    from veridel.discovery.subject import SubjectDiscovery
    prompts = []

    def fake(self, system, user, sch, max_tokens):
        prompts.append(system + "\n" + user)
        props = sch["properties"]
        if "fields" in props:
            return json.dumps({"fields": []}), 1, 1
        if "decisions" in props:
            return json.dumps({"decisions": []}), 1, 1
        return json.dumps({"summary": "", "steps": []}), 1, 1
    monkeypatch.setattr(LLM, "_claude", fake)
    llm = LLM("claude")
    conns = registry()
    profiles = [pf for c in conns.values() for pf in c.profile()]
    classes = schema_mod.classify_fields(profiles, llm)
    kav = next(p for p in manifest["people"] if p["key"] == "u0003")
    SubjectDiscovery(conns, classes, llm).run(ids(kav))
    assert len(prompts) > 3
    blob = "\n".join(prompts)
    leaks = []
    for p in manifest["people"]:
        for k in ("email", "phone", "alt_phone", "upi", "pan", "aadhaar", "gstin", "dob", "line1"):
            v = p.get(k)
            if v and v in blob:
                leaks.append((p["key"], k))
        for part in [p["name"].split()[-1]] + (p.get("name_dev") or "").split():
            if len(part) > 3 and re.search(rf"(?<![\w]){re.escape(part)}(?![\w])", blob):
                leaks.append((p["key"], "name:" + part))
    assert not leaks, leaks[:10]


def test_trigger_b_notice_cancel_on_login_and_expiry(manifest):
    """Trigger B: inactive > 3 years -> notice; login cancels; an unanswered (accelerated) notice becomes a request."""
    import time
    from veridel import retention
    from veridel.models import Notice
    with session() as s:
        s.query(Notice).delete()
        s.commit()
    created = retention.scan(accelerate_seconds=1)
    users = sorted(n.user_id for n in created)
    assert users == [6, 7]                      # only the two deliberately inactive accounts
    assert all(n.accelerated for n in created)  # labelled as accelerated
    assert retention.on_login("meera.joshi@example.in")
    time.sleep(1.5)
    retention.process_expired()  # (a running dashboard worker may already have processed it: same outcome)
    with session() as s:
        st = {n.user_id: (n.status, n.request_id) for n in s.query(Notice)}
    assert st[6][0] == "cancelled" and st[7][0] == "expired" and st[7][1]
    r = service.get_request(st[7][1])
    assert r.trigger == "B_retention" and r.identity_verified_at is not None
