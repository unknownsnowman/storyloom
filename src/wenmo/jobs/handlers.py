"""任务 handler 注册表。

W0 只带一个 `echo`（测试与联调用）；真正的实现按阶段补：

| kind | 阶段 | 做什么 |
|---|---|---|
| `extract_assets` | W3 | 定稿正文 → 短锚点 → 实体/关系/事件/规则/伏笔候选 |
| `ingest_document` | W4 | 上传文档 → 解析 → 分块 → 向量化 |
| `cleanup_documents` | W4 | 软删除到期 → 物理清理 → 删除回执 |
| `archive_storyline` | M2 | 选中消息 + 章修订 → 故事线进度候选（等作者审核） |

任务保持待处理状态，直到支持该任务类型的 worker 领取。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy.orm import Session

from wenmo.memory.extract import handle_extract_job
from wenmo.references.documents import handle_cleanup_job, handle_ingest_job
from wenmo.storage.models.jobs import Job, JobKind
from wenmo.storyline.archive import handle_archive_job
from wenmo.writing.book_analysis import handle_analysis_job


def echo_handler(session: Session, job: Job) -> Mapping[str, Any]:
    """最小 handler：只把 payload 回显成结果（联调任务状态用）。"""
    return {"stage": "done", "echo": job.payload, "idempotency_key": job.idempotency_key}


HANDLERS: dict[str, Any] = {
    "echo": echo_handler,
    # W3：定稿 → 抽取资产候选（按 (chapter, revision) 幂等登记）
    JobKind.extract_assets: handle_extract_job,
    # W4：文档入库（解析 → 分块 → 向量化）与到期清理
    JobKind.ingest_document: handle_ingest_job,
    JobKind.cleanup_documents: handle_cleanup_job,
    # M2：故事线归档（生成候选快照，审核通过才写入）
    JobKind.archive_storyline: handle_archive_job,
    JobKind.analyze_book: handle_analysis_job,
}


__all__ = ["HANDLERS", "echo_handler"]
