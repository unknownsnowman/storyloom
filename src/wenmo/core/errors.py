"""统一错误契约（框架无关）。

迭代 1 的错误码约定（见 `迭代1-开发范围与验收.md` §4）：

| code | HTTP | 语义 |
|---|---|---|
| `STALE_REVISION` | 409 | 并发写：`expected_revision` 与当前不一致（V-12） |
| `MODEL_NOT_CONFIGURED` | 409 | 尚未配置可用模型 / 凭据已删除（V-25） |
| `NOT_AUTHORIZED_FOR_TASK` | 403 | 本次意图未授予该写操作（M4/M5） |
| `NOT_FOUND` | 404 | 作品 / 卷 / 章 / 凭据不存在 |
| `VOLUME_NOT_FOUND` | 404 | 指定的卷不在该作品下 |
| `BASE_URL_INVALID` | 422 | `base_url` 格式非法（scheme/端口/带账号密码） |
| `BASE_URL_BLOCKED` | 422 | SSRF 防护：私网 / 环回 / 链路本地 / 云元数据地址（V-22 ~ V-24） |
| `BASE_URL_UNRESOLVED` | 422 | 连接前解析域名失败 |
| `CREDENTIAL_UNREADABLE` | 409 | 凭据密文无法解密（主密钥换过），需重填 Key |

响应体固定为 `{"code", "message", "context"}`：
前端与 Agent 工具都按 `code` 分支，**不解析自然语言**。
**任何错误信息与 context 都不得包含明文凭据**（V-21）。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ErrorResponse(BaseModel):
    """错误响应体。`context` 放结构化上下文（如期望/当前 revision）。"""

    code: str
    message: str
    context: dict[str, Any] = Field(default_factory=dict)


class ApiError(Exception):
    """业务错误：HTTP 层统一序列化为 `ErrorResponse`，服务层直接抛出。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.context: dict[str, Any] = context or {}


def not_found(kind: str, entity_id: object) -> ApiError:
    return ApiError(404, "NOT_FOUND", f"{kind} 不存在", context={"kind": kind, "id": str(entity_id)})


def volume_not_found(volume_id: object, project_id: object) -> ApiError:
    return ApiError(
        404,
        "VOLUME_NOT_FOUND",
        "指定的卷不在该作品下",
        context={"volume_id": str(volume_id), "project_id": str(project_id)},
    )


def stale_revision(*, expected: int, current: int) -> ApiError:
    """V-12：旧 revision 提交。返回 409 并告知当前值，便于前端刷新后重试。"""
    return ApiError(
        409,
        "STALE_REVISION",
        f"章节已被更新：期望 revision={expected}，当前 revision={current}；本次内容未写入",
        context={"expected_revision": expected, "current_revision": current},
    )


def model_not_configured(message: str = "尚未配置默认模型，请先在设置里填写凭据并选择模型") -> ApiError:
    """D21 / V-25：没有可用模型时返回 409，**绝不静默回退到平台默认**。"""
    return ApiError(409, "MODEL_NOT_CONFIGURED", message)


def base_url_invalid(reason: str, *, base_url: str) -> ApiError:
    return ApiError(
        422,
        "BASE_URL_INVALID",
        f"base_url 不合法：{reason}",
        context={"reason": reason, "base_url": base_url},
    )


def base_url_blocked(reason: str, *, base_url: str) -> ApiError:
    """V-22 ~ V-24：SSRF 防护拦截。`base_url` 不是秘密，可以放进 context。"""
    return ApiError(
        422,
        "BASE_URL_BLOCKED",
        f"base_url 被拒绝：{reason}",
        context={"reason": reason, "base_url": base_url},
    )


def base_url_unresolved(host: str) -> ApiError:
    return ApiError(
        422,
        "BASE_URL_UNRESOLVED",
        "base_url 的域名无法解析，无法建立连接",
        context={"host": host},
    )


def credential_unreadable() -> ApiError:
    return ApiError(
        409,
        "CREDENTIAL_UNREADABLE",
        "凭据密文无法解密（主密钥可能已更换），请重新填写 API Key",
    )


def not_authorized_for_task(*, tool: str, intent: str, reason: str) -> ApiError:
    """V-17：本次意图未授予该工具。即使工具出现在 tools 列表里也必须拒绝。"""
    return ApiError(
        403,
        "NOT_AUTHORIZED_FOR_TASK",
        f"本次意图（{intent}）未授权执行工具 {tool}：{reason}；未写入任何内容",
        context={"tool": tool, "intent": intent, "reason": reason},
    )


# ---------------------------------------------------------------- 写作域（W1）


def candidate_not_found(candidate_id: object) -> ApiError:
    return ApiError(404, "CANDIDATE_NOT_FOUND", "改稿候选不存在", context={"id": str(candidate_id)})


def candidate_not_applicable(*, status: str) -> ApiError:
    """候选已经被接受/拒绝：重复确认要返回同一结果，其它状态不能再应用。"""
    return ApiError(
        409,
        "CANDIDATE_NOT_APPLICABLE",
        f"候选当前状态是 {status}，不能再应用；请重新生成",
        context={"status": status},
    )


def candidate_stale(*, base_revision: int, current_revision: int) -> ApiError:
    """过期候选：正文在生成期间被改过。**绝不覆盖**，交给作者三方对比后再决定。"""
    return ApiError(
        409,
        "CANDIDATE_STALE",
        (
            f"候选基于 revision={base_revision}，章节现在是 revision={current_revision}；"
            "未写入任何内容，请重新生成或手动合入"
        ),
        context={"base_revision": base_revision, "current_revision": current_revision},
    )


def selection_invalid(*, reason: str, start: int, end: int, length: int) -> ApiError:
    return ApiError(
        422,
        "SELECTION_INVALID",
        f"选区不合法：{reason}",
        context={"start": start, "end": end, "text_length": length},
    )


def chapter_empty(chapter_id: object) -> ApiError:
    return ApiError(409, "CHAPTER_EMPTY", "这一章还没有正文", context={"chapter_id": str(chapter_id)})


# ---------------------------------------------------------------- 运行域（W2）


def request_key_conflict(*, request_key: str, existing_run_id: object) -> ApiError:
    """同一个请求标识配了不同内容：这不是重发，是错误。"""
    return ApiError(
        409,
        "REQUEST_KEY_CONFLICT",
        "该请求标识已用于另一份不同内容的请求；请换一个请求标识",
        context={"request_key": request_key, "existing_run_id": str(existing_run_id)},
    )


def write_target_required() -> ApiError:
    """写正文的请求必须有**显式**的写入目标，绝不拿"正在浏览的章"顶上。"""
    return ApiError(
        422,
        "WRITE_TARGET_REQUIRED",
        "这次是写正文的请求，但还没有设置写入目标：先在目录里选定要写的章节，"
        "或在 Agent 面板点「从当前章节更新」把当前章设为目标",
        context={"hint": "write_target_chapter_id"},
    )


def session_busy(*, active_run_id: object) -> ApiError:
    """同一会话同时只允许一个活跃任务（数据库级互斥的对外表现）。"""
    return ApiError(
        409,
        "SESSION_BUSY",
        "这个会话还有未结束的任务；等它结束或先停止它",
        context={"active_run_id": str(active_run_id)},
    )


def run_not_active(*, status: str) -> ApiError:
    return ApiError(409, "RUN_NOT_ACTIVE", f"任务已经结束（{status}），该操作不再生效", context={"status": status})


def reference_too_long(*, chars: int, budget: int) -> ApiError:
    """显式引用超限：提示缩小范围，而不是静默截断。"""
    return ApiError(
        422,
        "REFERENCE_TOO_LONG",
        f"显式引用太长（约 {chars} token，预算 {budget}）；请缩小选区或只引用其中一段",
        context={"tokens": chars, "budget": budget},
    )


def local_only_policy(*, tool: str) -> ApiError:
    """作品「仅本地模型」：外部端点一律拦住（W2）。"""
    return ApiError(
        409,
        "LOCAL_ONLY_POLICY",
        "这个作品设置为「仅本地模型」，不能调用外部模型服务；本次调用已拦下",
        context={"tool": tool},
    )


# ---------------------------------------------------------------- 故事线域（M1–M2）


def storyline_not_found(storyline_id: object) -> ApiError:
    """故事线不存在**或不属于这个作品**：两种情况对外都是 404（不泄露别的作品有没有）。"""
    return ApiError(404, "STORYLINE_NOT_FOUND", "故事线不存在（或不属于这个作品）", context={"id": str(storyline_id)})


def storyline_title_taken(*, title: str, project_id: object) -> ApiError:
    return ApiError(
        409,
        "STORYLINE_TITLE_TAKEN",
        f"这个作品里已经有叫「{title}」的故事线；同一作品内标题需唯一",
        context={"title": title, "project_id": str(project_id)},
    )


def storyline_chapter_mismatch(*, chapter_id: object, reason: str) -> ApiError:
    """要关联的章不属于这条线所属的作品（跨作品串联必须拦住）。"""
    return ApiError(
        422,
        "STORYLINE_CHAPTER_MISMATCH",
        f"这一章不能关联到该故事线：{reason}",
        context={"chapter_id": str(chapter_id), "reason": reason},
    )


def storyline_not_found_version(*, storyline_id: object, version: int) -> ApiError:
    return ApiError(
        404,
        "SNAPSHOT_NOT_FOUND",
        f"这条故事线没有第 {version} 版快照",
        context={"storyline_id": str(storyline_id), "version": version},
    )


def storyline_closed(*, storyline_id: object, version: int | None) -> ApiError:
    """已结案的故事线不再接受自动归档（作者仍可查阅或手动重新开启）。"""
    return ApiError(
        409,
        "STORYLINE_CLOSED",
        "这条故事线已结案，不再接收归档；要续写请先「重新开启」",
        context={"storyline_id": str(storyline_id), "closed_version": version},
    )


def snapshot_stale(*, base_version: int, current_version: int) -> ApiError:
    """并发归档：候选基于的快照已被别人推进 —— 绝不覆盖，重新基于最新版对比。"""
    return ApiError(
        409,
        "SNAPSHOT_STALE",
        (
            f"这次候选基于第 {base_version} 版快照，现在是第 {current_version} 版；"
            "未写入任何内容，请重新生成候选或重做差异对比"
        ),
        context={"base_version": base_version, "current_version": current_version},
    )


def archive_batch_not_found(batch_id: object) -> ApiError:
    return ApiError(404, "ARCHIVE_BATCH_NOT_FOUND", "归档批次不存在", context={"id": str(batch_id)})


def archive_batch_not_reviewable(*, status: str) -> ApiError:
    return ApiError(
        409,
        "ARCHIVE_BATCH_NOT_REVIEWABLE",
        f"这个归档批次当前状态是 {status}，不在待审核状态",
        context={"status": status},
    )


def archive_source_invalid(*, reason: str, **context: object) -> ApiError:
    return ApiError(422, "ARCHIVE_SOURCE_INVALID", f"归档来源不合法：{reason}", context=dict(context))


__all__ = [
    "ApiError",
    "ErrorResponse",
    "archive_batch_not_found",
    "archive_batch_not_reviewable",
    "archive_source_invalid",
    "base_url_blocked",
    "base_url_invalid",
    "base_url_unresolved",
    "candidate_not_applicable",
    "candidate_not_found",
    "candidate_stale",
    "chapter_empty",
    "credential_unreadable",
    "local_only_policy",
    "model_not_configured",
    "not_authorized_for_task",
    "not_found",
    "reference_too_long",
    "request_key_conflict",
    "run_not_active",
    "selection_invalid",
    "session_busy",
    "snapshot_stale",
    "stale_revision",
    "storyline_chapter_mismatch",
    "storyline_closed",
    "storyline_not_found",
    "storyline_not_found_version",
    "storyline_title_taken",
    "volume_not_found",
    "write_target_required",
]
