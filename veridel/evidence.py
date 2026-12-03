"""Evidence pack PDF (WeasyPrint). Contains no raw personal data: identifiers and record
locations appear only as salted hashes."""
from __future__ import annotations

import html
from pathlib import Path

from sqlalchemy import func, select

from . import audit
from .config import settings
from .models import LLMCall, Plan, PlanStep, Verification, session
from .service import get_request

CSS = """
@page { size: A4; margin: 16mm 14mm 18mm; @bottom-center { content: "Veridel evidence pack · page " counter(page) " of " counter(pages); font-size: 8pt; color: #667; } }
body { font-family: 'DejaVu Sans', sans-serif; font-size: 9pt; color: #1b2330; }
h1 { font-size: 18pt; margin: 0 0 2mm; } h2 { font-size: 11.5pt; margin: 6mm 0 2mm; border-bottom: 1px solid #ccd3de; padding-bottom: 1mm; }
.banner { background: #fff4d6; border: 1px solid #e8c766; padding: 2mm 3mm; margin-bottom: 4mm; font-size: 8.5pt; }
.ok { color: #0a7a3d; font-weight: bold; } .bad { color: #b3261e; font-weight: bold; } .muted { color: #667; }
table { border-collapse: collapse; width: 100%; margin: 1mm 0 2mm; } th, td { border: 1px solid #d5dbe5; padding: 1.2mm 1.6mm; text-align: left; vertical-align: top; }
th { background: #eef2f7; font-weight: bold; } td.mono, .mono { font-family: 'DejaVu Sans Mono', monospace; font-size: 7.5pt; word-break: break-all; }
.kv td:first-child { width: 42mm; background: #f6f8fb; font-weight: bold; }
.badge { display: inline-block; padding: 0.3mm 1.6mm; border-radius: 2mm; font-size: 7.5pt; background: #e8edf5; }
"""


def e(x) -> str:
    return html.escape(str(x if x is not None else "—"))


def render_pdf(rid: str) -> Path:
    from weasyprint import HTML

    r = get_request(rid)
    with session() as s:
        plan = s.execute(select(Plan).where(Plan.request_id == rid, Plan.status == "approved")
                         .order_by(Plan.version.desc())).scalars().first()
        steps = s.execute(select(PlanStep).where(PlanStep.plan_id == plan.id).order_by(PlanStep.ord)).scalars().all() if plan else []
        ver = s.execute(select(Verification).where(Verification.request_id == rid).order_by(Verification.id.desc())).scalars().all()
        rejected = s.execute(select(Plan).where(Plan.request_id == rid, Plan.status == "rejected")).scalars().all()
        llm = s.execute(select(LLMCall.purpose, LLMCall.provider, LLMCall.model, func.count(), func.sum(LLMCall.latency_ms),
                               func.sum(LLMCall.cost_usd)).where(LLMCall.request_id == rid)
                        .group_by(LLMCall.purpose, LLMCall.provider, LLMCall.model)).all()
    latest: dict[str, Verification] = {}
    for v in ver:
        latest.setdefault(v.system, v)
    chain = audit.verify_chain()
    entries = audit.entries_for(rid)
    d = r.discovery or {}
    complete = r.status in ("verified", "complete")
    findings = d.get("findings", [])
    systems = sorted({f["system"] for f in findings})

    rows_find = "".join(
        f"<tr><td>{e(s)}</td><td>{sum(1 for f in findings if f['system'] == s)}</td>"
        f"<td>{e(', '.join(sorted({f['container'] for f in findings if f['system'] == s}))[:120])}</td></tr>" for s in systems)
    rows_exp = "".join(
        f"<tr><td>{e(x['type'])}</td><td class='mono'>{e(x['value_hash'])}</td><td>{e(x['decided_by'])}</td>"
        f"<td>{e(x['owner'])}</td><td>{e(x['rationale'][:140])}</td></tr>" for x in d.get("expansions", []))
    rows_steps = "".join(
        f"<tr><td>{st.ord}</td><td>{e(st.system)}</td><td>{e(st.container)}</td><td><span class='badge'>{e(st.action)}</span></td>"
        f"<td class='{'ok' if st.status in ('done', 'retained', 'suppressed') else 'bad'}'>{e(st.status)}</td><td>{st.attempts}</td>"
        f"<td class='mono'>{e((st.receipt_hash or '')[:16])}</td>"
        f"<td class='mono'>{e(((st.receipt or {}).get('vendor_receipt') or {}).get('receipt_id', ''))}</td></tr>" for st in steps)
    rows_ver = "".join(
        f"<tr><td>{e(sn)}</td><td class='{'ok' if v.passed else 'bad'}'>{'PASS' if v.passed else 'FAIL'}</td>"
        f"<td>{len(v.residual)}</td><td>{len(v.expected_remaining)}</td>"
        f"<td>{e('; '.join(sorted({x.get('reason', '')[:60] for x in v.expected_remaining})))}</td></tr>"
        for sn, v in sorted(latest.items()))
    rows_ret = "".join(
        f"<tr><td>{e(st.system)}/{e(st.container)}</td><td>{e(st.retain_until)}</td><td>{e(st.legal_basis)}</td></tr>"
        for st in steps if st.action == "retain")
    rows_llm = "".join(f"<tr><td>{e(p)}</td><td>{e(pr)}</td><td>{e(m)}</td><td>{n}</td><td>{(ms or 0) / 1000:.1f}s</td>"
                       f"<td>${(c or 0):.4f}</td></tr>" for p, pr, m, n, ms, c in llm) or \
        "<tr><td colspan=6>No LLM calls (rules-only mode).</td></tr>"
    rows_audit = "".join(f"<tr><td>{x.seq}</td><td>{e(x.ts[:19])}</td><td>{e(x.event)}</td><td class='mono'>{e(x.hash[:20])}…</td></tr>"
                         for x in entries)
    rej = "".join(f"<li>Plan v{p.version} by {e(p.drafted_by)} was <b>rejected</b> by the validator: "
                  f"{e('; '.join(p.validator_report.get('errors', [])[:3]))}</li>" for p in rejected)

    doc = f"""<html><head><meta charset='utf-8'><style>{CSS}</style></head><body>
<div class='banner'><b>SYNTHETIC DEMO.</b> ChaiCart is a fictional company and every record is synthetic. Vendors are mocks.
This document is produced by Veridel and is <b>not legal advice</b>.</div>
<h1>Erasure evidence pack</h1>
<div class='muted'>Request {e(r.id)} · generated for auditors · contains no raw personal data</div>
<h2>1. Request</h2>
<table class='kv'>
<tr><td>Status</td><td class='{'ok' if complete else 'bad'}'>{'COMPLETE: verified, 0 residual' if complete else 'INCOMPLETE: ' + e(r.status_detail)}</td></tr>
<tr><td>Trigger</td><td>{'A: Data Principal erasure request (DPDP Act s.12(3))' if r.trigger == 'A_request' else 'B: retention / purpose served (s.8(7)–(8))'}</td></tr>
<tr><td>Subject reference</td><td class='mono'>{e(r.subject_ref)} (salted hash)</td></tr>
<tr><td>Identifier types supplied</td><td>{e(', '.join(r.identifier_types))}</td></tr>
<tr><td>Received</td><td>{e(r.received_at)}</td></tr>
<tr><td>Response due (r.14(3), 90 days)</td><td>{e(r.due_at)}</td></tr>
<tr><td>Identity verified</td><td>{e(r.identity_verified_at)} (one-time code to the registered email; simulated in demo)</td></tr>
<tr><td>Closed</td><td>{'on generation of this pack; raw identifiers purged' if complete else 'open'}</td></tr>
<tr><td>AI provider</td><td>{e(r.llm_provider)}</td></tr>
</table>
<h2>2. Discovery</h2>
<p>{len(findings)} records found in {len(systems)} systems. Name-only matches not linked (left untouched): {len(d.get('near_misses', []))}.</p>
<table><tr><th>System</th><th>Records</th><th>Containers</th></tr>{rows_find}</table>
<p><b>Identity expansion</b> (identifiers discovered inside the subject's own records):</p>
<table><tr><th>Type</th><th>Hash</th><th>Decided by</th><th>Owner</th><th>Rationale</th></tr>{rows_exp or '<tr><td colspan=5>None</td></tr>'}</table>
<h2>3. Plan</h2>
<p>Approved plan v{e(plan.version if plan else '—')}, drafted by {e(plan.drafted_by if plan else '—')}, approved by
{e(plan.approved_by if plan else '—')} at {e(plan.approved_at if plan else '—')}. Validator: {'passed' if plan and plan.validator_report.get('ok') else 'n/a'}.</p>
<ul>{rej}</ul>
<h2>4. Execution</h2>
<table><tr><th>#</th><th>System</th><th>Container</th><th>Action</th><th>Status</th><th>Attempts</th><th>Receipt hash</th><th>Vendor receipt</th></tr>{rows_steps}</table>
<h2>5. Verification (independent re-scan of every system)</h2>
<table><tr><th>System</th><th>Result</th><th>Residual</th><th>Expected remaining</th><th>Why kept</th></tr>{rows_ver}</table>
<h2>6. Retained with legal basis</h2>
<table><tr><th>Where</th><th>Until</th><th>Legal basis</th></tr>{rows_ret or '<tr><td colspan=3>Nothing retained.</td></tr>'}</table>
<p>Backups: the subject's salted identifier hashes were added to the suppression list. They expire with backup rotation
({settings().backup_rotation_days} days) and are re-applied automatically if a backup is restored.</p>
<h2>7. AI usage</h2>
<table><tr><th>Purpose</th><th>Provider</th><th>Model</th><th>Calls</th><th>Time</th><th>Cost</th></tr>{rows_llm}</table>
<p class='muted'>The LLM only ever received schema metadata and masked samples, never raw values. Every response is
schema-validated, and every plan is checked by a rule validator before a human approves it.</p>
<h2>8. Tamper-evident audit trail</h2>
<table class='kv'><tr><td>Chain verification</td><td class='{'ok' if chain.ok else 'bad'}'>{'INTACT' if chain.ok else 'BROKEN at entry ' + str(chain.broken_at) + ': ' + e(chain.reason)}</td></tr>
<tr><td>Chain head (SHA-256)</td><td class='mono'>{e(chain.head)}</td></tr><tr><td>Entries (all requests)</td><td>{chain.entries}</td></tr>
<tr><td>Anchor (keep this PDF)</td><td class='mono'>{chain.entries}:{e(chain.head)}</td></tr></table>
<p class='muted'>The chain proves no single row was edited. To also prove history was not rewritten as a whole, an auditor
holding this PDF runs <span class='mono'>veridel verify-chain --anchor {chain.entries}:&lt;hash above&gt;</span> at any later date.</p>
<table><tr><th>Seq</th><th>Time (UTC)</th><th>Event</th><th>Entry hash</th></tr>{rows_audit}</table>
<h2>Legal basis</h2>
<p>DPDP Act 2023 s.8(7) (erase when consent is withdrawn or the purpose is served; cause Data Processors to erase), s.12(3)
(right to erasure; retention allowed where necessary for compliance with law); DPDP Rules 2025 r.14(3) (respond within 90 days),
r.8(3) (one-year retention of processing logs). Citations and caveats: docs/LEGAL_BASIS.md. <b>Not legal advice.</b></p>
</body></html>"""
    out = Path(settings().data_dir) / "evidence" / f"{rid}.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    HTML(string=doc).write_pdf(out)
    return out
