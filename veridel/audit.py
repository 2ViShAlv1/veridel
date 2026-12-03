"""Tamper-evident, hash-chained audit log.

entry.hash = SHA-256( prev_hash || canonical_json({seq, ts, request_id, event, payload}) )

Raw personal data is NEVER written here. Identifiers appear only as salted hashes, and the
payload is checked for recognisable identifiers before it's written.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select, text

from .config import settings
from .discovery.recognisers import extract
from .models import AuditEntry, session

GENESIS = "0" * 64


class AuditPIIError(ValueError):
    pass


def subject_hash(kind: str, value: str) -> str:
    """Salted (keyed) hash of one identifier. The same value always gives the same hash, so
    suppression lists work. Without the salt, nobody can brute-force a phone number back out."""
    return hmac.new(settings().hash_salt.encode(), f"{kind.upper()}:{value}".encode(), hashlib.sha256).hexdigest()


def _canonical(seq: int, ts: str, request_id: str | None, event: str, payload: dict) -> str:
    return json.dumps({"seq": seq, "ts": ts, "request_id": request_id, "event": event, "payload": payload},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def compute_hash(prev_hash: str, canonical: str) -> str:
    return hashlib.sha256((prev_hash + canonical).encode()).hexdigest()


def append(event: str, payload: dict, request_id: str | None = None) -> AuditEntry:
    blob = json.dumps(payload, default=str, ensure_ascii=False)
    payload = json.loads(blob)  # JSON-native, so the hash re-computes identically after a DB round trip
    # Hex digests (record/receipt hashes) are allowed by design; a 64-char digest can contain a
    # 10-digit run that looks like a phone number, so blank them before scanning.
    scan = re.sub(r"(?<![0-9a-zA-Z])[0-9a-f]{12,}(?![0-9a-zA-Z])", "<hash>", blob)
    leaked = sorted({h.type for h in extract(scan) if h.type not in ("PINCODE",)})
    if leaked:
        raise AuditPIIError(f"refusing to write raw identifiers to the audit log: {leaked}")
    with session() as s:
        # Serialise writers so the chain can't fork (advisory lock in Postgres).
        s.execute(text("select pg_advisory_xact_lock(424242)"))
        last = s.execute(select(AuditEntry).order_by(AuditEntry.seq.desc()).limit(1)).scalar_one_or_none()
        seq = (last.seq + 1) if last else 1
        prev = last.hash if last else GENESIS
        ts = datetime.now(timezone.utc).isoformat()
        h = compute_hash(prev, _canonical(seq, ts, request_id, event, payload))
        e = AuditEntry(seq=seq, ts=ts, request_id=request_id, event=event, payload=payload, prev_hash=prev, hash=h)
        s.add(e)
        s.commit()
        return e


@dataclass
class ChainReport:
    ok: bool
    entries: int
    head: str
    broken_at: int | None = None
    reason: str = ""


def verify_chain() -> ChainReport:
    with session() as s:
        rows = s.execute(select(AuditEntry).order_by(AuditEntry.seq)).scalars().all()
    prev = GENESIS
    for i, e in enumerate(rows, start=1):
        if e.seq != i:
            return ChainReport(False, len(rows), prev, e.seq, f"sequence gap: expected {i}, found {e.seq}")
        if e.prev_hash != prev:
            return ChainReport(False, len(rows), prev, e.seq, "prev_hash does not match the previous entry")
        if compute_hash(prev, _canonical(e.seq, e.ts, e.request_id, e.event, e.payload)) != e.hash:
            return ChainReport(False, len(rows), prev, e.seq, "entry content was modified after it was written")
        prev = e.hash
    return ChainReport(True, len(rows), prev)


def check_anchor(seq: int, expected_hash: str) -> tuple[bool, str]:
    """Compare the chain with a head hash recorded OUTSIDE the database (e.g. printed in an earlier evidence PDF).

    verify_chain() alone can't catch someone with write access who rewrites history and recomputes every hash after
    it. An anchor can: the entry at `seq` must still carry exactly the hash the auditor kept.
    """
    rep = verify_chain()
    if not rep.ok:
        return False, f"chain broken at entry #{rep.broken_at}: {rep.reason}"
    with session() as s:
        e = s.execute(select(AuditEntry).where(AuditEntry.seq == seq)).scalar_one_or_none()
    if e is None:
        return False, f"entry #{seq} no longer exists (log truncated?)"
    if e.hash != expected_hash.strip().lower():
        return False, f"entry #{seq} hash differs from the anchor: history before it was rewritten"
    return True, f"entry #{seq} matches the anchor; {rep.entries - seq} entries appended since"


def head() -> str:
    with session() as s:
        last = s.execute(select(AuditEntry).order_by(AuditEntry.seq.desc()).limit(1)).scalar_one_or_none()
    return last.hash if last else GENESIS


def entries_for(request_id: str) -> list[AuditEntry]:
    with session() as s:
        return s.execute(select(AuditEntry).where(AuditEntry.request_id == request_id).order_by(AuditEntry.seq)).scalars().all()
