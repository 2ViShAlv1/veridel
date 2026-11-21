"""Veridel's own state (the `veridel` database). Raw identifiers are stored encrypted only while
a request is open, and purged once the evidence pack is produced."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from .config import settings


def now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class ErasureRequest(Base):
    __tablename__ = "erasure_request"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)          # e.g. ER-20261121-0001
    trigger: Mapped[str] = mapped_column(String(32))                       # A_request | B_retention
    status: Mapped[str] = mapped_column(String(32), default="received")
    subject_ref: Mapped[str] = mapped_column(String(64))                   # salted hash, safe to show
    identifiers_enc: Mapped[str | None] = mapped_column(Text)              # Fernet(JSON); purged at close
    identifier_types: Mapped[list] = mapped_column(JSON, default=list)
    llm_provider: Mapped[str] = mapped_column(String(32))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    identity_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    otp_hash: Mapped[str | None] = mapped_column(String(64))
    discovery: Mapped[dict | None] = mapped_column(JSON)                    # DiscoveryResult (no raw values)
    status_detail: Mapped[str] = mapped_column(Text, default="")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evidence_sha256: Mapped[str | None] = mapped_column(String(64))
    step_states: Mapped[dict] = mapped_column(JSON, default=dict)           # 6-step progress for the UI
    plans: Mapped[list["Plan"]] = relationship(back_populates="request", order_by="Plan.version")


class Plan(Base):
    __tablename__ = "plan"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("erasure_request.id"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="draft")      # draft | rejected | approved | superseded
    drafted_by: Mapped[str] = mapped_column(String(64))
    plan_json: Mapped[dict] = mapped_column(JSON)
    validator_report: Mapped[dict] = mapped_column(JSON, default=dict)
    approved_by: Mapped[str | None] = mapped_column(String(64))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    request: Mapped[ErasureRequest] = relationship(back_populates="plans")
    steps: Mapped[list["PlanStep"]] = relationship(back_populates="plan", order_by="PlanStep.ord")


class PlanStep(Base):
    __tablename__ = "plan_step"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plan.id"))
    ord: Mapped[int] = mapped_column(Integer)
    finding_id: Mapped[str] = mapped_column(String(16))
    system: Mapped[str] = mapped_column(String(32))
    container: Mapped[str] = mapped_column(String(200))
    locator: Mapped[dict] = mapped_column(JSON)
    action: Mapped[str] = mapped_column(String(32))     # delete | anonymise | rewrite | redact | retain | suppress
    fields: Mapped[list] = mapped_column(JSON, default=list)
    legal_basis: Mapped[str] = mapped_column(Text, default="")
    retain_until: Mapped[str | None] = mapped_column(String(32))
    rationale: Mapped[str] = mapped_column(Text, default="")
    idempotency_key: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), default="pending")  # pending|running|done|failed_manual|retained|suppressed|skipped
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    receipt: Mapped[dict | None] = mapped_column(JSON)
    receipt_hash: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    plan: Mapped[Plan] = relationship(back_populates="steps")


class Verification(Base):
    __tablename__ = "verification"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("erasure_request.id"))
    system: Mapped[str] = mapped_column(String(32))
    passed: Mapped[bool] = mapped_column(Boolean)
    residual: Mapped[list] = mapped_column(JSON, default=list)       # unexpected leftovers (masked)
    expected_remaining: Mapped[list] = mapped_column(JSON, default=list)  # retained / suppressed, with basis
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AuditEntry(Base):
    __tablename__ = "audit_log"
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[str] = mapped_column(String(40))
    request_id: Mapped[str | None] = mapped_column(String(32))
    event: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSON)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class Suppression(Base):
    __tablename__ = "suppression"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    identifier_hash: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(200))
    request_id: Mapped[str] = mapped_column(String(32))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Notice(Base):
    __tablename__ = "notice"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    subject_ref: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[int | None] = mapped_column(Integer)
    email_enc: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(32))            # pre_erasure_48h | erasure_confirmation | otp
    mode: Mapped[str] = mapped_column(String(16), default="best_practice")  # mandatory | best_practice
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    window_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accelerated: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | cancelled | expired | erased
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    request_id: Mapped[str | None] = mapped_column(String(32))


class LLMCall(Base):
    __tablename__ = "llm_call"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[str | None] = mapped_column(String(32))
    purpose: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(64))
    valid: Mapped[bool] = mapped_column(Boolean)
    latency_ms: Mapped[int] = mapped_column(Integer)
    tokens_in: Mapped[int] = mapped_column(Integer)
    tokens_out: Mapped[int] = mapped_column(Integer)
    cost_usd: Mapped[float] = mapped_column(Float)
    prompt: Mapped[str | None] = mapped_column(Text)  # only in test mode
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Job(Base):
    __tablename__ = "job"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(32))
    request_id: Mapped[str | None] = mapped_column(String(32))
    args: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="queued")  # queued | running | done | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


_engine = None
_Session = None


def engine():
    global _engine, _Session
    if _engine is None:
        _engine = create_engine(settings().db_dsn, pool_pre_ping=True, future=True)
        _Session = sessionmaker(_engine, expire_on_commit=False)
    return _engine


def session():
    engine()
    return _Session()


def init_db(drop: bool = False) -> None:
    e = engine()
    if drop:
        Base.metadata.drop_all(e)
    Base.metadata.create_all(e)
