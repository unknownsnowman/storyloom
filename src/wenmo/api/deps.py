"""FastAPI 依赖。"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from wenmo.storage.session import get_session

# 请求级数据库会话；请求结束即关闭（未提交的写随事务回滚）
SessionDep = Annotated[Session, Depends(get_session)]

__all__ = ["SessionDep"]
