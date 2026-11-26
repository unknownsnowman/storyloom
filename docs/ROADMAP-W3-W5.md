# 后续路线：W3 / W4 / W5

W0–W2 已交付（见 `docs/ACCEPTANCE.md`）。下面是按工作清单往下走的**具体任务与落点**，
每一条都写清"改哪里、怎么验"，避免下一轮重新摸索。

## W3 · 跨对话与作品记忆

**目标**：作者可以交接工作、审核设定并跨会话使用；旧证据的语境变化会触发复核。

| # | 任务 | 落点 | 验收方式 |
|---|---|---|---|
| ✅ W3-1 | 「新建对话」按相关性使用**已确认**作品事实 | `agent/context.py` 增加 asset 来源（`kind="asset"`），只取 `status=confirmed` 且有有效证据的 | 新会话问"主角叫什么"，运行详情里 context_sources 出现该资产 |
| ✅ W3-2 | 「从此处继续」保存**可移除**的交接快照，记录旧会话与位置 | 新表 `handoffs(id, project_id, from_session_id, upto_run_id, summary, created_at)`；`agent_sessions.handoff_id` | 建交接 → 新会话首条上下文含摘要；移除后不再出现；**不传递写入授权** |
| ✅ W3-3 | 定稿按修订幂等创建抽取任务 | 已就绪：`writing/finalize.py` + `jobs` 表；只需在 `jobs/handlers.py` 注册 `extract_assets` | 同一版重复定稿只有一条任务（已覆盖），实现后任务变 `ok` |
| ✅ W3-4 | 短锚点协议：模型只给 ≤40 字连续原文，服务端定位并算 UTF-16 区间 + `excerpt_hash` | `core/text.py::utf16_slice/excerpt_hash` 已就绪；新增 `memory/anchors.py` | 抽取结果里每条证据都有 `(revision, start, end, excerpt_hash)`，重定稿后重验 |
| ✅ W3-5 | 实体 / 关系 / 事件 / 规则 / 伏笔 + 候选审核 + 证据回溯 + 冲突裁决 + 版本历史 | 新表 `assets / asset_versions / asset_evidence / asset_conflicts`；`memory/` 域；`desktop/qt/panels.py::ReviewPanel` 接真数据 | 三栏审核：队列分组（冲突/待补证据/待审核）、字段编辑、证据原文高亮 |
| ✅ W3-6 | 精确匹配优先（实体名、别名、章节）再用语义召回 | `memory/recall.py` | 召回结果里精确命中排在语义命中之前，且带来源 |
| ✅ W3-7 | 失去全部有效证据的资产 → `needs_review` | 重定稿钩子里做重验 | 改掉引用段落 → 资产进入待复核并给出原因 |

## W4 · 资料库（✅ 已完成，见 `wenmo/references/` + `0010_references`）

**目标**：资料可查、可读、可核验引用；共享与删除都安全。

| # | 任务 | 落点 | 验收方式 |
|---|---|---|---|
| ✅ W4-1 | 作品 1:1 资料库、同用户文档按内容哈希去重、跨作品共享关联 | 新表 `libraries / documents / library_documents`；`references/` 域 | 重复上传只向量化一次；两个作品共享同一文档 |
| ✅ W4-2 | TXT/MD/DOCX 流式上传（PDF 需可选依赖 pypdf）、进度、配额、失败重试 | `jobs/handlers.py::ingest_document` + `references/parsers/` | 上传 → 阶段（解析/分块/向量化）→ 失败可重试 |
| ✅ W4-3 | 规范化原文、分块版本、UTF-16 区间 | `documents.normalized_text`、`chunks(version, start, end, text, hash)` | 分块区间拼回原文一致 |
| ✅ W4-4 | 向量化端口（openai 端点 / local bge / fake 测试替身）（`bge-small-zh-v1.5`，512 维） | `references/embedding.py`（复用 `novel-agent-infra/models/`） | 单库 3 万 chunk 精确检索 p95 ≈ 95 ms（Spike S2 结论） |
| ✅ W4-5 | pgvector + pg_trgm：先过滤再检索、RRF 融合、同文档限流、空结果 | `references/search.py`（SQL 走原生 vector/trgm） | 10 万 chunk 起评估 HNSW，20 万为硬上限 |
| ✅ W4-6 | 可定位阅读、窗口化续读、摘录高亮、引用四元组校验 | `api/routes/references.py` + `desktop/qt/panels.py::ReaderPanel` | 引用能回跳原文并高亮；来源撤回显示可辨识状态 |
| ✅ W4-7 | 软删除 30 天、共享安全清理、删除回执 | `jobs/handlers.py::cleanup_documents` | 删一个共享关联后其它作品仍可读；30 天后 GC |

## W5 · 发布与学习材料（✅ 已完成：`docs/RELEASE.md` / `WALKTHROUGH.md` / `E2E-REPORT.md` / `screenshots/`）

| # | 任务 | 产出 |
|---|---|---|
| ✅ W5-1 | 端到端走查：新建作品 → 写作 → 修订 → 资料引用 → 资产审核 | 一份截图 + 数据状态记录（`docs/ACCEPTANCE.md` 增加一节） |
| ✅ W5-2 | 真机验证（自动部分：截图 + Qt 用例；人工部分见 RELEASE §5）：桌面拖放、多屏浮窗恢复、键盘访问、错误反馈、1440×900 与窄窗口、高 DPI、长文本流式渲染 | 实测清单（代码已有屏幕夹紧与窄窗折叠，缺真机验证） |
| ✅ W5-3 | 安装说明、数据库与主密钥备份、模型配置、验收报告 | `docs/SETUP.md` 补备份章节 + `docs/RELEASE.md` |
| ✅ W5-4 | 学习路径：按「任务创建 → 上下文 → 工具循环 → 确认 → 数据库提交 → SSE」追踪一次改稿 | `docs/WALKTHROUGH.md`（带真实代码位置） |
| ✅ W5-5 | 登记后续工作包（见下）：全双工、按任务自动分配模型、资料重排、资产跨作品导出 | 本文件追加"后续工作包"小节 |

## W4 遗留

| 项 | 说明 |
|---|---|
| PDF 解析 | 需要 `pypdf`（离线环境装不上）；当前明确失败 + 提示。装依赖后无需改代码 |
| 本地 bge 向量化 | 需要 `sentence-transformers` + torch；当前用 OpenAI 兼容端点或测试替身 |
| HNSW 索引 | 规格是"10 万 chunk 起评估"，现在精确排序；需要用真实数据量做一次评估再决定 |
| 流式上传的进度 | 服务端边读边算哈希，但界面还是"上传中 → 列表刷新"；细粒度百分比未做 |

## 顺手要补的技术债

| 项 | 说明 |
|---|---|
| 真流式输出 | 现在一次 `text.delta`；契约已按多次设计，前端无需改 |
| 桌面端截图/像素验收 | 需要 playwright 或 Qt 截图基线；当前用 offscreen 冒烟 + 人工走查 |
| `run_events` 归档 | 长期运行会堆积；加一个按 run 终态 7 天后归档的任务 |
| 前端 DOM 自动化 | W5 走查可先用 `QT_QPA_PLATFORM=offscreen` + `grab()` 截图对比 |
| 依赖离线化 | 本机 `uv` 缓存缺 PySide6 等 wheel；换机器时用 `uv sync` 或复制 `.venv` |

## 后续工作包（W5-5 登记，各自独立可验收）

| # | 工作包 | 为什么独立 | 起点 |
|---|---|---|---|
| P1 | **全双工对话**：运行中可插话 / 追加指令 | 需要重新设计 run 的生命周期与事件语义，不是加个接口 | `agent/loop.py` 的每轮状态检查 + `run_events` 增加 `instruction` 事件 |
| P2 | **按任务自动分配模型** | 现在 `resolve_model(task)` 已有签名但 V1 恒返回默认；需要真实评测与回退策略 | `models/credentials.py::resolve_model` 的 `TaskKind` 分支 |
| P3 | **资料重排（rerank）** | 需要在 RRF 之后再加一层模型重排，成本与延迟要单独评估 | `references/search.py` 的融合之后 |
| P4 | **资产跨作品导出** | 涉及设定集格式、冲突合并与许可，属于产品设计题 | `memory/assets.py::detail` + 新导出器 |
| P5 | 真流式输出 + 取消在途请求 | 契约已按多次 `text.delta` 设计，前端不用改 | `models/client.py` 改流式解析 |
| P6 | PDF 解析与本地 bge 向量化 | 只差依赖（`pypdf` / `sentence-transformers`），代码路径已留好 | `references/parsers.py::_parse_pdf`、`references/embedding.py::_local_vectors` |
| P7 | HNSW 索引评估 | 规格要求"10 万 chunk 起评估"，需要真实数据量 | `migrations/` 新迁移 + `references/search.py` |
