# 架构

## 1. 一句话

**桌面端只负责呈现与输入，服务端是唯一写入入口**；正文的每一次变化都是一版不可变修订，
模型只能**提议**候选，确认（落成新修订）永远是作者的动作。

## 2. 分层

```
desktop/  ──HTTP──▶  api/  ──▶  writing / agent / models / jobs  ──▶  storage/
（Qt 工作区）        （编解码）    （业务规则 + 事务边界）              （连接与模型）
```

| 层 | 职责 | 不做什么 |
|---|---|---|
| `api/` | 解析请求、组装响应、错误序列化、SSE | 不写业务规则、不开事务 |
| `writing/` `agent/` `models/` `jobs/` | 业务规则与事务（自己 commit） | 不 import FastAPI、不 import Qt |
| `storage/` | 连接、会话、ORM 模型 | 不含业务判断 |
| `desktop/` | HTTP 客户端 + 展示纯函数 + Qt 面板 | 不直连数据库/服务层 |

为什么桌面端走 HTTP 而不是同进程直调：规格要求"桌面端通过 HTTP 提交命令、通过 SSE 接收过程"，
且服务必须是**唯一**写入入口——两条并行写路径迟早会漂移。

## 3. 数据模型（迁移 0001–0008）

```
projects ─┬─ volumes ─┬─ chapters ─┬─ chapter_revisions   （不可变正文版本）
          │           │            └─ chapter_candidates  （改稿候选）
          │           └─ (finalized_revision 记"哪一版被定稿")
          ├─ agent_sessions ─┬─ agent_messages
          │                  └─ agent_runs ─┬─ tool_calls
          │                                ├─ run_events      （事件日志，重连用）
          │                                └─ (target_chapter_id / target_base_revision 冻结)
user_credentials ─── user_models
jobs                    （后台任务：抽取 / 文档入库 / 清理）
```

关键约定：

- 正文只在 `chapter_revisions`；`chapters.current_revision` 只是指针
- `chapter_candidates.base_revision` 是候选的**依据版本**；应用时若
  `chapters.current_revision != base_revision` → `409 CANDIDATE_STALE`，不写一个字
- `agent_sessions.chapter_id` = 正在浏览的章；`write_target_chapter_id` = 固定的写入目标；
  发起运行时把目标**冻结**进 `agent_runs.target_chapter_id`
- `agent_runs.request_key` 会话内唯一（幂等），`request_fingerprint` 是请求内容指纹

## 4. 一次改稿的完整链路

```
① 作者在编辑器里选中正文 → 「让 Agent 改写」
      → 桌面端把选区换算成 UTF-16 区间，作为显式引用带上
② POST /api/agent/runs
      {session_id, message, request_key, target_chapter_id, references[], model_name?}
      → 校验引用预算（超了 422 REFERENCE_TOO_LONG）
      → 冻结写入目标与 base_revision
      → 解析意图 → 算授权快照 → 落 agent_runs.authorization
      → 幂等：同 key 同内容返回原 run；同 key 不同内容 409；会话有活跃 run → 409 SESSION_BUSY
      → 起后台线程（jobs/runner.py）跑循环，立刻返回 run_id
③ 循环（agent/loop.py）
      → 组上下文（预算内近期完整轮次 + 显式引用，记 context_sources）
      → 只把 allowed_tool_specs 交给模型
      → tool.call 事件先发（界面才能显示"等待确认"）
      → 授权闸门 → always_confirm 才等确认 → 执行 handler
      → tool.result 事件 + tool_calls 留痕
④ SSE（GET /api/agent/runs/{id}/stream?after=N）
      → 只 tail `run_events`：先重放历史，再等新事件，终态即结束
      → 客户端断开不影响运行；重连带 last seq 续读
⑤ 候选（chapter_propose → chapter_candidates）
      → 只有 display 预览进对话流，正文在编辑器里看
⑥ 确认（POST /api/candidates/{id}/apply）
      → 锁章行 → 三方版本校验 → 写新修订 + 候选置 applied（同一事务）
      → 重复确认返回同一 applied_revision（幂等）
⑦ 留痕（GET /api/agent/runs/{id}/result）
      → 这一次改了哪几版正文、产生/应用了哪些候选、还有哪些工具在等确认
```

## 5. 为什么这样设计（几个反复踩的点）

| 设计 | 原因 |
|---|---|
| 候选与正文分离 | "AI 提议"和"作者写定"必须在数据上可区分；否则无法回答"这版是谁改的" |
| 应用候选时锁章行 + 校验 base_revision | 并发修改不能被旧候选覆盖（W1 验收点） |
| 事件落库 + tail | 断线重连不能靠内存流；重启后还要能核对"跑到哪一步" |
| `tool.call` 先于确认发出 | 否则界面等事件、循环等确认 → 死锁（实测踩到） |
| 状态一律用**独立会话**重读 | SQLAlchemy identity map 会返回旧对象，永远看不到别的请求写的停止/确认 |
| 运行在后台线程 | 一次运行可能等确认 120 秒；不该占住 HTTP 连接，也不该被客户端断线杀掉 |
| 上下文来源落库 | "凭什么这么答"要能回看（W2 可审计） |
| 显式引用超预算直接 422 | 静默截断会让模型答非所问，作者还以为是模型笨 |
| 定稿按 `(chapter, revision)` 幂等登记任务 | 重复点定稿不能重复消耗模型调用 |

## 6. 桌面工作区

- `QMainWindow` + `QDockWidget`，面板 id 稳定：`dock.catalog / dock.agent / dock.editor /
  dock.reader / dock.review / dock.jobs`
- 默认布局：目录 180px | 对话约 36% | 正文其余；底部三个面板叠放、默认收起
- 布局存 `QSettings`（state + geometry + 可见性）；恢复时把浮窗夹回当前屏幕
- 窄窗口（< 1080）自动折叠目录；变宽后还回来
- 键盘：`Alt+1..6` 显示/聚焦面板、`Ctrl+Shift+L` 恢复默认布局、`Ctrl+Return` 发送、
  `Ctrl+Shift+S` 保存正文、`Ctrl++/-` 调正文字号
- 主题色集中在 `desktop/qt/style.py`；QSS 只写 Qt 支持的属性（字体走 `QFont`）

## 7. 记忆域（W3）

```
章节定稿(finalized_revision) ──登记任务(幂等 key=chapter:revision)──▶ jobs
                                                                     │ worker 领取
                                                                     ▼
                   ① 重验这一章旧证据（正文可能被改过）
                   ② 模型按 JSON 输出候选（只给 ≤40 字锚点）
                   ③ 服务端定位锚点 → (revision, start, end, excerpt_hash)
                   ④ 落成候选 / 新版本（同名同类型只有一个资产）
                                                                     │
                              作者审核：确认 / 拒绝 / 冲突裁决 ◀──────┘
                                                                     │
                              只有 confirmed + 有效证据 → 参与写作 ◀──┘
```

| 表 | 作用 |
|---|---|
| `assets` | 作品级资产，`(project_id, kind, name)` 唯一；`status ∈ candidate/confirmed/rejected/needs_review` |
| `asset_versions` | 资产的每一版说法（`fields` jsonb + `summary`） |
| `asset_evidence` | 证据：`(chapter_id, revision, start, end, excerpt_hash, anchor, valid)` |
| `handoffs` | 交接快照（`from_session_id` / `upto_run_id` / `removed_at`） |

三个"必须是这样"的点：

- **锚点协议**：模型只指认"≤40 字连续原文"，区间与哈希由服务端算（让模型数偏移必错）
- **重验**：重新定稿后逐条比对区间哈希 → 命中则前移版本；不命中但锚点仍能找到则更新区间；
  都失败则 `valid=false`，资产失去全部有效证据 → `needs_review`
- **交接不传授权**：`agent_sessions.handoff_id` 只影响上下文；新会话的意图与授权仍由它自己
  那句话重新解析（`test_handoff_carries_context_not_write_grant` 守住这条）

召回顺序（`memory/recall.py`）：精确名/别名 → 证据落在目标章节 → `pg_trgm` 相似度补。
第三步在 W4 会换成向量检索，`recall()` 的签名不变。

## 8. 未来阶段的落点

- W4 资料库：`wenmo/references/`（文档、分块、检索、引用）+ `jobs` 里注册 `ingest_document` /
  `cleanup_documents` handler
- 只需**注册 handler** 与新增域模块，现有表结构（`jobs` 已带 `idempotency_key`）与运行链路不用改
