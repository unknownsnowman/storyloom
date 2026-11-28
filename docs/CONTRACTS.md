# 接口契约

前端与工具**只按 `code` / `type` 分支**，不解析自然语言。任何契约变更都要同步更新本文件与验收项。

## 1. 错误体

```json
{ "code": "CANDIDATE_STALE", "message": "候选基于 revision=1，章节现在是 revision=3；未写入任何内容…",
  "context": { "base_revision": 1, "current_revision": 3 } }
```

- **所有**错误（含参数校验失败、未知路由、未捕获异常）都是这个形状
- `context` 放结构化上下文（期望/当前版本号、候选 id、预算……）
- 错误体与 `context` **永不包含明文密钥**；日志只放 `credential_id` + 错误码

| code | HTTP | 语义 |
|---|---|---|
| `STALE_REVISION` | 409 | 正文并发写：`expected_revision` 与当前不一致 |
| `CANDIDATE_STALE` | 409 | 候选依据的修订已被改过（不覆盖） |
| `CANDIDATE_NOT_APPLICABLE` | 409 | 候选已应用/已拒绝，不能再应用 |
| `CANDIDATE_NOT_FOUND` | 404 | 候选不存在 |
| `SELECTION_INVALID` | 422 | 选区越界 / 只给一半 / 缺替换文本 |
| `CHAPTER_EMPTY` | 409 | 没有正文，无法定稿 |
| `NOT_AUTHORIZED_FOR_TASK` | 403 | 本次意图未授予该工具（即使工具在 tools 列表里也拒） |
| `MODEL_NOT_CONFIGURED` | 409 | 没有可用模型，**绝不回退**平台默认 |
| `CREDENTIAL_UNREADABLE` | 409 | 密文解不开（主密钥换过），需重填 |
| `BASE_URL_INVALID` / `BASE_URL_BLOCKED` / `BASE_URL_UNRESOLVED` | 422 | 端点格式 / SSRF / 域名解析 |
| `REQUEST_KEY_CONFLICT` | 409 | 同请求标识配了不同内容 |
| `SESSION_BUSY` | 409 | 会话已有未结束任务（`context.active_run_id`） |
| `REFERENCE_TOO_LONG` | 422 | 显式引用超预算（`context.budget`） |
| `LOCAL_ONLY_POLICY` | 409 | 作品「仅本地模型」拦下了外部调用 |
| `STORYLINE_NOT_FOUND` | 404 | 故事线不存在**或不属于这个作品**（不泄露别的作品有没有） |
| `STORYLINE_TITLE_TAKEN` | 409 | 同一作品内故事线标题重复 |
| `STORYLINE_CHAPTER_MISMATCH` | 422 | 要关联的章不属于这条线所属的作品 |
| `STORYLINE_CLOSED` | 409 | 已结案的故事线不再接收归档（重新开启后才能继续） |
| `SNAPSHOT_NOT_FOUND` | 404 | 没有这一版快照 |
| `SNAPSHOT_STALE` | 409 | 归档候选基于的旧快照已被推进；**不覆盖**，重新生成后再确认（`context.base_version/current_version`） |
| `ARCHIVE_BATCH_NOT_FOUND` | 404 | 归档批次不存在 |
| `ARCHIVE_BATCH_NOT_REVIEWABLE` | 409 | 批次不在可审核状态（已归档 / 运行中） |
| `ARCHIVE_SOURCE_INVALID` | 422 | 归档来源不合法（跨作品消息/章、空消息、无正文） |
| `ARCHIVE_NOTHING_TO_APPLY` | 409 | 全部条目被拒绝，没有生成新快照 |
| `INVALID_ID` / `INVALID_REQUEST` / `NOT_FOUND` | 4xx | 通用 |
| `INTERNAL_ERROR` | 500 | 服务内部错误（详情只写服务端日志） |

## 2. 运行事件

判别联合，`type` 决定其余字段；`seq` 在一次 run 内**单调递增**。

```
message.start → (tool.call → tool.result)* → text.delta* → text.final → run.finished
```

| type | 载荷 |
|---|---|
| `message.start` | `run_id, session_id, intent, tier, confirmed, allowed_tools[]` |
| `tool.call` | `run_id, call_id, tool, title, args, needs_confirmation, display` |
| `tool.result` | `run_id, call_id, tool, ok, summary, display, failure_code?, duration_ms` |
| `text.delta` | `run_id, text`（可选，真流式时多次） |
| `text.final` | `run_id, text` |
| `run.finished` | `run_id, status, steps, note?` |

线格式：`data: {"type": ..., "seq": 3, ...}\n\n`（`ensure_ascii=False`，中文直接可读）。
`validate_event_order()` 是这条契约的可执行版本（单元用例覆盖）。

## 3. SSE 与重连

```
GET /api/agent/runs/{id}/stream?after=N     # 实时流：先重放 seq>N，再等新事件
GET /api/agent/runs/{id}/events?after=N     # 一次性取历史（断线后先对账）
GET /api/agent/runs/{id}                    # 快照：status / last_seq / note / tool_calls / candidates
```

- 服务端**只 tail `run_events`**：客户端断开不影响运行，运行只由 `POST /stop` 停止
- 运行进入终态且事件读干净 → 流自然结束（不会挂住）
- 重连以持久化状态为准：客户端记住最后一个 `seq`，不要靠"重连后重新生成"

## 4. 幂等与互斥

```
POST /api/agent/runs { session_id, message, request_key, target_chapter_id?, references[]?, model_name? }
```

- `request_key` 会话内唯一：
  - 同 key + 同内容指纹 → 返回**原 run**（`created: false`），不再调用模型
  - 同 key + 不同内容 → `409 REQUEST_KEY_CONFLICT`
- 会话已有活跃 run → `409 SESSION_BUSY`
- 客户端每次点击发送生成**新** key；双击/重试复用同一个 key
- 确认改稿同理：`POST /api/candidates/{id}/apply` 重复调用返回同一 `revision`（`already_applied: true`）

## 5. 确认与停止

| 操作 | 语义 |
|---|---|
| `POST /api/agent/runs/{id}/stop` | 只把状态置 `stopped`；循环在下一轮/下一个工具前退出；已提交修订保留 |
| `POST /api/agent/runs/{id}/confirm {call_id}` | 让 `always_confirm` 工具开始执行；停止优先于确认 |
| 停止后界面 | 「正在停止」直到终态；终态后可发起新任务 |
| 重启后 | 未结束的 run → `interrupted` + `note` 提示"已提交的修订会保留，请核对" |

## 6. 编码与偏移口径

- 所有字符偏移（选区、证据区间、高亮）一律 **UTF-16 code unit**（与 JS `String.length` 一致）
  - Python `len()` 数 code point，emoji 会差 2：必须用 `wenmo.core.text.utf16_len/utf16_slice`
- `word_count` = 非空白字符数；`content_hash` = 正文 UTF-8 的 SHA-256
- 时间戳一律 ISO-8601 带时区（服务端存 `timestamptz`）

## 7. 密钥与端点

- 凭据响应里只有 `has_key` + `key_hint`（末 4 位），**永无明文/cipher**
- `base_url` 保存时校验并规范化（scheme 限 http/https、去尾斜杠、拒 userinfo/query/fragment）
- SSRF 分级：`protocol=openai` 只允许公网；`protocol=local` 额外允许环回与私网；
  两者都拒链路本地（含 `169.254.169.254`）、组播、保留段；连接前再解析一次域名
- 连接测试失败分 7 类：`unauthorized / rate_limited / server_error / http_error / timeout /
  network_error / invalid_response`

## 8. 记忆域接口（W3）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/projects/{id}/assets/queue` | 审核队列：`conflict / missing_evidence / candidate / needs_review / confirmed` |
| GET | `/api/projects/{id}/assets?status=&kind=` | 资产列表（摘要） |
| GET | `/api/assets/{id}` | 详情：全部版本 + 证据（`excerpt` 按修订切好）+ `participates` |
| POST | `/api/assets/{id}/confirm` `{version?}` | 确认某一版；**没有有效证据 → 409 `ASSET_NEEDS_EVIDENCE`** |
| POST | `/api/assets/{id}/reject` `{reason?}` | 拒绝（不再自动回候选队列） |
| POST | `/api/assets/{id}/resolve-conflict` `{keep_version}` | 冲突裁决；保留版必须自己有有效证据 |
| POST | `/api/handoffs/preview` `{session_id}` | 自动摘要草稿（给界面预填，不是最终结果） |
| POST | `/api/handoffs` | 建交接快照（摘要由作者确认后提交） |
| DELETE | `/api/handoffs/{id}` | 移除（`removed_at`，不物理删） |
| POST | `/api/agent/sessions/{id}/handoff` | 把快照挂到会话上（只能用未移除的） |

资产语义：

- `status`：`candidate`（待审）/ `confirmed`（已确认）/ `rejected`（已拒绝）/ `needs_review`（待复核）
- **只有 `confirmed` 且至少一条 `valid` 证据的资产参与写作**（`participates=true`）
- 证据区间一律 UTF-16；`excerpt` 是服务端按该证据的 `revision` 切出来的原文
- 交接快照**不携带写入授权**：新会话里要改正文，仍需在那句话里明确说出来

## 9. 资料域接口（W4）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/projects/{id}/documents?filename=` | **原始字节**上传（`application/octet-stream`，不是 multipart）；返回 `deduped` / `job_id` |
| GET | `/api/projects/{id}/documents` | 库内文档列表（含 `status` / `stage_note` / `chunk_count`） |
| GET | `/api/documents/{id}` | 文档详情（含 `error`，失败时给人话） |
| DELETE | `/api/projects/{id}/documents/{id}` | 软删除（30 天可恢复），返回删除回执 |
| POST | `/api/projects/{id}/documents/{id}/restore` | 恢复（过期 → `409 DOCUMENT_PURGED`） |
| DELETE | `/api/projects/{id}/documents/{id}/link` | **只解除本作品关联**，其它共享作品仍可读 |
| GET | `/api/projects/{id}/library` | 用量与配额（300 篇 / 20 万块 / 5 GB） |
| GET | `/api/projects/{id}/search?q=&top_k=` | 检索：`mode ∈ vector_lexical / lexical_only / empty`，带 `degraded_reason` |
| GET | `/api/projects/{id}/documents/{id}/read?start=&end=&size=` | 窗口化阅读：`text` + `highlight` + `prev_start` / `next_start` + `chunk_bounds` |
| POST | `/api/citations` | 建引用（四元组）；跨作品 → `403 DOCUMENT_NOT_IN_LIBRARY`；可选 `chapter_start/chapter_end` 作为**正文锚点**（成对、`start<end`、不越界，否则 `422 CITATION_ANCHOR_INVALID`） |
| GET | `/api/citations/{id}/verify` | 核对引用：`ok` / `reason ∈ ok / source_withdrawn / excerpt_changed / document_missing` |
| GET | `/api/projects/{id}/citations` | 该作品的引用清单 |

向量化相关：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/settings/embedding[?deep=true]` | 后端 / 模型 / 签名 / 是否仅本地 / 是否可用 / 修复提示；默认**快速探测**（1ms，不加载权重），`deep=true` 才真加载自检（约十几秒） |
| POST | `/api/projects/{id}/documents/{id}/reindex` | 重建索引（换模型或索引损坏时），返回 job |

- 检索响应的 `mode` 可能是 `model_mismatch`：库里的向量由别的模型生成，
  此时**不返回结果**，`degraded_reason` 直接写"请重建索引"（返回不可比的余弦才是骗人）
- 文档行与分块行都记 `embedding_model`（如 `local:bge-small-zh-v1.5`），换模型后可据此判断
### 9.1 Agent 侧的资料检索工具（`reference_search`）

| 项 | 契约 |
|---|---|
| 入参 | `query`（必填，关键词或一句话）+ `top_k`（可选，默认 5，上限 10） |
| 出参 `display` | `kind=list`、`label=资料检索`、`query`、`mode`、`hits[]` |
| `hits[]` | `document_id` / `filename` / `chunk_id` / `start` / `end` / `text` / `score` |
| 失败 | 未绑作品 → `ok=false, failure_code=NO_PROJECT`；空查询 → `EMPTY_QUERY`；**查不到不算失败**（`ok=true` + 空 `hits`） |
| 回跳 | 界面点命中项 → 用 `document_id` + `start` 在资料浮窗打开原文；`start/end` 是**规范化原文的 UTF-16 偏移** |
| 授权 | 只读工具：`requires_write=false`、`always_confirm=false`；三档权限全放行 |

- 作品「仅本地模型」+ 远程向量端点：上传 / 重建 / 检索一律 `409 LOCAL_ONLY_POLICY`，
  在**发出请求之前**拦下（私网/环回端点不算外发，本地 Ollama 可用）

上传为什么不是 multipart：本机离线装不了 `python-multipart`；原始 body 一样能流式读
（`request.stream()` 分块读、超 50 MB 立刻 413），桌面端也更好发。


## 10. 故事线域接口（M1–M4）

记忆空间按作品划分：**所有列表都按 `project_id` 取，按 id 取详情时再校验归属**；
跨作品一律 `404 STORYLINE_NOT_FOUND`（不泄露别的作品有没有这条线）。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/projects/{id}/storylines?status=` | 这个故事线的列表（含 `chapter_indexes` / `pending_archive_count`） |
| POST | `/api/projects/{id}/storylines` `{title, description?}` | 建线；标题作品内唯一（重复 → `409 STORYLINE_TITLE_TAKEN`） |
| GET | `/api/storylines/{id}` | 详情：关联章节 + 当前快照 + 快照数 + 最近批次 |
| PATCH | `/api/storylines/{id}` `{title?, description?}` | 改名/改说明 |
| DELETE | `/api/storylines/{id}` | 删除（连带关联、快照、批次） |
| POST | `/api/storylines/{id}/chapters` `{chapter_id, scene_order?, note?}` | 关联章（幂等；跨作品 → 422） |
| DELETE | `/api/storylines/{id}/chapters/{chapter_id}` | 解除关联（不动章节） |
| GET | `/api/storylines/{id}/snapshots` | 快照历史（版本倒序，含分区计数） |
| GET | `/api/storylines/{id}/snapshots/{version}` | 某版快照（不可变，含全部条目） |
| POST | `/api/storylines/{id}/archives` `{message_ids[], chapter_revisions[], request_key?}` | 登记归档批次（幂等；重复提交返回原批次 `created:false`） |
| GET | `/api/storylines/{id}/archives?status=` | 批次列表 |
| GET | `/api/archive-batches/{id}` | 审核所需的一切：候选条目、差异、问题、来源清单、审核记录 |
| POST | `/api/archive-batches/{id}/apply` `{decisions[], note?, summary?}` | 确认成新快照（幂等；基础版过期 → `409 SNAPSHOT_STALE`） |
| POST | `/api/archive-batches/{id}/retry` | 基于**当前**快照重新生成候选（过期/失败批次用） |
| GET | `/api/storylines/{id}/close-preview` | 结案预览：冻结内容、可提成全书资产的条目、坐标漂移 |
| POST | `/api/storylines/{id}/close` `{note?, promote?, entry_keys?}` | 结案冻结；`promote` 提全书资产**候选**（仍需独立确认） |
| POST | `/api/storylines/{id}/reopen` `{note?}` | 重新开启：从冻结版派生下一版 |
| GET | `/api/storylines/{id}/plot-check` | 章重排后快照坐标是否还对得上 |
| POST | `/api/agent/sessions/{id}/storyline` `{storyline_id: str\|null}` | 显式选线 / 移除（`null` = 回到按目标章自动加载） |

语义约定：

- **快照不可变**：`version` 单调递增，只有插入；`storylines.current_snapshot_version` 只是指针
- **候选不注入**：`archive_batches.candidate` 在确认前不进任何上下文（组装只读快照）
- **剧情坐标**：`plot.chapter_index` 是归档当时的章序；`chapter_index` 由服务端按
  `chapters.global_index` 现算，**不采信模型给的数字**；缺坐标的条目不注入（`missing_plot_position`）
- **剧本时点过滤**：`plot.chapter_index > 目标章` → `after_target`；
  `reveal_at_chapter_index > 目标章` → `revealed_after_target`；已废弃永不注入
- **冻结**：`agent_runs.storyline_ids` + `plot_cutoff_chapter_index` 在登记时冻结；
  用到的快照版本写进 `context_sources.metadata.storyline.storyline_versions`
- **已结案**：不参与默认加载（`resolve_storylines` 只取 `active`），显式选中才参与，
  且进度块头会写「已结案，冻结在第 N 版」
- **提资产不越权**：结案只生成 `assets` 候选（`status=candidate`），
  仍需 `/api/assets/{id}/confirm`；没有有效证据的候选确认会被拒（`ASSET_NEEDS_EVIDENCE`）

## 11. 桌面端与服务的边界

- 桌面端所有写操作都走 HTTP；不允许同进程直调服务层（避免两套实现漂移）
- 桌面端展示状态由 `desktop/presentation.py` 的纯函数计算（四态、文案、候选可应用性、
  故事线状态/归档状态/剧情坐标文案、批次可确认性），便于在没有 GUI 的环境里测
- 归档对话框**两步走**：先"检查并确认"（列出目标线、来源数、章节范围），才允许提交
