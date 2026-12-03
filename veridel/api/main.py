"""Veridel API + dashboard (FastAPI + Jinja). Main flow: new request -> proof PDF."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select

from .. import audit, service, worker
from ..config import settings
from ..models import AuditEntry, ErasureRequest, Job, Plan, PlanStep, Verification, init_db, now, session

WEB = Path(__file__).resolve().parent.parent / "web"
templates = Jinja2Templates(directory=WEB / "templates")
_IST = __import__("datetime").timezone(__import__("datetime").timedelta(hours=5, minutes=30))
templates.env.filters["ist"] = lambda dt, fmt="%d %b %H:%M": dt.astimezone(_IST).strftime(fmt) + " IST" if dt else "—"
RUNNING = {"discovering", "executing", "verifying"}
# Public hosted demo (e.g. a Hugging Face Space): rules-only, a reset button, Mailpit proxied under /mailbox/.
HOSTED = os.environ.get("VERIDEL_HOSTED_DEMO", "0") == "1"
MAILPIT_INTERNAL = os.environ.get("MAILPIT_INTERNAL_URL", "")
_reset_lock = threading.Lock()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if os.environ.get("VERIDEL_INLINE_WORKER", "1") == "1":
        worker.start_thread()
    yield


app = FastAPI(title="Veridel", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=WEB / "static"), name="static")


def ctx(request: Request, **kw) -> dict:
    s = settings()
    return {"request": request, "mailpit_url": os.environ.get("MAILPIT_PUBLIC_URL", "http://localhost:58025"),
            "claude_available": bool(os.environ.get("ANTHROPIC_API_KEY")), "default_provider": s.llm_provider,
            "hosted_demo": HOSTED, "reset_state": request.query_params.get("reset", ""), **kw}


def _detail(rid: str) -> dict:
    with session() as s:
        r = s.get(ErasureRequest, rid)
        if r is None:
            raise HTTPException(404, "unknown request")
        plans = s.execute(select(Plan).where(Plan.request_id == rid).order_by(Plan.version)).scalars().all()
        active = next((p for p in reversed(plans) if p.status in ("approved", "draft")), None)
        steps = s.execute(select(PlanStep).where(PlanStep.plan_id == active.id).order_by(PlanStep.ord)).scalars().all() if active else []
        ver = s.execute(select(Verification).where(Verification.request_id == rid).order_by(Verification.id.desc())).scalars().all()
        jobs = s.execute(select(Job).where(Job.request_id == rid).order_by(Job.id.desc())).scalars().all()
    latest_ver: dict[str, Verification] = {}
    for v in ver:
        latest_ver.setdefault(v.system, v)
    events = audit.entries_for(rid)
    busy = any(j.status in ("queued", "running") for j in jobs) or r.status in RUNNING
    d = r.discovery or {}
    findings = d.get("findings", [])
    per_system: dict[str, int] = {}
    for f in findings:
        per_system[f["system"]] = per_system.get(f["system"], 0) + 1
    return {"r": r, "plans": plans, "active": active, "steps": steps, "ver": dict(sorted(latest_ver.items())),
            "events": events, "busy": busy, "d": d, "findings": findings, "per_system": per_system,
            "rejected": [p for p in plans if p.status == "rejected"],
            "job_error": next((j.error for j in jobs if j.status == "failed"), ""),
            "days_left": (r.due_at - now()).days if r.due_at else None}


# ------------------------------------------------------------------ pages
@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    init_db()
    with session() as s:
        reqs = s.execute(select(ErasureRequest).order_by(ErasureRequest.received_at.desc()).limit(50)).scalars().all()
    return templates.TemplateResponse(request, "index.html", ctx(request, reqs=reqs, now=now()))


@app.post("/requests")
def new_request(email: str = Form(""), phone: str = Form(""), provider: str = Form("rules-only")):
    ids = {k: [v.strip()] for k, v in {"EMAIL": email, "PHONE": phone}.items() if v.strip()}
    try:
        r = service.create_request(ids, provider=provider)
    except service.RequestError as e:
        raise HTTPException(400, str(e)) from e
    return RedirectResponse(f"/requests/{r.id}", status_code=303)


@app.get("/requests/{rid}", response_class=HTMLResponse)
def request_page(request: Request, rid: str):
    return templates.TemplateResponse(request, "request.html", ctx(request, **_detail(rid)))


@app.get("/requests/{rid}/partial", response_class=HTMLResponse)
def request_partial(request: Request, rid: str):
    return templates.TemplateResponse(request, "_request_body.html", ctx(request, **_detail(rid)))


@app.post("/requests/{rid}/verify-identity")
def verify_identity(rid: str, otp: str = Form(""), demo: str = Form("")):
    try:
        service.verify_identity(rid, otp=otp.strip() or None, demo_bypass=demo == "1")
    except service.RequestError as e:
        return RedirectResponse(f"/requests/{rid}?error={e}", status_code=303)
    worker.enqueue("discover", rid)
    return RedirectResponse(f"/requests/{rid}", status_code=303)


@app.post("/requests/{rid}/approve")
def approve(rid: str, dry_run: str = Form("")):
    if dry_run == "1":
        worker.enqueue("execute", rid, dry_run=True)
        return RedirectResponse(f"/requests/{rid}", status_code=303)
    try:
        service.approve_plan(rid, "dpo@chaicart (dashboard)")
    except service.RequestError as e:
        raise HTTPException(400, str(e)) from e
    worker.enqueue("execute", rid)
    return RedirectResponse(f"/requests/{rid}", status_code=303)


@app.post("/requests/{rid}/replan")
def replan(rid: str, inject_bad_step: str = Form("")):
    worker.enqueue("plan", rid, inject_bad_step=inject_bad_step == "1")
    return RedirectResponse(f"/requests/{rid}", status_code=303)


@app.post("/requests/{rid}/resume")
def resume(rid: str):
    worker.enqueue("resume", rid)
    return RedirectResponse(f"/requests/{rid}", status_code=303)


@app.post("/requests/{rid}/retry-failed")
def retry_failed(rid: str):
    worker.enqueue("retry_failed", rid)
    return RedirectResponse(f"/requests/{rid}", status_code=303)


@app.get("/requests/{rid}/evidence.pdf")
def evidence(rid: str):
    p = Path(settings().data_dir) / "evidence" / f"{rid}.pdf"
    if not p.exists():
        raise HTTPException(404, "evidence not produced yet")
    return FileResponse(p, media_type="application/pdf", filename=f"veridel-evidence-{rid}.pdf")


@app.get("/audit", response_class=HTMLResponse)
def audit_page(request: Request):
    with session() as s:
        rows = s.execute(select(AuditEntry).order_by(AuditEntry.seq.desc()).limit(300)).scalars().all()
    return templates.TemplateResponse(request, "audit.html", ctx(request, rows=rows, chain=audit.verify_chain()))


@app.get("/retention", response_class=HTMLResponse)
def retention_page(request: Request):
    from ..models import Notice
    with session() as s:
        notices = s.execute(select(Notice).order_by(Notice.id.desc()).limit(50)).scalars().all()
    return templates.TemplateResponse(request, "retention.html", ctx(request, notices=notices, now=now()))


@app.post("/retention/scan")
def retention_scan(accelerate: str = Form("60")):
    from .. import retention
    secs = int(accelerate) if accelerate.strip() else None
    retention.scan(accelerate_seconds=secs)
    return RedirectResponse("/retention", status_code=303)


@app.post("/retention/login")
def retention_login(email: str = Form(...)):
    from .. import retention
    retention.on_login(email)
    return RedirectResponse("/retention", status_code=303)


@app.post("/api/hooks/login")
def api_login_hook(body: dict):
    from .. import retention
    return {"cancelled": retention.on_login(body["email"])}


# ------------------------------------------------------------------ JSON API
@app.post("/api/requests")
def api_create(body: dict):
    ids = {k.upper(): v if isinstance(v, list) else [v] for k, v in body.get("identifiers", {}).items()}
    r = service.create_request(ids, provider=body.get("provider"))
    return {"id": r.id, "status": r.status, "detail": r.status_detail, "due_at": r.due_at}


@app.get("/api/requests/{rid}")
def api_get(rid: str):
    d = _detail(rid)
    r = d["r"]
    return {"id": r.id, "status": r.status, "detail": r.status_detail, "steps": r.step_states,
            "records": len(d["findings"]), "per_system": d["per_system"],
            "plan": [{"ord": s.ord, "system": s.system, "container": s.container, "action": s.action, "status": s.status,
                      "attempts": s.attempts} for s in d["steps"]],
            "verification": {k: {"passed": v.passed, "residual": len(v.residual)} for k, v in d["ver"].items()}}


@app.get("/api/audit/verify")
def api_verify_chain():
    rep = audit.verify_chain()
    return JSONResponse(rep.__dict__, status_code=200 if rep.ok else 409)


# ------------------------------------------------------------------ hosted demo only
@app.post("/demo/reset")
def demo_reset():
    """Fresh synthetic ChaiCart + empty Veridel state, so every visitor of the public demo starts clean."""
    if not HOSTED:
        raise HTTPException(404)
    if not _reset_lock.acquire(blocking=False):
        return RedirectResponse("/?reset=busy", status_code=303)
    try:
        import httpx
        init_db(drop=True)
        subprocess.run([sys.executable, "-m", "demo.seed.generate"], check=True, timeout=300)
        httpx.post(f"{settings().helpdesk_url}/admin/config", json={"mode": "first_n:2"}, timeout=5)
        if MAILPIT_INTERNAL:
            httpx.delete(f"{MAILPIT_INTERNAL}/mailbox/api/v1/messages", timeout=5)
    finally:
        _reset_lock.release()
    return RedirectResponse("/?reset=done", status_code=303)


@app.get("/mailbox")
def mailbox_root():
    if not MAILPIT_INTERNAL:
        raise HTTPException(404)
    return RedirectResponse("/mailbox/", status_code=307)


@app.api_route("/mailbox/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def mailbox(path: str, request: Request):
    """The demo's simulated inbox (Mailpit runs with --webroot /mailbox/), served through the app's single port."""
    if not MAILPIT_INTERNAL:
        raise HTTPException(404)
    import httpx
    fwd = {k: v for k, v in request.headers.items() if k.lower() in ("content-type", "accept")}
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.request(request.method, f"{MAILPIT_INTERNAL}/mailbox/{path}", params=request.query_params,
                            content=await request.body(), headers=fwd)
    keep = {k: v for k, v in r.headers.items() if k.lower() in ("content-type", "cache-control", "location")}
    return Response(r.content, status_code=r.status_code, headers=keep)


@app.get("/healthz")
def healthz():
    return {"ok": True}
