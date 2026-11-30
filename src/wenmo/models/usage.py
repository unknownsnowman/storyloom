"""Normalize and store model usage without keeping prompt or response content."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from wenmo.storage.models.usage import ModelUsageRecord
from wenmo.storage.session import SessionLocal

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cached_input_tokens: int | None = None


@dataclass(frozen=True)
class UsageScope:
    project_id: uuid.UUID
    category: str
    operation_id: uuid.UUID | None
    session_id: uuid.UUID | None


_scope: ContextVar[UsageScope | None] = ContextVar("model_usage_scope", default=None)


def _count(*values: object) -> int | None:
    return next((value for value in values if type(value) is int and 0 <= value < 2**63), None)


def parse_usage(payload: object) -> TokenUsage:
    usage = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return TokenUsage()
    incoming = _count(usage.get("prompt_tokens"), usage.get("input_tokens"))
    outgoing = _count(usage.get("completion_tokens"), usage.get("output_tokens"))
    total = _count(usage.get("total_tokens"))
    prompt_details = usage.get("prompt_tokens_details")
    input_details = usage.get("input_tokens_details")
    cached = _count(
        usage.get("prompt_cache_hit_tokens"),
        prompt_details.get("cached_tokens") if isinstance(prompt_details, dict) else None,
        input_details.get("cached_tokens") if isinstance(input_details, dict) else None,
    )
    uncached = _count(usage.get("prompt_cache_miss_tokens"))
    if incoming is None and cached is not None and uncached is not None:
        incoming = _count(cached + uncached)
    if cached is None and incoming is not None and uncached is not None:
        cached = _count(incoming - uncached)
    if cached is not None and incoming is not None and cached > incoming:
        cached = None
    if total is None and incoming is not None and outgoing is not None:
        total = _count(incoming + outgoing)
    return TokenUsage(incoming, outgoing, total, cached)


@contextmanager
def usage_scope(
    project_id: uuid.UUID | None, category: str, operation_id: uuid.UUID | None = None,
    *, session_id: uuid.UUID | None = None,
) -> Iterator[None]:
    if project_id is None:
        yield
        return
    parent = _scope.get()
    if parent is not None and parent.project_id == project_id and operation_id is None:
        operation_id, session_id = parent.operation_id, parent.session_id
    token = _scope.set(UsageScope(project_id, category, operation_id, session_id))
    try:
        yield
    finally:
        _scope.reset(token)


def record_usage(model_name: str, usage: TokenUsage) -> None:
    scope = _scope.get()
    if scope is None:
        return
    try:
        with SessionLocal() as db:
            db.add(ModelUsageRecord(model_name=model_name[:255], **asdict(scope), **asdict(usage)))
            db.commit()
    except SQLAlchemyError as exc:
        logger.warning("模型用量记录失败（%s）", type(exc).__name__)


def project_usage(
    session: Session, project_id: uuid.UUID, *, operation_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
) -> dict:
    record = ModelUsageRecord
    has_cache = record.cached_input_tokens.is_not(None) & record.input_tokens.is_not(None)
    metrics = (
        func.count(record.id).label("calls"),
        func.count(record.id).filter(
            record.total_tokens.is_not(None) | record.input_tokens.is_not(None) | record.output_tokens.is_not(None)
        ).label("reported_calls"),
        func.sum(record.input_tokens).label("input_tokens"),
        func.sum(record.output_tokens).label("output_tokens"),
        func.sum(record.total_tokens).label("total_tokens"),
        func.sum(record.cached_input_tokens).filter(has_cache).label("cached_input_tokens"),
        func.sum(record.input_tokens).filter(has_cache).label("cache_measured_input_tokens"),
        func.count(record.id).filter(has_cache).label("cache_reported_calls"),
    )
    filters = [record.project_id == project_id]
    if operation_id is not None:
        filters.append(record.operation_id == operation_id)
    if conversation_id is not None:
        filters.append(record.session_id == conversation_id)
    total = session.execute(select(*metrics).where(*filters)).mappings().one()
    by_category = session.execute(
        select(record.category, *metrics).where(*filters).group_by(record.category).order_by(record.category)
    ).mappings()
    return {"total": dict(total), "by_category": [dict(row) for row in by_category]}
