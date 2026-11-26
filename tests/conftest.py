"""全局测试夹具与收集策略。

约定：

- 纯逻辑用例在 `tests/unit`（不需要数据库）
- 集成用例在 `tests/integration`（真实 PostgreSQL + 假模型）
- Qt 用例在 `tests/desktop`，默认**不收集**：`RUN_QT_TESTS=1` 才跑
  （Qt 与多线程 SSE 同进程会 access violation，这是实测结论）
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

# 测试进程固定跑 test 环境（.env 里写的是 development，环境变量优先级更高）
os.environ.setdefault("APP_ENV", "test")
# 集成用例自己决定什么时候跑任务（后台 worker 会抢任务、跑两遍）
os.environ.setdefault("JOBS_AUTOSTART", "0")
# 向量化在测试里用确定性替身（不需要模型/网络；生产默认是 openai 端点）
os.environ.setdefault("EMBEDDING_BACKEND", "fake")

RUN_QT = os.environ.get("RUN_QT_TESTS") == "1"


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if RUN_QT:
        return
    skip_qt = pytest.mark.skip(reason="Qt 用例需要独立进程：设 RUN_QT_TESTS=1")
    for item in items:
        if "qt" in item.keywords:
            item.add_marker(skip_qt)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "db: 需要真实 PostgreSQL 的集成测试")


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def database_url() -> str:
    from wenmo.core.config import settings

    return settings.database_url
