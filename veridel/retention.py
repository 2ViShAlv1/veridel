"""Trigger B: retention / inactivity erasure (DPDP Act s.8(7)(a), s.8(8)).

Policy: an account with no login for INACTIVITY_DAYS is treated as "purpose no longer served".
Before erasure, the user gets a notice and a window to log in. For Third Schedule platforms
(e-commerce with >= 2 crore users, etc.) DPDP Rules r.8(2) make a 48-hour notice MANDATORY. ChaiCart
is far below that threshold, so here the notice is a BEST-PRACTICE setting (mode='best_practice').

In the demo the 48-hour window can be ACCELERATED (e.g. 60 seconds). Accelerated notices are
flagged in the database, the UI and the evidence pack.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import psycopg
from sqlalchemy import select

from . import audit, service
from .config import settings
from .models import Notice, now, session

INACTIVITY_DAYS = 3 * 365
NOTICE_HOURS = 48
MODE = "best_practice"  # 'mandatory' for Third Schedule fiduciaries (r.8(1)-(2))


def scan(accelerate_seconds: int | None = None) -> list[Notice]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=INACTIVITY_DAYS)
    created = []
    with psycopg.connect(settings().chaicart_pg_dsn) as c:
        rows = c.execute("select id, email, phone from users where last_login_at < %s order by id", (cutoff,)).fetchall()
    for uid, email, phone in rows:
        ref = audit.subject_hash("EMAIL", email.lower())[:16]
        with session() as s:
            if s.execute(select(Notice).where(Notice.subject_ref == ref, Notice.status == "open")).scalar_one_or_none():
                continue
            window = timedelta(seconds=accelerate_seconds) if accelerate_seconds else timedelta(hours=NOTICE_HOURS)
            n = Notice(subject_ref=ref, user_id=uid, email_enc=service._enc({"EMAIL": [email.lower()], "PHONE": [phone]}),
                       kind="pre_erasure_48h", mode=MODE, sent_at=now(), window_ends_at=now() + window,
                       accelerated=bool(accelerate_seconds), status="open")
            s.add(n)
            s.commit()
            created.append(n)
        delivered = service.send_mail(email, "ChaiCart: your account will be erased in 48 hours",
                                      "You haven't used ChaiCart for over 3 years. Unless you log in or contact us within "
                                      "48 hours, we'll erase your personal data (DPDP Act s.8(7)). "
                                      + ("[DEMO: window ACCELERATED]" if accelerate_seconds else ""))
        audit.append("retention_notice_sent", {"subject_ref": ref, "mode": MODE, "window_hours": NOTICE_HOURS,
                                               "accelerated_seconds": accelerate_seconds, "delivered": delivered,
                                               "basis": "DPDP Act s.8(7)(a)/(8); r.8(2) notice (best practice for non-Third-Schedule)"})
    return created


def on_login(email: str) -> bool:
    """Called by the app when a user logs in (demo: the 'Simulate login' button). Cancels any open notice."""
    ref = audit.subject_hash("EMAIL", email.strip().lower())[:16]
    with session() as s:
        n = s.execute(select(Notice).where(Notice.subject_ref == ref, Notice.status == "open")).scalar_one_or_none()
        if n is None:
            return False
        n.status, n.cancel_reason = "cancelled", "user logged in within the notice window"
        s.commit()
    with psycopg.connect(settings().chaicart_pg_dsn, autocommit=True) as c:
        c.execute("update users set last_login_at = now() where lower(email) = %s", (email.strip().lower(),))
    audit.append("retention_notice_cancelled", {"subject_ref": ref, "reason": "login"})
    return True


def process_expired() -> list[str]:
    """Notices whose window ended without a login become trigger-B erasure requests.
    Identity is system-established (it's the company's own record). The plan still needs human approval."""
    started = []
    with session() as s:
        due = s.execute(select(Notice).where(Notice.status == "open", Notice.window_ends_at <= now())).scalars().all()
    for n in due:
        ids = service._dec(n.email_enc)
        r = service.create_request(ids, trigger="B_retention", send_otp=False)
        r = service.get_request(r.id)
        r.identity_verified_at, r.status = now(), "identity_verified"
        r.status_detail = ("Retention erasure after an unanswered notice" +
                           (" (ACCELERATED demo window)" if n.accelerated else ""))
        service._set_step(r, "notify", "done", "48h pre-erasure notice sent; no login" + (" (accelerated)" if n.accelerated else ""))
        service._save(r)
        audit.append("identity_verified", {"method": "system_record_retention_trigger"}, r.id)
        with session() as s:
            m = s.get(Notice, n.id)
            m.status, m.request_id = "expired", r.id
            s.commit()
        started.append(r.id)
    return started
