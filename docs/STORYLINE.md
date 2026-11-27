# 故事线与会话归档（M1–M5 · 已实现）

> 需求来源：`docs/小说记忆与故事线归档-实施方案.md`
> 本文写"落地成什么样、为什么这样做、怎么验证"；接口细节见 `CONTRACTS.md` §10，验收明细见 `ACCEPTANCE.md` §M。

## 1. 一句话

每部作品有独立的记忆空间：**全书记忆**（已有资产）长期维护，**故事线**随篇章推进、
结案后冻结；作者把分散在多个会话的消息归档到同一条线，审核成不可变快照，
新会话按目标章的**剧情时点**取用其中进度。

## 2. 数据模型（迁移 `0012_storyline` / `0013_storyline_context`）

```
projects ─┬─ storylines ─┬─ storyline_chapters ── chapters   （多对多，存稳定章 ID）
          │              ├─ storyline_snapshots               （不可变，version 单调）
          │              └─ archive_batches ─┬─ archive_sources（消息 / 章修订 + 原文快照）
          │                                 └─(source_batch_id)▶ storyline_snapshots
          └─ agent_sessions.storyline_id / agent_runs.storyline_ids + plot_cutoff_chapter_index
```

| 表 | 关键列 | 说明 |
|---|---|---|
| `storylines` | `project_id`、`title`、`status`、`current_snapshot_version`、`closed_snapshot_version` | 标题**作品内唯一**（`uq_storylines_project_title`）：两部作品可以同名而互不可见 |
| `storyline_chapters` | `storyline_id`、`chapter_id`、`scene_order` | 存 UUID：章重排只改 `chapters.global_index`，关联不动 |
| `storyline_snapshots` | `version`、`base_version`、`entries`(jsonb)、`source_batch_id` | **只有插入**；`storylines.current_snapshot_version` 只是指针 |
| `archive_batches` | `base_snapshot_version`、`candidate`(jsonb)、`review`(jsonb)、`status`、`applied_snapshot_version` | 候选/审核/来源都留痕；`(kind, idempotency_key)` 幂等 |
| `archive_sources` | `kind`、`message_id`/`chapter_id`、`revision`、`excerpt`、`chars` | **归档当时的原文**也存一份，来源后来被改写/删除都不影响归档内容 |

快照条目（`entries`）的形状：

```json
{"key": "断剑来自北境", "section": "happened", "section_label": "已发生",
 "title": "...", "detail": "...",
 "plot": {"chapter_id": "...", "chapter_index": 2, "scene_order": 0,
          "known_at_chapter_index": 2, "reveal_at_chapter_index": null},
 "plot_complete": true, "sources": [{"kind": "message", "id": "...", "excerpt": "..."}]}
```

`section` 六分区：`happened`（已发生）/ `decided`（已决定待写）/ `alternative`（备选）/
`discarded`（已废弃）/ `open`（未解决）/ `next_step`（下一步）。

## 3. 两类时间必须分开

| 时间 | 存在哪 | 回答什么 |
|---|---|---|
| 归档时间 | `archive_batches.created_at`、`storyline_snapshots.created_at` | 什么时候记下的 |
| 剧情坐标 | 条目的 `plot`（章 ID + 归档时章序 + 场景序号 + 获知/揭晓位置） | 第几章、什么场景能用 |

`plot.chapter_index` 记的是**归档当时**的章序（史实）；判断"现在算第几章"时用 `chapter_id`
回查 `chapters.global_index`。章重排后两者不一致 → `GET /api/storylines/{id}/plot-check`
把受影响的条目列出来交作者复核（快照不可变，所以不改历史，只提示）。

## 4. 归档流程（M2）

```
① 选来源   POST /api/storylines/{id}/archives {message_ids[], chapter_revisions[], request_key?}
           → 校验归属（消息必须属于本作品的会话、章必须属于本作品，否则 422 ARCHIVE_SOURCE_INVALID）
           → 来源原文快照进 archive_sources → 建批次 → 登记 jobs.archive_storyline（幂等）
② 生成候选 worker：读基础快照 + 来源 + 章节清单 → 模型只输出增量操作（add/update/discard）
           → 服务端校验：章序按 global_index 现算、章 ID 必须在作品内、来源必须在本次选中清单里
           → 合并成"下一版完整条目" + problems + diff → 批次 status=needs_review
③ 差异审核 GET /api/archive-batches/{id}：added / updated / discarded / unchanged + problems + sources
④ 作者确认 POST /api/archive-batches/{id}/apply {decisions[], note?}
           → 逐条 accept / edit / reject（没点名的按接受）
           → 行锁内校验 base_snapshot_version 仍是最新，否则 409 SNAPSHOT_STALE（一个字都不写）
           → 追加快照并切指针；重复确认返回同一版本（already_applied）
```

三条硬约束：

1. **候选不是事实**：上下文只读 `storyline_snapshots`，候选存在 `archive_batches.candidate`，
   所以"审核前不注入"是结构保证，不靠自觉
2. **不覆盖已确认版本**：`SNAPSHOT_STALE` 时批次留成 `stale`，重新生成（`/retry`）后才可确认
3. **模型给不了坐标就进待确认**：`chapter_index` 一律服务端算，不信模型给的数字

## 5. 新会话接续（M3）

`agent_runs.storyline_ids` + `plot_cutoff_chapter_index` 在**登记运行时冻结**（冻结的是"用哪几条线"，
快照版本在组装上下文时现读，并写进 `context_sources`）。

选线：`agent_sessions.storyline_id`（显式，含已结案）> 目标章关联的**进行中**线（可多条）> 不用。

按目标章过滤（`storyline/context.py`）：

| 情况 | 处理 |
|---|---|
| 条目没有剧情坐标 | 不注入，记 `missing_plot_position` |
| `plot.chapter_index > 目标章` | 不注入，记 `after_target` |
| `reveal_at_chapter_index > 目标章` | 不注入，记 `revealed_after_target`（剧透保护） |
| `discarded` | 永不注入 |
| 其余 | 注入，顺序 已发生 → 下一步 → 已决定 → 未解决 → 备选，预算 1800 token 内 |

被省略的条目逐条进 `context_sources`（`included=false` + `omitted_reason`），运行详情能回看。
`context_sources.metadata.storyline` 记录本次的 `storyline_ids / storyline_versions / plot_cutoff / omitted`。

写历史章节时同理：目标章 = 那一章，目标之后的事实与揭晓默认不送入；
作者明确要求回看/规划时，可以在对话里点明（模型拿到的是同一份数据，只是过滤口径由目标章决定）。

## 6. 结案与长期沉淀（M4）

- **结案** `POST /api/storylines/{id}/close`：冻结 `closed_snapshot_version`、`closed_at`；
  之后归档被拒（409 `STORYLINE_CLOSED`）、默认召回不再加载；重复结案幂等
- **查阅** `GET /api/storylines/{id}/close-preview`：冻结内容 + 可提成全书资产的条目 + 坐标漂移
- **重新开启** `POST /api/storylines/{id}/reopen`：从**冻结版派生**下一版（新 version，内容一致），
  冻结版本身永不修改；重新开启后才能继续归档
- **全书资产候选**：`close{promote:true}` 把 `happened/decided/next_step/open` 条目提成
  `assets` 的**候选**（`happened→event`，其余 `foreshadow`）；证据只从正文定位，
  定位不到就仍然建候选但不带证据（进"待补证据"队列）。**仍需 `/api/assets/{id}/confirm` 独立确认**
- **证据复核**：源章节重新定稿时按既有 `anchors.revalidate_chapter_evidence` 规则重验；
  章重排导致的坐标漂移用 `plot-check` 提示

## 7. 接口一览（详见 `CONTRACTS.md` §10）

| 方法 | 路径 |
|---|---|
| GET/POST | `/api/projects/{id}/storylines` |
| GET/PATCH/DELETE | `/api/storylines/{id}` |
| POST/DELETE | `/api/storylines/{id}/chapters[/{chapter_id}]` |
| GET | `/api/storylines/{id}/snapshots[/{version}]` |
| POST/GET | `/api/storylines/{id}/archives` |
| GET | `/api/archive-batches/{id}` |
| POST | `/api/archive-batches/{id}/apply` · `/retry` |
| GET | `/api/storylines/{id}/close-preview` · `/plot-check` |
| POST | `/api/storylines/{id}/close` · `/reopen` |
| POST | `/api/agent/sessions/{id}/storyline`（显式选线 / 移除） |

## 8. 桌面端

| 位置 | 做什么 |
|---|---|
| 「作品记忆」面板（`dock.storyline`） | 左：进行中 / 已结案分组；中：说明、关联章节、快照版本、未解决与下一步；右：归档批次与快照历史；按钮：归档 / 结案预览 / 结案 / 重新开启 |
| Agent 面板 | 目标章旁边显示当前故事线（未选时写"按目标章自动加载"），可选线 / 移除；「归档到故事线」 |
| 归档对话框 | 勾消息 →（可选）勾章节修订 → 选线或新建 → **确认页**列出目标线 / 来源数 / 章节范围 → 提交 |
| 候选审核对话框 | 左：新增/修正/废弃分组；中：逐条勾选（取消=拒绝）+ 可编辑标题说明；右：来源清单与原文；底部问题清单 |

## 9. 复现与验收

```cmd
:: 假模型端到端（15 步，自己建数据自己清理）
D:\文墨\wenmo\.venv\Scripts\python.exe scripts\verify_storyline.py

:: 真实模型（先配好默认模型；缺模型退出码 2 = 待验）
D:\文墨\wenmo\.venv\Scripts\python.exe scripts\verify_real_storyline.py

:: M1–M5 阶段验收门禁
D:\文墨\wenmo\.venv\Scripts\python.exe scripts\acceptance.py --phase m5
D:\文墨\wenmo\.venv\Scripts\python.exe scripts\acceptance.py --all
```

走查报告：`docs/STORYLINE-E2E.md`（含误归类 / 缺失 / 冲突的实测记录）。

## 10. 已知限制（首版有意为之）

| 限制 | 原因 / 后续 |
|---|---|
| 一个运行至多用到"目标章关联的多条线 + 显式选中的一条"，不做全文语义检索式选线 | 方案 §5.3 明确先按实体名/别名/章节/关联找候选；向量选线留到后续 |
| 归档提示词一次调用出全部增量（不逐条追问） | 一次确认一条线可控成本；条目数上限 120 |
| 条目没有坐标就不注入（不猜） | "缺坐标的条目进入待确认"是方案 §2 的要求 |
| 结案提资产用固定映射（happened→event，其余→foreshadow），不调用模型分类 | 宁可让作者在资产审核里改类型，也不让模型替作者决定"这是什么" |
| 已结案线只有显式选中才参与，不参与自动加载 | 方案 §2「停止常规召回」 |
| `plot-check` 只提示、不自动改快照 | 快照不可变；要不要作废条目是作者的决定 |
| 桌面端暂不做"跨会话一次勾多个会话的消息" | 服务端与客户端都已支持多会话 id，界面先按"当前会话"起见（第二次归档会把另一会话的消息带上同一条线） |
