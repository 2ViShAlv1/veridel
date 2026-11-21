"""MOCK SaaS vendor (a Data Processor). Stands in for a CRM or a helpdesk. NOT a real integration.

Env:
  VENDOR_NAME   crm | helpdesk
  RESOURCE      URL collection name (contacts | tickets)
  STATE_FILE    where records persist (JSON)
  FLAKY_MODE    off | random:<p> | first_n:<n> | down
                first_n:2 -> the first 2 DELETE attempts per record fail (a 500, then a slow timeout)

Endpoints: GET /healthz · GET /{resource}?q= · GET /{resource}/{id} · DELETE /{resource}/{id}
           POST /admin/reset · POST /admin/config · GET /admin/stats
DELETE is idempotent: repeating it returns the original receipt with already_deleted=true.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

VENDOR = os.environ.get("VENDOR_NAME", "crm")
RESOURCE = os.environ.get("RESOURCE", "contacts")
STATE = Path(os.environ.get("STATE_FILE", f"/tmp/{VENDOR}.json"))
TIMEOUT_SLEEP = float(os.environ.get("TIMEOUT_SLEEP", "6"))

app = FastAPI(title=f"MOCK {VENDOR} (simulated vendor)")
_lock = threading.Lock()
_state: dict = {"records": {}, "tombstones": {}, "mode": os.environ.get("FLAKY_MODE", "off"),
                "attempts": {}, "stats": {"delete_calls": 0, "injected_failures": 0}}


def _load() -> None:
    if STATE.exists():
        _state.update(json.loads(STATE.read_text()))


def _save() -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(_state, ensure_ascii=False))


_load()


@app.get("/healthz")
def healthz():
    return {"ok": True, "vendor": VENDOR, "simulated": True}


@app.post("/admin/reset")
async def reset(req: Request):
    body = await req.json()
    with _lock:
        _state["records"] = {r["id"]: r for r in body.get("records", [])}
        _state["tombstones"], _state["attempts"] = {}, {}
        _state["stats"] = {"delete_calls": 0, "injected_failures": 0}
        if "mode" in body:
            _state["mode"] = body["mode"]
        _save()
    return {"ok": True, "count": len(_state["records"])}


@app.post("/admin/config")
async def config(req: Request):
    body = await req.json()
    with _lock:
        _state["mode"] = body.get("mode", _state["mode"])
        _state["attempts"] = {}
        _save()
    return {"mode": _state["mode"]}


@app.get("/admin/stats")
def stats():
    return {"mode": _state["mode"], **_state["stats"], "records": len(_state["records"])}


@app.get(f"/{RESOURCE}")
def search(q: str | None = None, limit: int = 1000):
    recs = list(_state["records"].values())
    if q:
        ql = q.lower()
        digits = "".join(c for c in q if c.isdigit())
        out = []
        for r in recs:
            blob = json.dumps(r, ensure_ascii=False).lower()
            if ql in blob or (len(digits) >= 8 and digits[-10:] in "".join(c for c in blob if c.isdigit())):
                out.append(r)
        recs = out
    return {"data": recs[:limit], "total": len(recs)}


@app.get(f"/{RESOURCE}/{{rid}}")
def get_one(rid: str):
    if rid not in _state["records"]:
        raise HTTPException(404, "not found")
    return _state["records"][rid]


def _receipt(rid: str) -> dict:
    ts = datetime.now(timezone.utc).isoformat()
    return {"receipt_id": f"{VENDOR}-rcpt-" + hashlib.sha256(f"{rid}{ts}".encode()).hexdigest()[:16],
            "vendor": VENDOR, "record_id": rid, "deleted_at": ts}


@app.delete(f"/{RESOURCE}/{{rid}}")
async def delete(rid: str):
    with _lock:
        _state["stats"]["delete_calls"] += 1
        mode = _state["mode"]
        n = _state["attempts"].get(rid, 0) + 1
        _state["attempts"][rid] = n
    fail = None
    if mode == "down":
        fail = "500"
    elif mode.startswith("random:") and random.random() < float(mode.split(":")[1]):
        fail = random.choice(["500", "timeout"])
    elif mode.startswith("first_n:") and n <= int(mode.split(":")[1]):
        fail = "500" if n % 2 else "timeout"
    if fail:
        with _lock:
            _state["stats"]["injected_failures"] += 1
            _save()
        if fail == "timeout":
            await asyncio.sleep(TIMEOUT_SLEEP)
            return JSONResponse({"error": "gateway timeout (simulated)"}, status_code=504)
        return JSONResponse({"error": "internal error (simulated)"}, status_code=500)
    with _lock:
        if rid in _state["tombstones"]:
            return {**_state["tombstones"][rid], "already_deleted": True}
        if rid not in _state["records"]:
            raise HTTPException(404, "not found")
        del _state["records"][rid]
        rc = _receipt(rid)
        _state["tombstones"][rid] = rc  # tombstone holds no personal data
        _save()
    return {**rc, "already_deleted": False}
