"""领域枚举。

- `Protocol`：只支持 OpenAI 兼容协议；`local` 表示用户自建的本地/局域网端点
  （允许环回与私网地址，见 `wenmo/models/ssrf.py`）
- `TaskKind`：现在就引入任务类型，`resolve_model()` 的签名因此稳定
- `RunStatus` / `ToolCallStatus`：`agent_runs.status` 与 `tool_calls.status` 的取值域
"""

from __future__ import annotations

from enum import StrEnum


class Protocol(StrEnum):
    openai = "openai"
    local = "local"


class CredentialStatus(StrEnum):
    unverified = "unverified"
    verified = "verified"
    failed = "failed"


class TaskKind(StrEnum):
    chat = "chat"
    extract = "extract"
    writing = "writing"
    embedding = "embedding"


class RunStatus(StrEnum):
    """一次 run 的生命周期。

    `interrupted` 是**服务重启**留下的终态：进程没了，循环不可能再继续，
    但它和 `failed` 的语义不同——任务可能已经写了一半，需要核对实际提交记录（W2）。
    """

    pending = "pending"
    running = "running"
    finished = "finished"
    stopped = "stopped"
    failed = "failed"
    interrupted = "interrupted"


TERMINAL_RUN_STATUSES = frozenset(
    {RunStatus.finished.value, RunStatus.stopped.value, RunStatus.failed.value, RunStatus.interrupted.value}
)


class ToolCallStatus(StrEnum):
    pending = "pending"
    running = "running"
    ok = "ok"
    failed = "failed"
    denied = "denied"
    stopped = "stopped"


# 单用户占位：迭代 1 用固定 user_id，后续接账号体系时换成真实用户
LOCAL_USER_ID = "local"

__all__ = [
    "LOCAL_USER_ID",
    "TERMINAL_RUN_STATUSES",
    "CredentialStatus",
    "Protocol",
    "RunStatus",
    "TaskKind",
    "ToolCallStatus",
]
