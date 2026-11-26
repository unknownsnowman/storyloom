"""pgvector 的 `vector(n)` 列类型（不依赖 pgvector 的 Python 包）。

为什么自己写这十几行：
- 本项目离线环境装不了 `pgvector` 扩展包，但数据库里已经有 `vector` 类型
- SQLAlchemy 只需要「列类型怎么落库」和「参数怎么绑定」两件事：
  写入时把 `list[float]` 变成 pgvector 认的字面量 `[0.1,0.2,...]`，读取时反过来

排序用原生运算符：`Chunk.embedding.op("<=>")(向量字面量)`（余弦距离）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.types import UserDefinedType

EMBEDDING_DIM = 512  # bge-small-zh-v1.5 的输出维度


def format_vector(values: list[float]) -> str:
    """把浮点列表写成 pgvector 字面量。"""
    return "[" + ",".join(f"{float(value):.6f}" for value in values) + "]"


class Vector(UserDefinedType[list[float]]):
    """`vector(dim)`：绑定/返回都是 `list[float]`。"""

    cache_ok = True

    def __init__(self, dim: int = EMBEDDING_DIM) -> None:
        self.dim = dim

    def get_col_spec(self, **kw: Any) -> str:
        return f"vector({self.dim})"

    def bind_processor(self, dialect: Any) -> Any:
        def process(value: Any) -> Any:
            if value is None:
                return None
            if isinstance(value, str):
                return value
            return format_vector(list(value))

        return process

    def result_processor(self, dialect: Any, coltype: Any) -> Any:
        def process(value: Any) -> Any:
            if value is None or isinstance(value, list):
                return value
            text = str(value).strip()
            if text.startswith("[") and text.endswith("]"):
                text = text[1:-1]
            return [float(part) for part in text.split(",") if part.strip()]

        return process


__all__ = ["EMBEDDING_DIM", "Vector", "format_vector"]
