"""Veridel CLI.

  veridel init-db [--drop]
  veridel run --email a@example.in [--phone 98...] [--provider rules-only|ollama-local|claude] [--no-approve]
  veridel status ER-...
  veridel approve ER-... · execute ER-... [--dry-run] · resume ER-... · verify ER-... · evidence ER-...
  veridel verify-chain
  veridel tamper --seq N        (demo only: edits one audit row so verify-chain can catch it)
"""
from __future__ import annotations

import json

import typer

from . import audit, service
from .models import init_db as _init_db

app = typer.Typer(add_completion=False, no_args_is_help=True)


@app.command("init-db")
def init_db(drop: bool = False):
    _init_db(drop=drop)
    typer.echo("veridel DB ready" + (" (dropped and recreated)" if drop else ""))


@app.command()
def run(email: list[str] = typer.Option([], "--email"), phone: list[str] = typer.Option([], "--phone"),
        provider: str = typer.Option(None), no_approve: bool = False):
    ids = {k: v for k, v in {"EMAIL": email, "PHONE": phone}.items() if v}
    r = service.run_all(ids, provider=provider, auto_approve=not no_approve, verbose=typer.echo)
    typer.echo(f"{r.id}: {r.status} {r.status_detail}")


@app.command()
def status(rid: str):
    r = service.get_request(rid)
    typer.echo(json.dumps({"id": r.id, "status": r.status, "detail": r.status_detail, "steps": r.step_states}, indent=1, default=str))


@app.command()
def approve(rid: str, approver: str = "dpo@chaicart"):
    service.approve_plan(rid, approver)
    typer.echo("approved")


@app.command()
def execute(rid: str, dry_run: bool = False):
    typer.echo(service.execute(rid, dry_run=dry_run))


@app.command()
def resume(rid: str):
    typer.echo(service.resume(rid))


@app.command()
def verify(rid: str):
    v = service.verify(rid)
    typer.echo(json.dumps({k: {"passed": x["passed"], "residual": len(x["residual"])} for k, x in v["per_system"].items()}, indent=1))


@app.command()
def evidence(rid: str):
    typer.echo(service.produce_evidence(rid))


@app.command("verify-chain")
def verify_chain(anchor: list[str] = typer.Option([], "--anchor", help="SEQ:HASH from an evidence PDF (repeatable)")):
    rep = audit.verify_chain()
    if rep.ok:
        typer.secho(f"OK: {rep.entries} entries, head {rep.head}", fg="green")
    else:
        typer.secho(f"CHAIN BROKEN at entry #{rep.broken_at}: {rep.reason}", fg="red")
        raise typer.Exit(1)
    failed = False
    for a in anchor:
        seq, _, h = a.partition(":")
        if not seq.strip().isdigit() or not h.strip():
            typer.secho(f"bad anchor {a!r}: expected SEQ:HASH, as printed in the evidence PDF", fg="red")
            raise typer.Exit(2)
        ok, msg = audit.check_anchor(int(seq), h)
        typer.secho(("ANCHOR OK: " if ok else "ANCHOR MISMATCH: ") + msg, fg="green" if ok else "red")
        failed |= not ok
    if failed:
        raise typer.Exit(1)


@app.command()
def tamper(seq: int = typer.Option(..., "--seq", help="audit_log row to edit"), field: str = "event",
           value: str = "step_done_EDITED"):
    """DEMO ONLY: simulate an insider editing one audit row directly in the database."""
    from sqlalchemy import text
    from .models import session
    with session() as s:
        if field == "payload":
            s.execute(text("update audit_log set payload = jsonb_set(payload::jsonb, '{tampered}', 'true')::json where seq=:s"), {"s": seq})
        else:
            s.execute(text(f"update audit_log set {field} = :v where seq = :s"), {"v": value, "s": seq})
        s.commit()
    typer.echo(f"edited audit_log row {seq} ({field})")


if __name__ == "__main__":
    app()
