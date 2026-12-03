"""Postgres-backed job queue (SELECT ... FOR UPDATE SKIP LOCKED). No broker needed.
Durable: a job and each plan step live in the DB, so a crashed worker resumes where it stopped."""
from __future__ import annotations

import threading
import time
import traceback
from datetime import timedelta

from sqlalchemy import text

from . import service
from .models import Job, init_db, now, session


def enqueue(kind: str, request_id: str, **args) -> int:
    with session() as s:
        j = Job(kind=kind, request_id=request_id, args=args)
        s.add(j)
        s.commit()
        return j.id


def _claim() -> Job | None:
    with session() as s:
        row = s.execute(text("""
            update job set status='running', locked_at=now(), attempts=attempts+1
            where id = (select id from job where status='queued' and run_after <= now()
                        order by id for update skip locked limit 1)
            returning id""")).first()
        s.commit()
        return s.get(Job, row[0]) if row else None


def _run(job: Job) -> None:
    rid = job.request_id
    if job.kind == "discover":
        service.discover(rid)
        if service.get_request(rid).status == "discovered":
            service.make_plan(rid, inject_bad_step=job.args.get("inject_bad_step", False))
    elif job.kind == "plan":
        service.make_plan(rid, inject_bad_step=job.args.get("inject_bad_step", False))
    elif job.kind == "execute":
        summary = service.execute(rid, dry_run=job.args.get("dry_run", False))
        if not summary.get("paused") and not job.args.get("dry_run"):
            _finish_request(rid)
    elif job.kind == "resume":
        r = service.get_request(rid)
        if r.discovery is None:
            service.discover(rid)
            if service.get_request(rid).status == "discovered":
                service.make_plan(rid)
        else:
            summary = service.execute(rid)
            if not summary.get("paused"):
                _finish_request(rid)
    elif job.kind == "retry_failed":
        service.retry_failed(rid)
        _finish_request(rid)
    else:
        raise ValueError(f"unknown job kind {job.kind}")


def _finish_request(rid: str) -> None:
    v = service.verify(rid)
    if v["passed"]:
        service.notify_completion(rid)
    service.produce_evidence(rid)


def work_once() -> bool:
    job = _claim()
    if job is None:
        return False
    try:
        _run(job)
        status, err = "done", ""
    except Exception as e:  # noqa: BLE001 - recorded on the job, shown in the UI
        status, err = "failed", f"{type(e).__name__}: {e}\n{traceback.format_exc()[-800:]}"
        try:
            r = service.get_request(job.request_id)
            r.status_detail = f"{job.kind} failed: {type(e).__name__}: {e}"[:500]
            service._save(r)
        except Exception:  # noqa: BLE001
            pass
    with session() as s:
        j = s.get(Job, job.id)
        j.status, j.error = status, err
        s.commit()
    return True


def recover_stale(minutes: int = 10) -> None:
    """Jobs stuck in 'running' (worker crashed) go back to the queue."""
    with session() as s:
        s.execute(text("update job set status='queued' where status='running' and locked_at < :t"),
                  {"t": now() - timedelta(minutes=minutes)})
        s.commit()


def check_retention() -> None:
    from . import retention
    for rid in retention.process_expired():
        enqueue("discover", rid)


def loop(poll: float = 0.5, max_iterations: int | None = None) -> None:
    init_db()
    recover_stale()
    last_ret, n = 0.0, 0
    while max_iterations is None or n < max_iterations:
        n += 1
        if time.time() - last_ret > 5:
            last_ret = time.time()
            try:
                check_retention()
            except Exception:  # noqa: BLE001 - never kill the worker loop
                traceback.print_exc()
        try:
            worked = work_once()
        except Exception:  # noqa: BLE001 - e.g. tables dropped by a demo reset: log, back off, keep serving
            traceback.print_exc()
            worked = False
            time.sleep(max(poll, 2.0))
        if not worked:
            time.sleep(poll)


def start_thread() -> threading.Thread:
    t = threading.Thread(target=loop, daemon=True, name="veridel-worker")
    t.start()
    return t


if __name__ == "__main__":
    loop()
