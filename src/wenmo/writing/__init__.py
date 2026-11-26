"""写作域：作品、卷章、不可变修订、改稿候选与差异。

分层约定：
- `wenmo/api/` 只做 HTTP 编解码（Pydantic <-> 领域对象），不含业务规则
- `wenmo/writing/` 负责事务边界与业务规则，**自己提交/回滚**，不依赖 FastAPI
- `wenmo/storage/` 只管连接与模型
"""

from __future__ import annotations

__all__: list[str] = []
