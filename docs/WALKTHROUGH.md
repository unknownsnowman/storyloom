# 学习路径：跟着一次改稿读代码

按「任务创建 → 上下文 → 工具循环 → 确认 → 数据库提交 → SSE」六段走一遍。
每段都给**文件:函数**，可以打开对照；括号里是"为什么这样做"。

场景：作者在第一章里选中一段，说「帮我给这一章写一句更冷的收束」，
模型提议一条候选，作者在编辑器里看差异并确认。

---

## ① 任务创建（登记与冻结）

**桌面端**：`src/wenmo/desktop/qt/main_window.py::_send_message`

- 生成 `request_key`（`client.py::new_request_key`）→ 双击发送不会再起第二个任务
- 带上 `target_chapter_id` 与显式引用（选区按 UTF-16 换算）

**服务端**：`src/wenmo/api/routes/agent.py::create_run` → `src/wenmo/agent/runs.py::start_run`

1. `estimate_references_tokens`：引用超预算直接 `422 REFERENCE_TOO_LONG`（不留下必然失败的 run）
2. `_freeze_target`：把"要写哪一章 + 当时是第几版"冻结进 `agent_runs`
   （作者切章不影响本次任务）
3. 幂等：同 `request_key` + 同指纹 → 返回原 run；不同内容 → `409 REQUEST_KEY_CONFLICT`
4. 会话已有活跃 run → `409 SESSION_BUSY`
5. `parse_intent`（`agent/intent.py`）→ `build_authorization`（`agent/authorization.py`）
   → 整份授权快照写进 `agent_runs.authorization`
6. 落一条 `agent_messages`（含引用 parts），`commit`

**然后**：`jobs/runner.py::start_run` 起后台线程；HTTP 立刻返回 `run_id`
（后台跑的原因：一次运行可能等确认上百秒，不该占着连接，也不该被客户端断线杀掉）。

## ② 上下文（凭什么这么答）

`agent/loop.py::run_loop` 开头：

- `_memory_context` → `memory/recall.py::recall`：只召回 `confirmed` + 有有效证据的资产；
  顺序是「精确名/别名 → 证据落在本章 → pg_trgm 相似度」
- `memory/handoff.py::summary_of`：如果这个会话是交接来的，带上摘要（**不带写入授权**）
- `agent/context.py::build_context` 组装顺序：
  `system → 已确认设定 → 交接摘要 → 显式引用 → 近期完整轮次 → 本次输入`
  - 历史只取**成对的完整轮次**；显式引用超预算抛 `REFERENCE_TOO_LONG`
  - `ContextPlan.sources` 记下顺序/来源/是否省略 → 落 `agent_runs.context_sources`
    （"凭什么这么答"要能回看）

## ③ 工具循环（模型只能提议）

`agent/loop.py`：

1. `allowed_tool_specs(authorization, registry.all())`：**先**把工具列表按授权过滤
2. `chat_completion`（`models/client.py`，OpenAI 兼容 `/chat/completions`，`tool_choice=auto`）
3. 对每个 `tool_call` → `_handle_tool_call`（生成器）：
   - **先 yield `tool.call` 事件**（界面才能显示"等待确认"）
   - `ensure_tool_allowed`：第二次闸门，未授权即 `403 NOT_AUTHORIZED_FOR_TASK`
   - `always_confirm` 的工具（`candidate_apply`）→ `wait_for_confirmation` 轮询数据库
   - 执行 handler：`agent/tools/builtin.py::chapter_propose`
     → `memory`? 不，是 `writing/candidates.py::propose`
     → 绑定 `base_revision`、算出应用后的全文、落 `chapter_candidates`
   - 写 `tool_calls` 留痕 + yield `tool.result`
4. 循环上限 `max_tool_rounds=4`；每轮/每工具前都从**独立会话**读 run 状态（停止要立刻生效）

**注意**：正文没有被写。模型只能生成候选——这是产品规则，不是实现细节。

## ④ 确认（人的动作）

**桌面端**：`main_window.py::_open_candidate_by_id` → `CandidateDialog`
（`qt/panels.py`）：左侧差异（`writing/diff.py::diff_payload`），过期时右侧再给一份
"生成后别人改了什么"的三方对比。

点「应用这条候选」→ `main_window.py::_apply_candidate` → `POST /api/candidates/{id}/apply`。

**服务端**：`api/routes/writing.py::apply_candidate` → `writing/candidates.py::apply`

1. `lock_chapter`（`SELECT … FOR UPDATE`）
2. 已应用过 → 直接返回**同一个** `applied_revision`（幂等）
3. `chapter.current_revision != candidate.base_revision` → 候选置 `stale` + `409 CANDIDATE_STALE`
   （并发修改绝不被旧候选覆盖）
4. 一致 → `append_revision`（新修订）+ 候选置 `applied` + `applied_revision`
5. **同一事务** `commit`：正文修订与候选状态一起落库

## ⑤ 数据库提交（谁在写、写了什么）

| 表 | 这一轮写了什么 |
|---|---|
| `agent_runs` | 状态流转、`authorization`、`context_sources`、`note` |
| `agent_messages` | 用户原话（带引用）、助手最终文本 |
| `tool_calls` | 每次调用（含被拒的）：args、结果摘要、`confirmed_by_user` |
| `run_events` | 每条事件（`seq` 单调递增） |
| `chapter_candidates` | 候选 + `base_revision` + 应用后的 `applied_revision` |
| `chapter_revisions` | 新的不可变正文版本；`chapters.current_revision` 前移 |

定稿会顺手登记 `jobs(extract_assets, key=chapter:revision)`（幂等），
worker（`jobs/scheduler.py::JobWorker`）领到后跑 `memory/extract.py::handle_extract_job`：
先重验旧证据，再抽新候选。

## ⑥ SSE（过程怎么到界面）

**写入侧**：`jobs/runner.py::_run` 消费 `run_loop` 的每个事件 →
`agent/run_log.py::RunEventWriter.record` 盖 `seq` 并写 `run_events`。

**读取侧**：`api/routes/agent.py::stream_run` → `run_log.tail_events`：
先按 `after` 重放历史，再轮询新事件，终态且读干净即结束。

**桌面端**：`desktop/qt/workers.py::StreamWorker`（QThread）逐条 `event` 信号 →
`main_window.py::_on_run_event` → `agent_panel.handle_event`（工具卡片四态、文本流、
等待确认按钮）。断线重连带最后一个 `seq` 续读；`POST /runs/{id}/stop` 才是唯一的停止手段。

---

## 与清单关键词的对照（每一段都能落到代码入口）

| 清单里的说法 | 在本文哪一段 | 首要代码入口 |
|---|---|---|
| 桌面请求 | ① 任务创建 | `desktop/qt/main_window.py::_send_message` → `presentation.build_run_request` |
| 任务运行 | ① 任务创建（登记）+ ③ 工具循环（执行） | `agent/runs.py::start_run`、`jobs/runner.py::start_run` |
| 工具 | ③ 工具循环 | `agent/loop.py::_handle_tool_call`、`agent/tools/builtin.py` |
| 候选 | ③ 工具循环（提议）+ ④ 确认 | `writing/candidates.py::propose` / `apply` |
| 修订 | ⑤ 数据库提交 | `writing/chapters.py::append_revision`（不可变修订，指针前移） |
| 事件 | ⑥ SSE | `agent/events.py`（契约）、`agent/run_log.py`（落库与续读） |

## 想继续动手的三个入口

| 想做什么 | 从哪开始 |
|---|---|
| 加一个工具 | `agent/tools/builtin.py`（写 `ToolSpec` + handler；缺展示契约启动即失败）+ `tests/unit/test_tool_contract.py` |
| 改写作规则 | `writing/chapters.py`（乐观并发）、`writing/candidates.py`（候选与过期判定）+ `tests/integration/test_writing_flow.py` |
| 换模型/加厂商 | `models/providers.py`（预设只是 UI 模板）、`models/credentials.py::resolve_model`（唯一解析入口） |

跑一遍就有反馈：

```cmd
.venv\Scripts\python.exe -m pytest tests\unit tests\integration -q
.venv\Scripts\python.exe scripts\acceptance.py --all
.venv\Scripts\python.exe scripts\end_to_end.py
```
