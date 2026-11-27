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
