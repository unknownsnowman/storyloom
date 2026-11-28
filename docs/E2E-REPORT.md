# 端到端走查报告

> 生成时间：2026-11-28 16:42（脚本：`scripts/end_to_end.py`）
> 全程通过 HTTP 打接口，与桌面端走同一条路径；模型与向量化用本地假服务。

## 链路

| # | 环节 | 结果 |
|---|---|---|
| 1 | 服务就绪 | version=0.1.0 env=test |
| 2 | 配置模型 | 凭据 端到端验收（local）→ 默认 mock-model-small |
| 3 | 新建作品与目录 | 1 卷 / 2 章，全局序号 [1, 2] |
| 4 | 写入正文 | revision=1，34 字 |
| 5 | 再写一版 | revision=2 |
| 6 | 并发写被拒 | 409 STALE_REVISION |
| 7 | 版本差异 | +2 / -2 行 |
| 8 | 恢复旧稿 | 历史 [2, 1] → 恢复后 revision=3（产生新修订） |
| 9 | 定稿 | status=final，抽取任务 True |
| 10 | 抽取设定候选 | 任务 ok，新建 3 条 / 证据 3 条 / 丢弃 0 |
| 11 | 审核设定 | 实体·断剑 证据「他把断剑放在桌上」→ confirmed |
| 12 | 上传资料并入库 | 任务 ok，状态 ready，1 块 |
| 13 | 重复上传去重 | deduped=True，job=无 |
| 14 | 检索资料 | 模式 vector_lexical，命中 1 条，首条「雨夜设定.md 0–77」 |
| 15 | 建立引用并核对 | ok=True，摘录「# 雨夜设定（走查批次 046afd…」 |
| 16 | 窗口化阅读 | 窗口 0–77 / 全文 77，高亮 [0, 77] |
| 17 | Agent 运行 | 状态 finished，意图 write_content，事件 6 条（seq [1, 2, 3, 4, 5, 6]） |
| 18 | 改稿候选 | proposed，基础 r4，字数 56 → 74 |
| 19 | 确认写入 | revision=5；重复确认 already_applied=True |
| 20 | 上下文来源 | 1 条：asset/entity/断剑 |
| 21 | 交接快照 | 已生成（42 字草稿，1 轮） |
| 22 | 最终状态 | {"project_id": "a0c9ef9f-b287-42c1-99b2-6b512ea75610", "chapters": 2, "total_word_count": 74, "asset_queue": {"conflict": 0, "missing_evidence": 0, "candidate": 2, "needs_review": 0, "confirmed": 1}, "library": {"documents": 1, "chunks": 1}, "jobs": [{"kind": "ingest_document", "status": "ok"}, {"kind": "extract_assets", "status": "ok"}], "handoff_id": "28e1e378-fe53-45b1-9c75-d8181a19e582"} |

## 结束时的数据状态

```json
{
  "project_id": "a0c9ef9f-b287-42c1-99b2-6b512ea75610",
  "chapters": 2,
  "total_word_count": 74,
  "asset_queue": {
    "conflict": 0,
    "missing_evidence": 0,
    "candidate": 2,
    "needs_review": 0,
    "confirmed": 1
  },
  "library": {
    "documents": 1,
    "chunks": 1
  },
  "jobs": [
    {
      "kind": "ingest_document",
      "status": "ok"
    },
    {
      "kind": "extract_assets",
      "status": "ok"
    }
  ],
  "handoff_id": "28e1e378-fe53-45b1-9c75-d8181a19e582"
}
```

## 覆盖到的验收点

| 验收 | 在哪一步 |
|---|---|
| W1-01/02 卷章、修订、恢复旧稿 | 新建作品与目录 / 修订历史 + 恢复旧稿 |
| W1-06/07 提议候选 → 预览 → 确认 | Agent 运行 / 改稿候选 / 确认写入 |
| W2 可靠运行（幂等冲突、事件序号、上下文来源） | 并发写被拒 / Agent 运行 / 上下文来源 |
| W3 抽取 → 审核 → 交接 | 定稿 → 抽取 → 审核 / 上下文来源 / 交接快照 |
| W4 去重、检索、引用回跳、窗口阅读 | 上传资料并入库 / 重复上传去重 / 检索资料 / 建立引用并核对 / 窗口化阅读 |
