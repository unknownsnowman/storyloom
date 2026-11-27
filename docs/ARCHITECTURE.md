# 架构

## 1. 一句话

**桌面端只负责呈现与输入，服务端是唯一写入入口**；正文的每一次变化都是一版不可变修订，
模型只能**提议**候选，确认（落成新修订）永远是作者的动作。

## 2. 分层

```
desktop/  ──HTTP──▶  api/  ──▶  writing / agent / models / jobs  ──▶  storage/
（Qt 工作区）        （编解码）    （业务规则 + 事务边界）              （连接与模型）
electron/ ──IPC───▶  主进程 ──HTTP──▶（同一条 HTTP 路径，与 Qt 端共用后端与正文数据）
```

| 层 | 职责 | 不做什么 |
|---|---|---|
| `api/` | 解析请求、组装响应、错误序列化、SSE | 不写业务规则、不开事务 |
| `writing/` `agent/` `models/` `jobs/` | 业务规则与事务（自己 commit） | 不 import FastAPI、不 import Qt |
| `storage/` | 连接、会话、ORM 模型 | 不含业务判断 |
| `desktop/` | HTTP 客户端 + 展示纯函数 + Qt 面板 | 不直连数据库/服务层 |
| `electron/` | 主进程（唯一持有服务地址/令牌）+ preload（只暴露动作）+ React 渲染层 | 渲染层不直连网络、不知道 URL |

为什么桌面端走 HTTP 而不是同进程直调：规格要求"桌面端通过 HTTP 提交命令、通过 SSE 接收过程"，
且服务必须是**唯一**写入入口——两条并行写路径迟早会漂移。

## 2.1 模块来源标注（迁移 vs 新增）

本项目从旧项目 `novel-agent` **迁移**了一部分经过验证的实现（只搬代码，不做跨项目复制），
其余为本次新增。标注规则：**迁移** = 逻辑与旧项目基本一致，仅改包路径与少量语义；
**重写/新增** = 结构或行为在本项目中重新设计。

| 模块 | 来源 | 说明 |
|---|---|---|
| `core/{config,crypto,enums,errors,text}` | 迁移 | AES-256-GCM、错误契约、文本口径（UTF-16 工具为新加） |
| `storage/{base,session,vector}` | 迁移 + 新增 | 连接与 Base 迁移；`vector()` 列类型为新增（原项目未落地 pgvector） |
| `storage/models/{writing,model_config,agent}` | 迁移 | 三批模型基本沿用；`write_target_chapter_id`、`request_key` 等为本项目新增 |
| `storage/models/{candidates,runtime,jobs,memory,references}` | 新增 | 候选 / 运行事件 / 任务 / 记忆 / 资料域 |
| `writing/{structure,chapters}` | 迁移 | 卷章序号与乐观并发沿用；定稿、恢复、移动重编号为新增 |
| `writing/{candidates,diff,finalize}` | 新增 | 改稿候选、行级差异、定稿登记任务 |
| `models/{credentials,providers,client,ssrf}` | 迁移 | BYOK、SSRF 分级、OpenAI 兼容客户端；`resolve_model` 的本次临时选择为新增 |
| `agent/{intent,authorization}` | 迁移 | 意图规则与授权快照沿用 |
| `agent/{loop,events}` | 迁移 + 重写 | 循环骨架与事件契约迁移；"先发 tool.call 再等确认"、上下文组装、候选工具为新增 |
| `agent/{runs,context,run_log}` | 新增 | 幂等登记、冻结目标、上下文预算、事件落库与续读 |
| `agent/tools/*` | 迁移 + 重写 | 工具契约与注册表迁移；工具集改为"读 + 提议 + 应用候选" |
| `jobs/*` | 新增 | 后台任务调度、运行线程、handler 注册 |
| `memory/*` | 新增 | 锚点协议、资产/版本/证据、召回、抽取、交接 |
| `storyline/*` | 新增 | 故事线/章关联/不可变快照（M1）、归档批次与差异审核（M2）、剧情时点过滤（M3）、结案与长期沉淀（M4） |
| `models/policy.py` | 新增 | 「仅本地模型」的单一判定入口（对话 / 抽取 / 归档共用） |
| `references/*` | 新增 | 解析、分块、向量化端口、检索（RRF）、阅读与引用 |
| `api/*` | 迁移 + 重写 | 错误序列化与依赖迁移；路由/模型按新契约重写（候选、记忆、资料、任务） |
| `desktop/client.py`、`desktop/qt/*` | 重写 | 旧项目是同进程直调；本项目改为 HTTP + SSE 客户端（规格 §1 要求） |
| `desktop/presentation.py` | 迁移 + 新增 | 四态与文案迁移；目标解析、候选动作、向量化状态为新增 |
| `scripts/*`、`migrations/0004–0011` | 新增 | 验收脚本与本项目迁移 |

判断"该不该迁移"的标准：**验证过的纯逻辑优先迁移**（加密、SSRF、文本口径、意图规则），
**涉及交互或契约的重写**（写入目标、候选流程、桌面通信、事件重连）。

## 3. 数据模型（迁移 0001–0013）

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

## 8. 资料域（W4）

```
上传字节（原始 body 流式读）── sha256 ──┬─ 已有同哈希文档 ──▶ 只建库关联（不再解析/向量化）
                                        └─ 新文档 ──▶ 落盘 + 登记 ingest 任务（幂等键 = doc:<id>）
                                                          │ worker
                                                          ▼
                          解析（txt/md/docx 原生，pdf 需 pypdf）
                            → 规范化 → 分块（UTF-16 区间）→ 向量化（512 维）→ ready
```

| 表 | 作用 |
|---|---|
| `libraries` | 作品 1:1 资料库 |
| `documents` | 文档（用户内 `content_hash` 唯一 → 去重）、规范化原文、状态机、软删除期 |
| `library_documents` | 作品 ↔ 文档关联（跨作品共享；移除只影响关联） |
| `chunks` | 分块：`[start, end)` UTF-16 + `text_hash` + `embedding vector(512)` |
| `citations` | 引用四元组：文档 / 分块 / 章修订 / UTF-16 区间 + 摘录哈希 |

检索（`references/search.py`）：

```
过滤（本作品的库、关联未移除、文档未删、ready）
  ├─ 向量路：order by embedding <=> q，余弦相似度 < 0.12 的丢弃
  └─ 词法路：similarity(chunk.text, q)，< 0.05 的丢弃
融合：RRF（k=60）；同文档最多 2 条；空结果就是空
```

向量后端是**端口**（`references/embedding.py`）：`openai`（默认，任意 OpenAI 兼容
`/embeddings`）/ `local`（sentence-transformers + bge-small-zh，缺依赖时给安装提示）/
`fake`（仅测试：字符 bigram 哈希，确定性且有词法语义）。不可用时检索降级到纯词法，
响应里的 `mode` 会如实写 `lexical_only`——界面据此提示"语义检索未启用"。

## 9. 故事线域（M1–M5）

```
会话消息（可跨多个会话） + 章节修订
        │  ① 选来源（校验归属，原文快照进 archive_sources）
        ▼
jobs.archive_storyline（幂等键含 request_key）
        │  ② 模型只输出增量操作：add / update / discard
        │     服务端校验：章序现算、章 ID 必须在作品内、来源必须在本批次
        ▼
archive_batches.candidate（+ diff + problems，status=needs_review）
        │  ③ 作者逐条 accept / edit / reject
        ▼
storyline_snapshots（不可变，version+1）…… storylines.current_snapshot_version 指针
        │  ④ 新会话按目标章取用
        ▼
agent_runs（冻结 storyline_ids + plot_cutoff）→ 进度块进上下文（按剧情时点过滤）
```

| 表 | 作用 |
|---|---|
| `storylines` | 作品内标题唯一；`current_snapshot_version` 指针；结案冻结 `closed_snapshot_version` |
| `storyline_chapters` | 多对多（存稳定章 ID）：一章可属多条线，章重排不影响 |
| `storyline_snapshots` | 不可变条目：六分区 + 每条的剧情坐标与来源 |
| `archive_batches` / `archive_sources` | 候选、差异、审核记录；来源原文快照（旧消息不被后续改写影响） |

三个"必须是这样"的点：

- **候选不注入**：上下文只读快照，候选待在批次里 → "审核前不注入"是结构保证
- **不覆盖已确认版本**：确认时比对 `base_snapshot_version`，过期 `409 SNAPSHOT_STALE`
- **剧情时点先过滤**：`plot.chapter_index` / `reveal_at_chapter_index` 超过目标章就不送入，
  被省略的条目逐条记进 `context_sources`（`omitted_reason`）

细节见 `docs/STORYLINE.md`；接口见 `CONTRACTS.md` §10。

## 10. 未来阶段的落点

W5 已交付：`scripts/end_to_end.py`（端到端走查 + 数据状态报告）、`scripts/screenshots.py`
（界面截图证据）、`docs/RELEASE.md`（安装 / 备份 / 模型配置 / 真机清单）、
`docs/WALKTHROUGH.md`（六段代码追踪）。后续工作包（全双工、按任务分配模型、资料重排、
资产导出等）登记在 `docs/ROADMAP-W3-W5.md`。
