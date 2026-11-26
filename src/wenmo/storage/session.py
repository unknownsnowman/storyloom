"""引擎与会话。"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from wenmo.core.config import settings

# pool_pre_ping：容器/服务重启后丢弃失效连接，避免首个请求 500
engine = create_engine(settings.database_url, pool_pre_ping=True, future=True)

SessionLocal = sessionmaker[Session](bind=engine, expire_on_commit=False, autoflush=False)


def get_session() -> Iterator[Session]:
    """FastAPI 依赖：请求级会话。"""
    with SessionLocal() as session:
        yield session


__all__ = ["SessionLocal", "engine", "get_session"]
