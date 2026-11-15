"""Multi-tenant schema. EVERY tenant-owned table carries tenant_id and is only ever
queried through tenant-scoped helpers (see app/api/deps.py)."""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String,
                        Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


INTENTS = ["category", "problem", "comparison", "brand", "purchase"]


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    brand_name: Mapped[str] = mapped_column(String(200))
    brand_domain: Mapped[str] = mapped_column(String(200), default="")
    brand_aliases: Mapped[List[str]] = mapped_column(JSON, default=list)
    competitors: Mapped[List[str]] = mapped_column(JSON, default=list)
    # [{"provider":"openai","model":"gpt-4.1-mini"}, ...] platforms to query
    platforms: Mapped[List[Dict[str, str]]] = mapped_column(JSON, default=list)
    reader_provider: Mapped[str] = mapped_column(String(40), default="")
    reader_model: Mapped[str] = mapped_column(String(100), default="")
    samples_per_prompt: Mapped[int] = mapped_column(Integer, default=3)
    max_calls_per_run: Mapped[int] = mapped_column(Integer, default=500)
    schedule_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    schedule_weekday: Mapped[int] = mapped_column(Integer, default=0)  # Mon=0
    schedule_hour_utc: Mapped[int] = mapped_column(Integer, default=0)
    alert_threshold_pts: Mapped[float] = mapped_column(Float, default=10.0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    users: Mapped[List["User"]] = relationship(back_populates="tenant")


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="owner")  # owner|admin|member
    session_version: Mapped[int] = mapped_column(Integer, default=1)  # bump to revoke sessions
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    tenant: Mapped[Tenant] = relationship(back_populates="users")


class ProviderKey(Base):
    """BYOK secret. Only ciphertext is stored; plaintext never leaves the server."""
    __tablename__ = "provider_keys"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(40))
    ciphertext: Mapped[str] = mapped_column(Text)  # "v1.<nonce_b64>.<ct_b64>"
    last4: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(20), default="unverified")  # valid|invalid|unverified
    last_error: Mapped[str] = mapped_column(String(300), default="")
    validated_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    __table_args__ = (UniqueConstraint("tenant_id", "provider", name="uq_key_tenant_provider"),)


class Prompt(Base):
    __tablename__ = "prompts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(40))
    text: Mapped[str] = mapped_column(String(1000))
    intent: Mapped[str] = mapped_column(String(20))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    __table_args__ = (UniqueConstraint("tenant_id", "code", name="uq_prompt_code"),)


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    run_label: Mapped[str] = mapped_column(String(20))  # e.g. 2026-11-16
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    # queued|running|completed|completed_with_errors|failed
    stage: Mapped[str] = mapped_column(String(20), default="")  # collect|extract|score
    planned_calls: Mapped[int] = mapped_column(Integer, default=0)
    done_calls: Mapped[int] = mapped_column(Integer, default=0)
    failed_calls: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(String(500), default="")
    triggered_by: Mapped[str] = mapped_column(String(20), default="manual")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    started_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class RawAnswer(Base):
    __tablename__ = "raw_answers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    prompt_id: Mapped[int] = mapped_column(ForeignKey("prompts.id", ondelete="CASCADE"))
    intent: Mapped[str] = mapped_column(String(20))
    platform: Mapped[str] = mapped_column(String(40))  # provider id
    sample_no: Mapped[int] = mapped_column(Integer)
    model: Mapped[str] = mapped_column(String(100), default="")
    answer_text: Mapped[str] = mapped_column(Text, default="")
    citations: Mapped[List[str]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="new")  # new|done|error|extract_failed
    error: Mapped[str] = mapped_column(String(300), default="")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (UniqueConstraint("run_id", "prompt_id", "platform", "sample_no", name="uq_answer_slot"),
                      Index("ix_answers_tenant_run", "tenant_id", "run_id"))


class Mention(Base):
    __tablename__ = "mentions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    answer_id: Mapped[int] = mapped_column(ForeignKey("raw_answers.id", ondelete="CASCADE"), index=True)
    prompt_id: Mapped[int] = mapped_column(Integer)
    intent: Mapped[str] = mapped_column(String(20))
    platform: Mapped[str] = mapped_column(String(40))
    brand: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer)
    is_target: Mapped[bool] = mapped_column(Boolean, default=False)
    recommended: Mapped[bool] = mapped_column(Boolean, default=False)
    sentiment: Mapped[str] = mapped_column(String(20), default="")
    claims: Mapped[str] = mapped_column(String(500), default="")


class Citation(Base):
    __tablename__ = "citations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    answer_id: Mapped[int] = mapped_column(ForeignKey("raw_answers.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(String(40))
    url: Mapped[str] = mapped_column(String(2000))
    domain: Mapped[str] = mapped_column(String(300))
    is_own_domain: Mapped[bool] = mapped_column(Boolean, default=False)


class WeeklyMetric(Base):
    __tablename__ = "weekly_metrics"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    run_label: Mapped[str] = mapped_column(String(20))
    platform: Mapped[str] = mapped_column(String(40))  # provider id or "all"
    answers: Mapped[int] = mapped_column(Integer, default=0)
    mention_rate: Mapped[float] = mapped_column(Float, default=0)
    unprompted_mention_rate: Mapped[float] = mapped_column(Float, default=0)
    unprompted_answers: Mapped[int] = mapped_column(Integer, default=0)
    avg_position: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    recommendation_rate: Mapped[float] = mapped_column(Float, default=0)
    share_of_voice: Mapped[float] = mapped_column(Float, default=0)
    citation_share: Mapped[float] = mapped_column(Float, default=0)
    gap_prompts: Mapped[List[str]] = mapped_column(JSON, default=list)
    by_intent: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict)
    alert: Mapped[str] = mapped_column(String(300), default="")
    __table_args__ = (UniqueConstraint("run_id", "platform", name="uq_metric_run_platform"),)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    action: Mapped[str] = mapped_column(String(60))
    detail: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
