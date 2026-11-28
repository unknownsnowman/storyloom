# 阶段验收记录

> 当前：**W0 17/17 · W1 5/5 · W2 全通过 · W3 6/6 · W4 6/6 · W5 3/3（+ 人工清单） = 38/38**
> 复跑：`.venv\Scripts\python.exe scripts\acceptance.py --all`
> 功能行为由 pytest 覆盖，工程门禁与真实进程由 acceptance 脚本覆盖；两者都过才算通过。

## W0 · 基础（17 / 17）

| 项 | 内容 | 证据 |
|---|---|---|
| W0-01 | 缺 `SECRET_ENCRYPTION_KEY` 时进程拒绝启动 | 子进程 `import wenmo.api.app` → 退出码 1，报 `secret_encryption_key` |
| W0-01b | 服务能启动并响应 `/healthz` | 真实 `python -m wenmo.api --port 18761` → `200 {"status":"ok","version":"0.1.0"}` |
| W0-02 | 迁移幂等 | `upgrade head → downgrade base → upgrade head` 三步均 0 |
| W0-02b | 模型与迁移无漂移 | `alembic check` → `No new upgrade operations detected` |
| W0-02c | 迁移后表齐全 | 14 张表（含 `chapter_candidates / run_events / jobs`） |
| W0-03 | `ruff check` | All checks passed |
| W0-03b | `ruff format --check` | 105 files already formatted |
| W0-04 | `mypy src/wenmo`（strict） | Success: no issues found in 76 source files |
| W0-05 | 错误体统一 `{code,message,context}` | 非法 id / 未知路由 / 参数校验三条路径都是同一形状 |
| W0-06 | 运行事件顺序契约 | `validate_event_order` 对合法序列返回 `[]`、对非法序列给出问题 |
| W0-06b | 事件落库 + 按 seq 续读 | 写两条事件后 `read_events(after=1)` → `[2]` |
| W0-07 | 假模型可脚本化 | `/v1/models` 200、`/v1/chat/completions` 200、脚本消费 1 次 |
| W0-08 | 桌面壳能起来 | offscreen 构造真实窗口，6 个稳定面板 id |
| W0-09 | 布局保存 → 新窗口恢复 | 关闭 `dock.catalog`、开 `dock.jobs` 后保存，新窗口可见性一致 |
| W0-10 | 单元 + 集成用例全绿 | `155 passed` |
| W0-11 | Qt 工作区用例（独立进程） | `8 passed`（`RUN_QT_TESTS=1`） |
| W0-12 | 数据跨进程持久化 | 进程 A 写正文 → 进程 B 读到 1 版修订与正文内容 |

## W1 · 写作闭环（5 / 5）

| 项 | 内容 | 证据 |
|---|---|---|
| W1-01/02 | 卷章、人工编辑、历史差异、恢复旧稿、定稿、选区定位 | `test_writing_flow.py` 4 项：两候选→选一→确认→恢复；过期候选不覆盖；UTF-16 选区；定稿按修订幂等 |
| W1-06/07 | 运行链路（提议 → 确认 → 应用） | `test_agent_flow.py` 6 项：候选端到端、越权拒绝、幂等键、停止、SSE 重放、高风险工具确认 |
| W1-06 | 工具集 = 读 + 提议 + 应用候选 | `novel_get_context, chapter_read, candidate_list, chapter_propose, candidate_apply` |
| W1-07 | 候选卡片的可应用/可合入判断 | 待处理→可应用；过期→只能手动合入/重新生成（不覆盖正文） |
| W1-08 | 选区口径统一 UTF-16 | `"雨夜🌧，他推开门。"` → 10 个 code unit；切片不切半个 emoji |

## W2 · 对话与可靠运行（1 组 / 全部通过）

| 项 | 内容 | 证据 |
|---|---|---|
| W2-01 | 请求幂等 | 同 key 同内容返回原 run 且**不再调用模型**；不同内容 409 |
| W2-02 | 会话内单任务互斥 | 第二个 run → `409 SESSION_BUSY`；停止后可再发 |
| W2-03 | 停止 | 状态 `stopped`，正文修订为 0，候选为空 |
| W2-04 | 隐私策略 | 作品 `local_only` 时外部端点调用被拦（`LOCAL_ONLY_POLICY`），**一次外部请求都没发出** |
| W2-05 | 重启核对 | 手工插入 `running` 的 run → `reconcile_interrupted_runs` → `interrupted` + 核对提示 |
| W2-06 | 显式引用预算 | 12000 字引用 → `422 REFERENCE_TOO_LONG`，且**不落库**用户消息 |
| W2-07 | 上下文来源可审计 | `agent_runs.context_sources` 带顺序/来源/是否省略；显式引用排在历史轮次之前 |
| W2-08 | 终态重连 | SSE `?after=1` 立刻重放剩余事件并关闭，不会挂住 |

## W3 · 跨对话与作品记忆（6 / 6）

| 项 | 内容 | 证据 |
|---|---|---|
| W3-04 | 短锚点协议：≤40 字连续原文 → 服务端定位 UTF-16 区间 + 摘录哈希 | `"他把断剑放在桌上"` → `40 12 20 他把断剑放在桌上`；emoji 切片与 JS 长度一致 |
| W3-01b | 审核与交接接口就位 | `/projects/{id}/assets/queue`、`/assets/{id}/confirm`、`/handoffs`、`/agent/sessions/{id}/handoff` |
| W3-03 | 定稿按修订幂等登记抽取任务 | `HANDLERS = ['echo','extract_assets']`，同一版重复定稿只有一条任务 |
| W3-01/02 | 抽取 → 审核 | 4 条候选落库，锚点不在正文里的那一条被丢弃并记原因；证据 `excerpt` 与原文一致 |
| W3-02b | 无有效证据不可确认 | `POST /assets/{id}/confirm` → `409 ASSET_NEEDS_EVIDENCE` |
| W3-05 | 只有已确认资产参与写作 | 未确认 → `context_sources` 无 `asset`；确认后 → `entity/沈砚` 出现在来源清单 |
| W3-06 | 召回顺序 | 精确命中（`exact_name`）排在相似度补召回之前 |
| W3-02c | 交接只传上下文不传写授权 | 新会话 `intent=discuss`，给模型的 tools 无 `chapter_propose`，越权调用被 `NOT_AUTHORIZED_FOR_TASK` 拒绝；`context_sources` 含 `handoff` |
| W3-02d | 交接可移除 | `DELETE /handoffs/{id}` 后 `removed_at` 非空，再用它建会话 → `409 HANDOFF_REMOVED`，列表为空 |
| W3-07 | 重新定稿后重验 | 正文改写 → `invalidated>=1`、资产 `needs_review`、`valid_evidence_count=0`、`note` 说明失去证据 |
| W3-05b | 冲突裁决 | 已确认资产被抽到不同说法 → 进 `conflict` 队列、`note` 写清差异；`resolve-conflict keep_version=1` → 回到 confirmed 且 `current_version=1` |
| W3-05c | 审核三栏与交接对话框（Qt） | 队列分组、版本字段、证据有效/失效标记、双击证据带出 UTF-16 区间、交接摘要编辑后原样返回 |

## W4 · 资料库（6 / 6）

| 项 | 内容 | 证据 |
|---|---|---|
| W4-00 | 资料域表 + pgvector(512) 就位 | `['chunks','citations','documents','libraries','library_documents']`、扩展 `vector`、列类型 `vector(512)` |
| W4-02 | 向量化端口（不可用时说清原因） | `openai` 缺端点 / `local` 缺依赖各给出可执行提示；`fake` 后端供测试 |
| W4-02b | 入库与清理任务有 handler | `ingest_document` / `cleanup_documents` 均在 `HANDLERS` |
| W4-02c | 解析 / 分块 / 向量端口（纯逻辑） | 14 项：TXT/GBK/MD/DOCX 解析、坏 zip 拒绝、PDF 缺依赖提示、分块区间 UTF-16 可逆与覆盖全文、段落边界优先、fake 向量有真语义 |
| W4-01 | **重复上传只向量化一次** | 同一份 `.md` 二次上传 → `deduped=true`、`job_id=null`、embedding 调用计数不变、库里仍 1 篇 |
| W4-03 | 检索：过滤 → 向量 + 词法 → RRF → 同文档限流 | 命中首条是相关文档、同文档 ≤2 条、无关查询返回空；阈值按后端区分（真实 bge 0.35 / fake 0.12），由真实向量验收反向约束 |
| W4-04 | 引用区间可回跳 | 引用落 `(document, chunk, revision, start, end, excerpt_hash)`；`verify` 返回 `ok` 且摘录含关键词；窗口化阅读返回 `highlight` 与 `chunk_bounds` |
| W4-05 | **跨作品越权拒绝** | B 作品搜不到 A 的文档、读文档 → `403 DOCUMENT_NOT_IN_LIBRARY`、引用 → 同码 |
| W4-06 | **删除一个共享关联后其他作品仍可读** | 同一文档共享给 A/B；从 A 解除关联后 A 列表为空、B 仍能搜到与读到、文档本身仍 `ready` |
| W4-07 | 软删除 / 恢复 / 清理回执 | 删除后 `restore_until` 有值、期间读取 404；`restore` 回到 `ready`；到期后 `purge_expired` 产出回执并物理删除 |
| W4-04b | 资料库界面与阅读浮窗（Qt） | 文档列表/状态、命中卡带区间、空状态提示、浮窗高亮与翻页按钮 |

## W5 · 发布验收（3 / 3 自动 + 1 份人工清单）

| 项 | 内容 | 证据 |
|---|---|---|
| W5-01 | 端到端走查：新建作品 → 写作 → 修订 → 恢复旧稿 → 定稿抽取 → 审核 → 资料引用 → Agent 改稿 → 确认写入 → 交接 | `scripts/end_to_end.py` 22 步全绿，报告见 [`E2E-REPORT.md`](E2E-REPORT.md)（含结束时的数据状态 JSON） |
| W5-02 | 界面截图证据 | `docs/screenshots/` 四张：1440 三栏、窄窗口（目录自动折叠）、底部面板、阅读浮窗高亮 |
| W5-03/04 | 发布文档与学习路径 | [`RELEASE.md`](RELEASE.md)（安装 / 备份 / 模型配置 / 验收报告 / 真机清单）、[`WALKTHROUGH.md`](WALKTHROUGH.md)（六段代码追踪）、[`ROADMAP-W3-W5.md`](ROADMAP-W3-W5.md)（后续工作包） |
| W5-05 | 真机清单（人工） | `RELEASE.md` §5 的 10 条勾选项：多屏浮窗恢复、高 DPI、纯键盘、长文本、真实厂商连通性 |

## NEXT-WORK 四工作包回归（本轮）

| 工作包 | 状态 | 证据 |
|---|---|---|
| §1 写入目标漂移 | ✅ | `test_write_target.py` 4 项（浏览别章不改目标、写意图缺目标 422、显式目标只作用于本次、过期候选仍可看不可覆盖）；`test_run_request.py` 6 项锁死"不传浏览章"；`test_qt_targets.py` 4 项目标显示 |
| §2 默认本地向量化 | ✅ | 默认 `local`（512 维）+ `embeddings` extra + `.env.example` + SETUP §6.5；`test_w4_local_embedding.py` 8 项（模型不一致提示重建、仅本地拦截上传/检索、重建后模型一致、缺依赖时错误可执行） |
| §3 独立验收 | ✅ 自动 / ✅ 真实本地向量 / ⏳ 真实对话模型 | `scripts/acceptance_run.py`：空库 → 迁移 → 23 表 + `vector(512)` → 单元 177 / 集成 41 / Qt 23 全过；真实本地向量链路 11/11 通过（`verify_real_embedding.py`）；真实对话模型缺凭据，待验并给出 `verify_real_chat_model.py` 复现路径。详见 [ACCEPTANCE-RUN.md](ACCEPTANCE-RUN.md) |
| §4 真机走查与文档 | ✅ 自动 / ☐ 真机 | `scripts/walkthrough_report.py`：长章节（2.6 万字）打开 17ms、1400 段差异 3ms（原 381ms，已用长文本 autojunk 修复）、修订历史 26ms、候选预览 7ms；真机 10 项勾选清单见 [WALKTHROUGH-REPORT.md](WALKTHROUGH-REPORT.md)；架构来源标注见 [ARCHITECTURE.md](ARCHITECTURE.md) §2.1 |

顺带修掉的真实缺陷（回归时暴露，不是猜测）：

| 缺陷 | 表现 | 修法 |
|---|---|---|
| 长提示文案顶宽窗口 | 请求 900px 实际被撑到 1313px，窄窗口折叠策略根本不触发 | 信息类 QLabel 不参与最小宽度（`_soften_width`），目标文案分「短标签 + 完整 tooltip」 |
| 长文本差异退化 | 1400 段、两版几乎相同要 381ms | 超过 800 行启用 `autojunk`（短文本仍精确），实测 3ms |
| 入库偶发"返回 ready 但向量未写" | 检索随机空结果 | `with_for_update` 串行 + 收尾自检（不一致就抛错让任务重试） |
| 测试跨用例串味 | 同一组合下失败用例随机变化 | 假模型端口进程内不复用 + 每用例强制清空运行线程 |
| 残留进程抢占同一开发库 | 随机 1–2 项失败 | 识别并清理旧测试进程；验收改到空验收库 |
| 打开资料库会卡 15 秒 | `status()` 为了判断可用性真的加载了模型权重 | 改用 `find_spec` 快速探测（1ms），`?deep=true` 才做深度自检 |
| 未保存草稿点定稿会冻错版本 | 定稿冻结的是"已保存的修订"，但界面没拦 | 脏稿禁用「定稿」+ 主窗口守卫提示；切章重置脏标记（原本切章后仍被判脏） |
| 流式输出抢滚动 / 打开对话停在最旧 | 新增内容无条件 `setValue(maximum)`；且布局未算完时滚到底是无效的 | 仅在底部 48px 内才跟随，否则保留位置并显示「跳到最新」；滚到底改为链式延迟（`_scroll_to_bottom(attempts)`） |

## M1 · 故事线数据与作用域

| 项 | 通过条件（方案 §7） | 验证 | 结果 |
|---|---|---|---|
| M1-00 | 故事线域表与约束就位 | `acceptance.py --phase m1`：5 张表 + 3 个唯一约束 + `agent_runs` 冻结列 | 通过 |
| M1-01 | 两部作品有同名故事线也互不可见 | `test_storyline_scope.py::test_same_title_in_two_projects_is_invisible`（同名可建、列表互不出现、跨作品关联 422、跨作品取线 404） | 通过 |
| M1-01 | 同章可关联两条故事线 | `test_one_chapter_belongs_to_two_storylines`（解除一条不影响另一条） | 通过 |
| M1-01 | 章重排后关联仍指向原章 | `test_chapter_reorder_keeps_link_on_same_chapter`（顺序跟着剧情变、ID 不变） | 通过 |
| M1-02 | 快照只追加 | `test_snapshot_versions_are_append_only` + `test_storyline_entries.py`（归一化/去重 key/分区计数） | 通过 |

## M2 · 归档闭环

| 项 | 通过条件 | 验证 | 结果 |
|---|---|---|---|
| M2-00 | 归档任务有 handler | `acceptance.py --phase m2`：`HANDLERS[archive_storyline]` | 通过 |
| M2-01 | 把三个会话归到同一条线 | `test_storyline_archive.py::test_three_sessions_into_one_storyline`（4 消息 + 1 章修订 → 3 条候选 → 快照 v1） | 通过 |
| M2-01 | 重复提交不生成重复快照 | 同用例（重复 apply 返回同一版本）+ `test_same_request_key_returns_same_batch` | 通过 |
| M2-01 | 审核前不注入 | 同用例断言 `snapshot_count==0` 且 `storyline_snapshots` 无行 | 通过 |
| M2-01 | 并发归档不覆盖已确认版本 | `test_concurrent_archive_does_not_overwrite_confirmed_version`（`SNAPSHOT_STALE` → 重新生成 → v2） | 通过 |
| M2-01 | 来源归属校验 / 仅本地策略 | `test_source_from_other_project_is_rejected`、`test_local_only_project_blocks_archive_model_call`（一次外部请求都没发出） | 通过 |
| M2-02 | 解析/校验/差异/逐条决定 | `test_storyline_archive_units.py`（模型编的章 ID 不算坐标、来源必须在本批次里、同名不同说法进 problems） | 通过 |

## M3 · 新会话接续

| 项 | 通过条件 | 验证 | 结果 |
|---|---|---|---|
| M3-01 | 写第 9 章能用第 8 章的已知进度 | `test_storyline_context.py::test_writes_chapter_nine_with_chapter_eight_progress_only`（断言**真正发给模型的文本**里含第 8 章事实与已决定计划） | 通过 |
| M3-01 | 默认看不到第 11 章才揭晓的内容 | 同用例（`revealed_after_target` / `after_target` / `missing_plot_position` 三类都被省略，且不进 prompt）；写第 11 章时同一段真相出现 | 通过 |
| M3-01 | 新会话能继续已归档计划 | `test_archived_plan_continues_in_new_session`（归档 → 确认 → 全新会话用上那份计划） | 通过 |
| M3-01 | 作者可显式选线 / 移除 | `test_explicit_storyline_selection_and_removal` | 通过 |
| M3-02 | 过滤顺序与时点语义 | `test_storyline_progress.py`（事实优先、无目标章不过滤、当章揭晓不算剧透） | 通过 |

## M4 · 结案与长期沉淀

| 项 | 通过条件 | 验证 | 结果 |
|---|---|---|---|
| M4-01 | 结案后快照停止更新、不再接收归档 | `test_storyline_lifecycle.py::test_closed_storyline_stops_archiving...`（`STORYLINE_CLOSED`、重复结案幂等） | 通过 |
| M4-01 | 结案后停止默认召回，作者仍可回看 | 同用例（`storyline_ids == []`；显式选中后进度块带「已结案」） | 通过 |
| M4-01 | 重新开启从冻结版本派生 | 同用例（v3 派生自 v2，冻结版内容不变） | 通过 |
| M4-01 | 独立确认后的全书资产可被召回 | `test_promoted_asset_is_confirmable_and_recallable`（候选不参与 → 确认后召回 → 别的线/章也能用） | 通过 |
| M4-01 | 章重排后坐标复核 | `test_plot_check_flags_entries_after_chapter_reorder` | 通过 |

## M5 · 实测与交付

| 项 | 通过条件 | 验证 | 结果 |
|---|---|---|---|
| M5-01 | 多会话归档 → 审核 → 第 9 章续写 → 回查证据 → 结案 → 手动引用旧快照 | `scripts/verify_storyline.py`（15 步，报告 `docs/STORYLINE-E2E.md`） | 15/15 |
| M5-02 | 真实对话模型跨会话归档 / 互斥方案 / 长文本 | `scripts/verify_real_storyline.py` | **待验**（缺可用模型，退出码 2） |
| M5-03 | 方案文档与契约同步 | 本文件 + `STORYLINE.md` + `CONTRACTS.md` §10 + `DECISIONS.md` + `HANDOFF.md` | 通过 |
| M5-04 | 桌面端完成归档到续写的全链路 | `tests/desktop/test_qt_storyline.py`（作品记忆面板 / 归档确认页 / 候选审核 / Agent 面板选线） | 7 passed |
| M5-05 | 运行来源可追溯 | `verify_storyline.py` 断言 `context_sources.metadata.storyline`（版本 + 截点 + 省略原因） | 通过 |
| M5-06 | 旧会话消息未随归档改写 | 同脚本（归档后再往同一会话加消息，来源原文一字未变） | 通过 |

### 实测记录（误归类 / 缺失 / 冲突）

- **误归类**：聊天里的"军中传言"被模型当成已发生事实 → 审核时改成「备选」并标注待核（演示了 `edit` 决策的价值）
- **缺失**：一条条目缺场景顺序（模型给了章没给场景），留在批次 `problems` 里提示补
- **冲突**：本次走查没有出现同名不同说法；`plot-check` 漂移 0 条
- **真实模型**：待验（无可用 key）；脚本已就绪，跑通后把观察补到这里


## E0 · Electron 工程与接口基线（本轮开始）

| 项 | 通过条件（迁移清单 E0） | 验证 | 结果 |
|---|---|---|---|
| E0-01 | 固定依赖与锁文件 | `acceptance.py --phase e0`：`npm ci --dry-run` 一致 | 通过 |
| E0-02 | 渲染层用 React + TypeScript，严格类型 | `tsc --noEmit`（strict，含 renderer/预加载/共用逻辑） | 通过 |
| E0-03 | 主进程/preload/渲染层/API 客户端/公共 UI 拆分 | `node --test`：UTF-16、纯文本映射、动作表、状态机、契约共 45 例 | 41 passed |
| E0-04 | 构建可复现 | esbuild 直调原生二进制：`main.cjs` / `preload.cjs` / `renderer.js` / `index.html` / `workspace.css` | 通过 |
| E0-05 | IPC 按动作开放，渲染进程隔离 | 动作表 18 个动作 + UUID/参数/发送方校验；CSP `connect-src 'none'`；`sandbox`+`contextIsolation` | 通过（冒烟在受限沙箱记"待验"） |
| E0-06 | 假后端 + 真实 API 契约测试 | `electron/dev/fake-server.mjs`；`verify-api-contract.py` 生成夹具 + `contract.test.ts` 对账 | 通过 |
| E0-07 | Tiptap 弃用写法清理 | 原型自拼 `@tiptap/pm/history` 已换成官方 `UndoRedo`（Tiptap 3.35） | 通过 |

**实测记录（本机）**

| 命令 | 结果 |
|---|---|
| `python scripts\acceptance.py --phase e0` | 6/6 |
| `cd electron && npm run typecheck` | 无类型错误 |
| `cd electron && npm run test` | 41 passed |
| `cd electron && npm run build` | 5 个产物（renderer.js 约 540 KB） |
| `node electron\scripts\smoke.mjs` | 受限沙箱：退出码 2（待验，mojo 命名管道被拒）；完整权限：`smoke ok`（4 项 DOM 断言） |


## E2 · Tiptap 正文与修订（本轮）

| 项 | 通过条件（迁移清单 E2） | 验证 | 结果 |
|---|---|---|---|
| E2-01 | 真实章节加载 / 编辑 / 保存（纯文本持久化） | `acceptance.py --phase e2` 的 E0-03（59 例）+ 数据模式自检：打开章节 → 编辑变脏 → 保存推进修订 | 通过 |
| E2-02 | 编辑器位置 ↔ 正文 UTF-16 **双向**映射（跨段/边界/硬换行/代理对） | `tests/selection.test.ts` 16 例（双值边界、硬换行记 1、emoji 吸附、越界夹取、逐字符往返）；后端 1296 条夹具对账 | 通过 |
| E2-03 | 数据模式自检（假后端 + Electron 真实 DOM） | `node electron/scripts/smoke-data.mjs` | **待验**（沙箱不允许命名管道）；完整权限实测 11 项全 ok |
| E2-04 | 修订历史 / 差异 / 恢复 | 界面对话框 + 契约测试（`chapters.revisions/revision/diff/restore`）；恢复 = 再写一版，历史不回改 | 通过 |
| E2-05 | 候选预览 / 确认 / 拒绝（含过期） | 界面候选对话框 + 契约测试：过期候选 409 `CANDIDATE_STALE`、重复确认幂等、选区候选带 `selection_start/end` | 通过 |
| E2-06 | 未保存保护 + 冲突保留草稿 | 状态机 9 例（切章守卫、取消不清脏、冲突改基准修订）+ 关窗 `beforeunload`；脏稿时定稿被拦 | 通过 |

**完整权限下的一次实测（2026-11-27，`node electron/scripts/smoke-data.mjs`）**

```
ok renderer root / workspace shell / tiptap editor / action table wired
ok 作品列表加载 / 目录树有章节 / 章节已打开 / 编辑后变脏
ok 保存成功并推进修订
ok 选区映射 0–12 往返一致
ok 选区改写对话框给出选区
smoke ok
```

**仍待真机手测**：中文 IME 组词、长篇滚动性能、高 DPI、双屏拔插（见 `electron/README.md`）。

**已知问题（与本轮无关，但影响"全量绿"）**：`pytest tests/integration` 全量跑时，W4 两个用例因共享开发库的历史 `documents`/残留 `jobs` 串味偶发失败（单文件跑全绿）。已在 `HANDOFF.md` §10 记录复现与修法建议（切独立验收库或用例间清 `documents`/`jobs`）。


## E3 · Agent 会话与运行（本轮）

| 项 | 通过条件（迁移清单 E3） | 验证 | 结果 |
|---|---|---|---|
| E3-01 | 会话列表 / 历史 / 消息引用 / 新建 | 动作 `sessions.*` + 契约测试（`sessions.create/list/get/patch/messages`）；界面下拉切换与气泡历史 | 通过 |
| E3-02 | 运行 + SSE（按 run id 与 seq 去重、断线重连） | 主进程 SSE 代理（一次运行只开一条流）+ `shared/agent.ts` 的 `acceptEvent`（11 例）；流结束用 `runs.get` 对账 | 通过 |
| E3-03 | 工具卡 / 确认 / 停止 / 运行来源 | 工具卡四态 + `runs.confirmCall` + `runs.stop`；停止后等 `run.finished` 才恢复；`context_sources` 可展开 | 通过 |
| E3-04 | 幂等与同会话单运行 | `request_key` 由客户端生成；`SESSION_BUSY` 时接管 `active_run_id` 并继续流；契约测试固定 `runs.create` 形状 | 通过 |
| E3-05 | 数据模式自检：选区改写 → 运行 → 候选 → 确认 → 恢复旧稿 | `node electron/scripts/smoke-data.mjs` | **待验**（沙箱不允许命名管道）；完整权限实测 **25 项全 ok** |
| E3-06 | 模型设置页（凭据增删/连接测试/默认模型/仅本地/向量化） | 设置对话框 + 契约测试（`settings.*`、`projects.patch`）；数据自检实测 | 通过 |
| E3-07 | 交接「从此处继续」 | `handoffs.preview/create` + 新会话带 `handoff_id`；契约测试固定"不携带写入授权"；数据自检实测 | 通过 |
| E3-08 | 真实模型联调（生成时切章 / 断线 / 目标修订过期） | 三种语义已用假模型验（见 E3-05/E3-06 与重连用例）；**供应商侧**未验：本机无任何模型凭据 | 阻塞：缺凭据 |

**完整权限下的一次实测（2026-11-28，`node electron/scripts/smoke-data.mjs`）**

```
ok renderer root / workspace shell / tiptap editor / action table wired
ok 作品列表加载 / 目录树有章节 / 章节已打开 / 编辑后变脏 / 保存成功并推进修订
ok 选区映射 0–12 往返一致 / 选区改写对话框给出选区
ok 会话已建立 / 写入目标已显式设置 / 选区 0–8 已选好
ok 运行到达终态（不是只看请求） / 工具卡带出候选 / 事件按 seq 递增（重放已去重）
ok 对话里出现助手回复 / 候选对话框打开 / 候选可确认（未过期）
ok 确认候选 → 正文前进一版 / 修订历史打开 / 修订列表已渲染（至少 3 版）
ok 差异已加载（有实际 hunk） / 恢复旧稿 → 再前进一版
ok 设置对话框打开 / 向量化状态显示 / 凭据已保存（密钥不回显）
ok 连接测试通过 / 默认模型已设置 / 「仅本地模型」开关生效 / 设置对话框关闭
ok 交接对话框打开 / 交接摘要非空（自动草稿） / 已新开会话并带交接 / 面板显示交接标签
smoke ok
```

### 顺带修掉的一个真后端缺陷（Electron 契约测试发现）

`PATCH /api/settings/credentials/{id}` 省略 `protocol` 时，路由把它默认成 `openai`：

1. 本机端点（`protocol=local` + 环回 base_url）拿公网规则校验 → `422 BASE_URL_BLOCKED`（"只改个名字"都改不了）
2. 校验若通过，会**静默把 local 改成 openai**（等于悄悄允许外网调用）

修法：PATCH 传 `protocol=None`（`None` = 不改），并加回归用例
`tests/integration/test_settings_credentials.py`（4 例：只改名不动协议 / 显式改协议仍受 SSRF 分级约束 / 空体无副作用 / 作品「仅本地」开关）。

这条链路就是迁移清单要求的「首个交付切片」：进入作品 → 打开章节 → 选区改写 → 检查差异 → 确认 → 恢复旧稿。


## E3 追加 · 运行中出事故的两种语义（本轮）

| 项 | 通过条件 | 验证 | 结果 |
|---|---|---|---|
| E3-05 | 运行中切写入目标 | 本次运行继续落在**冻结**的目标章，候选只出现在那一章；下一次运行才用新目标 | `tests/integration/test_run_target_freeze.py::test_switching_target_mid_run_keeps_the_frozen_chapter` |
| E3-06 | 运行期间正文被改（目标修订过期） | 候选基准仍是运行开始时的修订；确认回 `409 CANDIDATE_STALE`，正文保持作者那版，列表里 `can_apply=false` / `stale=true` | 同上 `::test_stale_target_revision_blocks_candidate_apply` |

## E1 · 桌面工作区（本轮起步）

| 项 | 通过条件（迁移清单 E1） | 验证 | 结果 |
|---|---|---|---|
| E1-01 | 默认三栏：目录 / Agent / Tiptap | 数据自检「默认布局：目录+对话+正文三栏」 | 通过 |
| E1-02 | 目录可折叠、面板可隐藏、可拖宽、可恢复默认 | 自检 11 项（折叠不占列宽 / 展开按钮 / 隐藏 DOM 移除 / 拖宽 / 极窄夹取 / 恢复默认）+ `layout.test.ts` 9 例 | 通过 |
| E1-03 | 布局持久化 | 主进程写 `userData/wenmo-layout.json`（临时文件 + 改名）；自检直接读文件核对宽度与可见性 | 通过 |
| E1-04 | 窄窗口策略 | `applyWindowWidth`：<1080 自动折叠、变宽还原、**尊重手动折叠**（3 例单测） | 通过 |
| E1-05 | 键盘焦点与快捷键 | Ctrl+1/2/3 显隐面板、Ctrl+Shift+L 恢复默认（自检经日志与 DOM 断言） | 通过 |
| E1-03 | 卷章维护（新建作品/卷/章、重命名、卷内上下移） | 自检 5 项：新卷入目录 / 新章落最后一卷 / 重命名同步目录与标题 / 下移改变顺序（假后端按真后端语义重排 order_index+global_index） | 通过 |
| E1-06 | 独立浮窗（资料阅览器） | 抽屉「在浮窗打开」→ 独立 `reader.html` 窗口（同一套 CSP/preload/动作通道）；位置落 `userData/reader-bounds.json`，开窗与显示器变化时按真实屏幕夹回 | 自检 4 项：浮窗打开 / 正文渲染 / 在可见屏幕内 / 关闭后落盘；`tests/window-bounds.test.ts` 8 例 | 通过 |
| E1-07 | 跨卷拖放 | 章行 `draggable`，卷作投放区（`dragover` 高亮、`drop` 走同一处理）；落点在 `shared/tree-dnd.ts`（同卷摘掉自己再数、落卷标题=末尾、原位=空操作），移动后重拉树 | `tests/tree-dnd.test.ts` 7 例；自检 3 项：可拖 / 跨卷成功 / 原位提示「位置没变」 | 通过 |
| E1-12 | 面板浮出与停靠回来 | 独立 `panel.html` 窗口（同 CSP/preload/动作通道）；浮出时面板从布局树摘掉（单实例）；关窗 / 浮窗「停靠回工作区」/ 菜单「收回」三条路都能停回；正文与对话返回 `PANEL_NOT_FLOATABLE`；几何按面板落 `panel-bounds.json` 并夹回屏幕 | 数据自检 9 项：浮出成独立窗口 / 主窗口只留一个实例 / 浮窗自取数据 / 正文拒绝 / 对话拒绝 / 拖出窗口松手浮出 / 按钮停回 / 关窗自动停回 / 几何落盘 | 通过 |
| E1-11 | 抽屉面板可停靠 | 资料 / 资产审核 / 故事线 / 任务四个面板纳入 `PANEL_IDS`（默认隐藏）；顶栏「面板」菜单停靠/关掉；资料面板以 `embedded` 形态停靠（不画遮罩与关闭）；停靠后各自取数据、可拖到任意边缘 | 数据自检 6 项：面板菜单打开 / 资料停靠进工作区 / 库用量已显示 / 拖到底部成纵向分割 / 停靠后文档列表仍在 / 关掉回到隐藏 | 通过 |
| E1-10 | 自由停靠（布局树） | 版本化树（`version: 2`）：分割/标签组/隐藏/浮出/折叠；拖动标签停靠（边缘分割、中央成组、组内重排、落点预览）、分隔条拖拽与最小尺寸、面板菜单移动、恢复默认；旧三栏配置迁移；原子落盘 | `tests/dock-model.test.ts` 21 例；数据自检：菜单移动 2 项 / 叠进标签组 2 项 / 真拖放 2 项（预览 + 树变化）/ 标签重排 1 项 / 版本化落盘 1 项 | 通过 |
| E1-08 | 面板叠放（标签切换） | 目录与对话叠成一栏：顶栏「叠放」切换、标签切换、列宽随当前栏、隐藏栏不叠出空栏、再点回并排宽度不丢；旧布局文件（无 `stacked`）读回并排 | `tests/layout.test.ts` 14 例（含叠放 5 例）；数据自检 5 项：标签栏出现 / 只渲染一栏 / 切到对话 / 栅格单列 / 取消叠放恢复并排 | 通过 |
| E1-09 | 高 DPI 像素级 / 真机热插拔 | 需要真机 | — | 未开始（已列人工清单 / `PERF-ELECTRON.md`） |


## E4 · 资料·记忆（本轮：资料库读路径）

| 项 | 通过条件（迁移清单 E4 第 1 条） | 验证 | 结果 |
|---|---|---|---|
| E4-01 | 资料列表 / 状态 / 索引重建 / 软删除与恢复 | 抽屉文档表 + `documents.list/reindex/delete/restore`；契约测试固定字段 | 通过 |
| E4-02 | 上传走主进程文件框 + 原始字节 | 独立通道 `wenmo:upload-document`（系统文件框 → 读字节 → octet-stream POST → 取消返回 CANCELLED） | 通过 |
| E4-03 | 检索 + 窗口阅读（高亮/翻页）+ 引用回跳 | 数据自检 10 项：抽屉/用量/文档/检索命中/mode 如实显示/阅读高亮/引用登记/核对通过/回到章节并选中区间/关闭 | 通过 |
| E4-04 | 作品隔离与来源撤回反馈 | 隔离由后端保证（跨作品 403）；撤回用 `citations.verify.reason`（`source_withdrawn`/`excerpt_changed`/`document_missing`）在界面显示 | 通过 |
| E4-05 | 资产审核（队列 / 版本 / 证据 / 确认 / 拒绝 / 冲突裁决） | 抽屉「资产审核」标签；自检 8 项：标签打开 / 队列条目 / 分组标签 / 详情 / 确认后参与写作 / 证据可点 / 证据回跳选中正文 / 抽屉关闭；契约测试固定 `assets.*` 字段 | 通过 |
| E4-06 | 故事线归档审核（批次差异 / 结案 / 快照历史） | 抽屉「故事线」标签；数据自检 9 项：标签打开 / 列表有预置条目 / 详情打开 / 当前快照有条目 / 批次列表有条目 / 批次审核打开 / 缺坐标问题被列出 / 确认后快照前进一版 / 结案后状态变为已结案；契约测试固定 `storylines.*` + `archiveBatches.*` 共 11 个动作的路径与字段 | 通过 |
| E4-14 | Agent 按需检索资料（后端工具） | 新工具 `reference_search`：命中带 `document_id + start/end`，`hits[].text` 就是规范化原文那一段；未绑作品 `NO_PROJECT`、空查询 `EMPTY_QUERY`、查不到 `ok=true` + 空 hits；`top_k` 上限 10。`tests/integration/test_agent_reference_tool.py` 4 例 | 通过 |
| E4-15 | 命中回跳到浮窗 | 工具卡渲染 `data-testid=hit-*`，点一条经 `wenmo:reader-open` 在资料浮窗打开该片段。数据自检 4 项：工具卡带 hits / 命中显示文件名与坐标 / 浮窗已打开 / 浮窗正文含关键词 | 通过 |
| E4-13 | 任务面板 | `jobs.list/get/retry`；状态映射（`ok`/`needs_review` 分开）、失败原因不截断、按"要人处理"排序、`retryable` 以后端为准（假后端镜像 409 `JOB_NOT_RETRYABLE`）。自检 7 项：面板打开 / 预置任务 ≥3 / 失败排最前 / 原因可见 / 可重试按钮 1–2 个 / 重试回报 / 重试后失败数下降；`tests/jobs.test.ts` 6 例 | 通过 |
| E4-11 | 资产批量确认 | 勾选 → `batchPlan` 判定（冲突/缺证据/已参与都进 blocked 并显示原因）→ 逐条串行 `assets.confirm` → `summarizeBatch` 如实回报成功数与失败码。数据自检 4 项：单条确认已进队列 / 可确认条数 / blocked ≥2 / 结果含「已确认 1 条」/ 参与数正好 +1；`tests/asset-batch.test.ts` 7 例 | 通过 |
| E4-12 | 资产清单导出 | 渲染层拼 Markdown（按参与状态分组、带证据数）→ 主进程系统保存框写文件（`--smoke` 下可用 `WENMO_SMOKE_EXPORT` 固定路径）。数据自检 2 项：导出成功提示 / 文件内容含分组表头与刚批量确认的条目 | 通过 |
| E4-16 | 引用锚到正文（行内标记口径） | 新列 `citations.chapter_start/chapter_end`（迁移 `0014_citation_anchor`，可空 + 成对有序约束）；服务端校验越界/半对/空区间 → `422 CITATION_ANCHOR_INVALID`；锚点按 UTF-16 码元（emoji 用例）。`tests/integration/test_citation_anchor.py` 4 例 | 通过 |
| E4-17 | 标记位置正确 + 点标记回来源 | 标记区间用 `chapter_start/chapter_end` 而不是来源偏移；数据自检：标记正好盖住被引用的那段正文 / 正文长度不变 / 点标记在浮窗打开来源原文 | 通过 |
| E4-10 | 正文行内引用标记（装饰层机制） | 装饰层（`Decoration.inline`）画在 `.tiptap` 上；交易只带 meta，不改文档、不触发变脏。标记位置口径见 E4-16/E4-17（早期实现误用来源偏移，已改） | 自检：正文出现 `.citation-mark` / 标记前后正文长度不变 | 通过（机制） |
| E4-09 | 跨会话消息多选归档 | 「归档消息…（跨会话）」对话框：列全部会话，勾选会话加载其消息（默认全选）、逐条可取消，提交一次登记一个批次；已结案/没选来源在界面先挡。数据自检 6 项：对话框打开 / 会话数 ≥3 / 当前会话消息默认勾上 / 勾第二个会话后来源变多 / 登记成功 / 关闭；假后端镜像 409 `STORYLINE_CLOSED` 与 422 `ARCHIVE_SOURCE_INVALID` | 通过 |
| E4-08 | Agent 显式选线与来源面板 | 对话面板「故事线」下拉（自动/显式，结案线标注）、运行状态显示本次冻结的线、来源面板列含/省略原因；数据自检 5 项：下拉有候选 / 默认自动 / 选线后显示显式选中 / 这次运行带上线 / 取消后回到自动；契约固定 `sessions.storyline` | 通过 |
| E4-07 | 归档冲突语义 | 确认带 `base_snapshot_version`，过期回 409 `SNAPSHOT_STALE`（带 `current_version`）；非待审状态回 409 `ARCHIVE_BATCH_NOT_REVIEWABLE`；两项都进契约夹具 | 通过 |

**顺带修掉的两个假后端语义偏差（会让自测"假通过"）**

1. `chapters.move` 原本只回一个响应、不重排 → 上/下移在自测里"成功但顺序不变"，现按真后端语义重排 `order_index` + `global_index`
2. `documents/{id}/read` 原本把 `start/end` 当窗口边界、另造 `highlight` 查询参数 → 与真后端（`start/end` 就是高亮区间，窗口向两侧各补 size/4）不一致，现对齐

## E5 · Windows 发布与切换（本轮：本地服务托管）

| 项 | 通过条件 | 验证 | 结果 |
|---|---|---|---|
| E5-01 | 主进程管本地 API（启动/健康/退出/日志） | `scripts/verify-api-lifecycle.mjs` 真跑：不设 `WENMO_API_BASE` → Electron 自己拉 uvicorn → `/healthz` 就绪 → 自检退出 → 端口释放（不留孤儿） | 通过 |
| E5-02 | 不误启动、不误关闭 | `tests/api-service.test.ts`：显式地址 → 只连不管；`WENMO_MANAGED_API=0` → 手动；缺 `.venv`/`.env`/目录 → 明确报缺什么；失败按日志归因（库未起/端口占用/环境坏/其它） | 通过 |
| E5-03 | 重启不误杀外部实例 | 冒烟（指向假后端 = 外部服务）：状态显示「外部服务 · 就绪」→ 点「重启服务」→ 状态栏「外部实例，未被终止」且服务仍可用 | 通过 |
| E5-09 | Windows 安装包（NSIS） | `npm run dist:win` 产出 `WenMo-Setup-0.2.0.exe`；`scripts/verify-installer.mjs` 静默安装 → 校验 `文墨.exe`/`resources/app.asar` → `--smoke` 通过 → 静默卸载（`文墨.exe` 移除、用户数据保留） | `--phase e5` 实测 6 条 ok | 通过 |
| E5-10 | 安装包边界（诚实） | 只含客户端（后端仍按 `docs/SETUP.md` 部署或 `WENMO_API_BASE` 指向）；无代码签名（Windows 会提示未知发布者）；干净机器升级/故障恢复未做 | 文档已如实标注 | 通过（有边界） |
| E5-08 | 性能走查（可量化部分） | `scripts/measure-perf.mjs`：9 项数值写入 `docs/PERF-ELECTRON.md`（启动→可交互 0.9s、开章 27ms、12 万字长章 127ms、长章输入中位 44ms、流式 218ms、浮窗 29.1MB / 主窗 105.9MB）；文档把"自动测量"与"必须真机"分开列 | `--phase e5` 实测 9 项 | 通过 |
| E5-06 | 默认启动入口 | `start-desktop.cmd` 默认 Electron（找不到运行时报错并说明）、`--qt` 回退 Qt、`--dry-run` 打印解析结果 | `--phase e5` 实测两条 dry-run（electron.exe / python -m wenmo.desktop） | 通过 |
| E5-07 | 双端数据兼容 | Qt 客户端真实解析代码 ↔ Electron 动作表路径：Electron 写的 Qt 能读到、Qt 写的 Electron 能读到、409 冲突语义一致、UTF-16 码元偏移一致（emoji 代理对） | `tests/integration/test_desktop_compat.py` 4 例通过 | 通过 |
| E5-05 | 便携包可分发 | `scripts/package-portable.mjs --verify`：组装 Electron 运行时 + bundle 产物 → 拉起打包后的 exe 跑自检（`smoke ok`）→ 无后端时状态为「手动模式」且日志给出原因 | 通过 |
| E5-04 | 界面状态如实 | 状态栏显示「外部服务 / 本机托管 · 启动中/就绪/失败」；失败时给出可操作原因（不吞成"启动失败"） | 通过 |

## 尚未覆盖（诚实的边界）

| 项 | 原因 | 归属 |
|---|---|---|
| 真实厂商连通性 | 本机离线，自动化全程用本地假模型 | 已列入 `RELEASE.md` §5 人工清单 |
| 桌面端像素级视觉验收 | 已有 offscreen 截图（`docs/screenshots/`）与 16 项 Qt 用例；像素级基线未做 | 后续 |
| 多显示器拔插的真机验证 | 需要物理多屏 | 已列入 `RELEASE.md` §5 人工清单（代码已做屏幕夹紧） |
| PDF 真实解析 | 需要可选依赖 `pypdf`（本机离线装不上）；缺失时任务明确失败并给提示 | 装依赖后即可 |
| 真流式模型输出 | 当前一次 `text.delta`；契约已按多次设计 | 后续 |

## 复跑记录（本机实测）

| 命令 | 结果 |
|---|---|
| `pytest -q` | 190 passed, 3 skipped（Qt 默认跳过） |
| `RUN_QT_TESTS=1 pytest tests\desktop -q` | 16 passed |
| `scripts\acceptance.py --phase w0` | 17/17 |
| `scripts\acceptance.py --phase w1` | 5/5 |
| `scripts\acceptance.py --phase w2` | 1 组全通过 |
| `scripts\acceptance.py --phase w3` | 6/6 |
| `scripts\acceptance.py --phase w4` | 6/6 |
| `scripts\acceptance.py --phase w5` | 3/3 |
| `scripts\end_to_end.py` | 22 步，报告写入 `docs/E2E-REPORT.md` |
## 复跑记录（故事线阶段，本机实测）

| 命令 | 结果 |
|---|---|
| `pytest tests\unit -q` / `tests\integration -q` | 195 passed / 58 passed |
| `set RUN_QT_TESTS=1 && pytest tests\desktop -q` | 37 passed |
| `scripts\acceptance.py --phase m1 .. m4` | 3/3、3/3、2/2、1/1 |
| `scripts\acceptance.py --all` | 51/51（W0–W5 + M1–M5） |
| `scripts\verify_storyline.py` | 15/15，报告 `docs/STORYLINE-E2E.md` |
| `scripts\verify_real_storyline.py` | 待验（无可用模型，退出码 2） |
