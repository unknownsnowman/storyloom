# 阶段验收记录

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

## 尚未覆盖（诚实的边界）

| 项 | 原因 | 归属 |
|---|---|---|
| 真实厂商连通性 | 本机离线，自动化全程用本地假模型 | 需人工在设置里点一次「测试连接」 |
| 桌面端 DOM/像素级视觉验收 | 无浏览器/截图工具链；当前用 offscreen Qt 用例 + 真机走查 | W5 |
| 多显示器拔插的真机验证 | 需要物理多屏 | W5（代码已做屏幕夹紧，用例只覆盖单屏夹紧） |
| 抽取与资料库 | 尚未实现 | W3 / W4 |
| 真流式模型输出 | 当前一次 `text.delta`；契约已按多次设计 | 后续 |

## 复跑记录（本机实测）

| 命令 | 结果 |
|---|---|
| `pytest -q` | 155 passed, 1 skipped（Qt 默认跳过） |
| `RUN_QT_TESTS=1 pytest tests\desktop -q` | 8 passed |
| `scripts\acceptance.py --phase w0` | 17/17 |
| `scripts\acceptance.py --phase w1` | 5/5 |
| `scripts\acceptance.py --phase w2` | 1 组全通过 |
