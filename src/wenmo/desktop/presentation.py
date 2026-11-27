"""桌面界面的展示文案与状态映射（纯函数，无 Qt、无网络）。

这些东西"会出错"，所以单独抽出来用 pytest 覆盖：

- 工具卡片四态（准备 / 执行 / 完成 / 失败）
- 失败码 → 人话
- 运行状态 → 人话（含"正在停止""待核对"）
- 保存状态（未保存 / 保存中 / 已保存 / 失败）
- 候选卡片的可用性判断（可应用 / 过期 / 已应用 / 已拒绝）
- 差异摘要（增删行数、字数变化）
- 布局夹紧（窄窗口时折叠目录 / 叠放面板）
"""

from __future__ import annotations

from typing import Any

from wenmo.agent.events import EventType

# 工具卡片四态
STATE_PREPARING = "preparing"
STATE_RUNNING = "running"
STATE_DONE = "done"
STATE_FAILED = "failed"

STATE_LABELS = {
    STATE_PREPARING: "等待确认",
    STATE_RUNNING: "执行中",
    STATE_DONE: "完成",
    STATE_FAILED: "失败",
}

# 保存状态（编辑器顶部）
SAVE_IDLE = "idle"
SAVE_DIRTY = "dirty"
SAVE_SAVING = "saving"
SAVE_SAVED = "saved"
SAVE_FAILED = "failed"

SAVE_LABELS = {
    SAVE_IDLE: "已打开",
    SAVE_DIRTY: "有未保存的修改",
    SAVE_SAVING: "保存中…",
    SAVE_SAVED: "已保存",
    SAVE_FAILED: "保存失败",
}

FAILURE_TEXT = {
    "NOT_AUTHORIZED_FOR_TASK": "未获授权：本次不写入（写正文请直接说「帮我写第三章…」）",
    "CONFIRMATION_TIMEOUT": "等待确认超时，未执行",
    "STOPPED": "已按请求停止，未执行",
    "STALE_REVISION": "章节已被别处修改，已重新载入最新正文",
    "CANDIDATE_STALE": "这条候选已经过期（正文被改过），请重新生成或手动合入",
    "CANDIDATE_NOT_APPLICABLE": "候选已被处理过，不能再应用",
    "INVALID_ARGUMENTS": "工具参数不合法",
    "UNKNOWN_TOOL": "模型调用了未注册的工具",
    "TOOL_ERROR": "工具执行异常",
    "MODEL_REQUEST_FAILED": "模型请求失败（检查凭据 / 网络 / 限流）",
    "MODEL_RESPONSE_INVALID": "模型响应格式异常",
    "MODEL_NOT_CONFIGURED": "尚未配置默认模型（打开设置填凭据）",
    "SESSION_BUSY": "这个会话还有未结束的任务",
    "WRITE_TARGET_REQUIRED": "还没有设置写入目标：先在目录里选一章，再点「从当前章节更新」",
    "REQUEST_KEY_CONFLICT": "同一请求标识被用于了不同内容",
    "REFERENCE_TOO_LONG": "引用太长，请缩小选区",
    "LOCAL_ONLY_POLICY": "作品设置为「仅本地模型」，外部调用被拦下",
    "INTERNAL_ERROR": "服务内部错误（详情见服务端日志）",
}

RUN_STATUS_LABELS = {
    "pending": "已登记",
    "running": "正在生成",
    "stopping": "正在停止",
    "finished": "已完成",
    "stopped": "已停止",
    "failed": "失败",
    "interrupted": "已中断（待核对）",
}

CANDIDATE_STATUS_LABELS = {
    "proposed": "待处理",
    "applied": "已应用",
    "rejected": "已拒绝",
    "stale": "已过期",
}

EVENT_KIND = {
    EventType.message_start: "authorization",
    EventType.tool_call: "tool-call",
    EventType.tool_result: "tool-result",
    EventType.text_delta: "text",
    EventType.text_final: "text",
    EventType.run_finished: "status",
}


def event_kind(event_type: str | EventType) -> str:
    if isinstance(event_type, EventType):
        return EVENT_KIND.get(event_type, "unknown")
    try:
        return EVENT_KIND.get(EventType(event_type), "unknown")
    except ValueError:
        return "unknown"


def tool_state(*, needs_confirmation: bool, has_result: bool, ok: bool | None) -> str:
    """工具卡片四态。`has_result=False` 时按"要不要等确认"区分准备/执行。"""
    if has_result:
        return STATE_DONE if ok else STATE_FAILED
    return STATE_PREPARING if needs_confirmation else STATE_RUNNING


def state_label(state: str) -> str:
    return STATE_LABELS.get(state, state)


def failure_text(code: str | None) -> str:
    if not code:
        return ""
    return FAILURE_TEXT.get(code, code)


def save_label(state: str) -> str:
    return SAVE_LABELS.get(state, state)


def describe_authorization(authorization: dict[str, Any] | None) -> str:
    """把授权快照翻成一句人话（对话顶部徽标 & 运行详情共用一个口径）。"""
    auth = authorization or {}
    allowed = auth.get("allowed_tools") or []
    grants = auth.get("grants") or {}
    parts = [
        f"档位 {auth.get('tier', '?')}（意图 {auth.get('intent', '?')}）",
        f"可用工具 {len(allowed)} 个",
    ]
    if grants.get("write_content") is True:
        parts.append("已授予写正文")
    else:
        parts.append("未授予写正文")
        if auth.get("confirmed") is False:
            parts.append("意图不明确，按保守处理")
    return " · ".join(parts)


def run_status_text(status: str, note: str | None = None) -> str:
    base = RUN_STATUS_LABELS.get(status, status)
    return f"{base}：{note}" if note else base


def candidate_state(candidate: dict[str, Any]) -> str:
    """候选的显示状态：过期优先于"待处理"。

    过期不是终态——作者可以手动合入（合入会把基线前移到当前修订）。
    """
    if candidate.get("stale"):
        return "stale"
    return str(candidate.get("status") or "proposed")


def candidate_status_text(candidate: dict[str, Any]) -> str:
    state = candidate_state(candidate)
    label = CANDIDATE_STATUS_LABELS.get(state, state)
    if state == "stale":
        return f"{label}（生成于 r{candidate.get('base_revision')}，当前 r{candidate.get('current_revision')}）"
    return label


def candidate_actions(candidate: dict[str, Any]) -> dict[str, bool]:
    """哪些按钮该亮/该灰。"""
    state = candidate_state(candidate)
    pending = state in {"proposed", "stale"}
    return {
        "apply": state == "proposed",
        "regenerate": state == "stale",
        "manual_merge": pending,
        "reject": pending,
    }


def diff_summary(diff: dict[str, Any] | None) -> str:
    """差异摘要：`+3 / -1 行（字数 120 → 135）` 这种口径。"""
    if not diff:
        return ""
    stats = diff.get("stats") or {}
    return f"+{stats.get('added', 0)} / -{stats.get('removed', 0)} 行"


def word_delta_text(before: int, after: int) -> str:
    delta = after - before
    sign = "+" if delta > 0 else ""
    return f"{before} → {after} 字（{sign}{delta}）"


def target_label(chapter_title: str | None) -> str:
    """写入目标的**完整**说明（tooltip / 状态栏用）。"""
    if chapter_title:
        return f"写入目标：{chapter_title}"
    return "写入目标：未设置（先在目录里选一章，再点「从当前章节更新」）"


def target_badge(chapter_title: str | None) -> str:
    """Agent 面板顶部的**短**标签：长文案会把窄窗口顶开（实测最小宽度被推到 1313px）。"""
    if chapter_title:
        return f"写入目标：{chapter_title}"
    return "写入目标：未设置"


def build_run_request(
    *,
    session: dict[str, Any] | None,
    text: str,
    references: list[dict[str, Any]] | None = None,
    request_key: str,
    model_name: str | None = None,
    credential_id: str | None = None,
) -> dict[str, Any]:
    """组装 `POST /api/agent/runs` 的参数。

    **关键规则（NEXT-WORK §1）**：写入目标只取会话绑定的
    `write_target_chapter_id`，**绝不**取作者此刻正在浏览的那一章。
    浏览第四章、改第三章时，候选必须落在第三章。

    会话还没设目标时不硬塞一个：把 `target_chapter_id` 留空交给服务端判定，
    写类请求会拿到 `422 WRITE_TARGET_REQUIRED`，界面据此提示"先选章节"。
    """
    target_chapter_id = None
    if session:
        target_chapter_id = session.get("write_target_chapter_id")
    payload: dict[str, Any] = {
        "session_id": str(session["id"]) if session else "",
        "message": text,
        "request_key": request_key,
        "references": list(references or []),
    }
    if target_chapter_id:
        payload["target_chapter_id"] = str(target_chapter_id)
    if model_name:
        payload["model_name"] = model_name
    if credential_id:
        payload["credential_id"] = credential_id
    payload["needs_target"] = not bool(target_chapter_id)  # 仅供界面提示，不会发给服务端
    return payload


def embedding_status_text(status: dict[str, Any] | None) -> str:
    """资料库顶部的向量模型状态：一眼看出"本地/远程、可用/不可用"。"""
    if not status:
        return "向量模型：未加载"
    backend = str(status.get("backend") or "?")
    model = str(status.get("model") or "?")
    scope = "仅本地" if status.get("local_only") else "可能外发"
    health = "就绪" if status.get("available") else "不可用"
    return f"向量模型：{backend}/{model} · {scope} · {health}"


def embedding_hint(status: dict[str, Any] | None) -> str:
    """不可用时给出可执行提示（界面放在 tooltip 与状态行里）。"""
    if not status or status.get("available"):
        return ""
    return str(status.get("hint") or "向量模型不可用：请检查本地模型安装，或切回可用的端点")


def layout_mode(width: int) -> str:
    """窄窗口策略：目录折叠 / 面板叠放 / 正常三栏。"""
    if width < 1080:
        return "narrow"
    if width < 1360:
        return "compact"
    return "wide"


def clamp_ratio(value: float, *, low: float = 0.2, high: float = 0.6) -> float:
    """对话区占宽比例（默认 0.36）夹紧，避免某一侧被压没。"""
    return max(low, min(high, value))


def format_args(args: dict[str, Any] | None) -> str:
    """参数展示：长正文截断，避免卡片被一整章撑爆（正文在编辑器里看）。"""
    if not args:
        return "（无参数）"
    parts: list[str] = []
    for key, value in args.items():
        if isinstance(value, str) and len(value) > 120:
            parts.append(f"{key}: {value[:120]}…（共 {len(value)} 字）")
        else:
            parts.append(f"{key}: {value}")
    return "\n".join(parts)


# ---------------------------------------------------------------- 故事线（M1–M4）

STORYLINE_STATUS_LABELS = {"active": "进行中", "closed": "已结案"}

ARCHIVE_STATUS_LABELS = {
    "pending": "排队中",
    "running": "生成候选中",
    "needs_review": "待审核",
    "applied": "已归档",
    "stale": "基础快照已过期",
    "failed": "失败",
}

SECTION_LABELS = {
    "happened": "已发生",
    "decided": "已决定待写",
    "alternative": "备选",
    "discarded": "已废弃",
    "open": "未解决",
    "next_step": "下一步",
}

OMIT_REASON_LABELS = {
    "missing_plot_position": "缺少剧情坐标",
    "after_target": "发生在目标章之后",
    "revealed_after_target": "目标章之后才揭晓",
    "budget_exceeded": "超出上下文预算",
    "discarded": "已废弃",
    "empty_snapshot": "还没有任何进度",
}


def storyline_status_text(status: str | None) -> str:
    return STORYLINE_STATUS_LABELS.get(str(status or ""), str(status or "未知"))


def archive_status_text(status: str | None) -> str:
    return ARCHIVE_STATUS_LABELS.get(str(status or ""), str(status or "未知"))


def section_label(section: str | None) -> str:
    return SECTION_LABELS.get(str(section or ""), str(section or ""))


def plot_label(plot: dict[str, Any] | None) -> str:
    """剧情坐标 → 人话（"第 8 章" / "第 8 章，计划第 11 章揭晓" / "坐标待补"）。"""
    data = plot or {}
    index = data.get("chapter_index")
    if index is None:
        return "坐标待补"
    text = f"第 {index} 章"
    reveal = data.get("reveal_at_chapter_index")
    if reveal is not None and reveal != index:
        text += f"，计划第 {reveal} 章揭晓"
    return text


def omitted_reason_text(reason: str | None) -> str:
    if not reason:
        return ""
    return OMIT_REASON_LABELS.get(str(reason), str(reason))


def storyline_headline(storyline: dict[str, Any]) -> str:
    """列表里一行说明：状态 + 章节范围 + 快照版本 + 待审核批次数。"""
    pieces = [storyline_status_text(storyline.get("status"))]
    indexes = storyline.get("chapter_indexes") or []
    if indexes:
        pieces.append(f"第 {min(indexes)}–{max(indexes)} 章" if len(indexes) > 1 else f"第 {min(indexes)} 章")
    else:
        pieces.append("未关联章节")
    pieces.append(f"快照 v{int(storyline.get('current_snapshot_version') or 0)}")
    pending = int(storyline.get("pending_archive_count") or 0)
    if pending:
        pieces.append(f"{pending} 个批次待处理")
    return " · ".join(pieces)


def archive_diff_text(diff: dict[str, Any] | None) -> str:
    """归档差异摘要：新增 / 修正 / 废弃 / 未变。"""
    data = diff or {}
    return (
        f"新增 {int(data.get('added_count') or 0)} · "
        f"修正 {int(data.get('updated_count') or 0)} · "
        f"废弃 {int(data.get('discarded_count') or 0)} · "
        f"未变 {int(data.get('unchanged') or 0)}"
    )


def can_apply_archive(batch: dict[str, Any] | None) -> bool:
    """只有"待审核/过期/失败"的批次能确认（已归档的重复确认是幂等的，界面不给按）。"""
    status = str((batch or {}).get("status") or "")
    return status in {"needs_review", "stale", "failed"}


def archive_blocked_hint(batch: dict[str, Any] | None) -> str:
    """不能确认时给一句人话原因（含"基础快照过期"该怎么办）。"""
    batch = batch or {}
    status = str(batch.get("status") or "")
    if status == "applied":
        return f"这个批次已经归档为 v{int(batch.get('applied_snapshot_version') or 0)}"
    if status == "pending":
        return "归档任务还在排队"
    if status == "running":
        return "正在生成候选，稍等"
    if status == "stale":
        return "基础快照已过期，请先「重新生成」再确认"
    if status == "failed":
        return f"上一次失败：{batch.get('error') or '未知原因'}；可以重新生成"
    return ""


__all__ = [
    "ARCHIVE_STATUS_LABELS",
    "CANDIDATE_STATUS_LABELS",
    "EVENT_KIND",
    "FAILURE_TEXT",
    "OMIT_REASON_LABELS",
    "RUN_STATUS_LABELS",
    "SAVE_DIRTY",
    "SAVE_FAILED",
    "SAVE_IDLE",
    "SAVE_LABELS",
    "SAVE_SAVED",
    "SAVE_SAVING",
    "SECTION_LABELS",
    "STATE_DONE",
    "STATE_FAILED",
    "STATE_LABELS",
    "STATE_PREPARING",
    "STATE_RUNNING",
    "STORYLINE_STATUS_LABELS",
    "archive_blocked_hint",
    "archive_diff_text",
    "archive_status_text",
    "build_run_request",
    "can_apply_archive",
    "candidate_actions",
    "candidate_state",
    "candidate_status_text",
    "clamp_ratio",
    "describe_authorization",
    "diff_summary",
    "embedding_hint",
    "embedding_status_text",
    "event_kind",
    "failure_text",
    "format_args",
    "layout_mode",
    "omitted_reason_text",
    "plot_label",
    "run_status_text",
    "save_label",
    "section_label",
    "state_label",
    "storyline_headline",
    "storyline_status_text",
    "target_badge",
    "target_label",
    "tool_state",
    "word_delta_text",
]
