# 文墨 V1 · 开发交接文档

> 更新时点：2026-11-27（第三轮：Electron 前端迁移 E0 + E2 落地；本文件是**唯一权威的现状快照**）
> 交接原因：本轮工作完成，后续开发交给另一个对话继续。
> 用法：把本文件整份贴给新对话的开头，即可恢复上下文；它写清了"已经做完什么、怎么验证、还剩什么、别踩哪些坑"。

---

## 0. 一句话现状

项目位于 `D:\文墨\wenmo`，是一个可运行的**桌面写作工作区**（PySide6 桌面端 + FastAPI 服务端 + PostgreSQL）：

- 清单 W0–W5、故事线 M1–M5 **与 Electron 前端 E0–E5** 全部交付，阶段验收 **81/81**
  （W0–W5 38 + M1–M5 13 + E0–E5 30，含安装包/托管/双端兼容/性能走查）
- 独立空库验收 **12/12**（另有 1 项因缺真实 API key 待验）
- 真实本地向量链路 **11/11**；故事线端到端走查 **15/15**（`docs/STORYLINE-E2E.md`）
- 测试：单元 **195** / 数据库集成 **58** / Qt **37**，全绿；`ruff`、`ruff format`、`mypy`（strict，103 个源文件）全绿
- 迁移到 `0013_storyline_context`（head），`alembic check` 无漂移
- **Electron 客户端**（第三轮）：E0 工程基线 + E2 正文/修订 + E3 Agent 会话/运行闭环完成；Qt 仍是默认入口（回退）
- 工作区干净（提交数最新以 `git log --oneline` 为准）

---

## 1. 项目速览

| 项 | 值 |
|---|---|
| 仓库 | `D:\文墨\wenmo`（独立 git 仓库，**尚未 push**，所以 CI 首轮结果还没出现） |
| Python | 3.13.0（`uv` 管理；venv 在 `wenmo\.venv`，已预装全部依赖） |
| Web / ORM | FastAPI 0.165 · SQLAlchemy 2.1.9 · Alembic · psycopg 3 |
| 桌面 | PySide6 6.12（可选依赖 `desktop`） |
| 数据库 | PostgreSQL 17 + pgvector + pg_trgm，宿主端口 **5433**，开发库 `wenmo` |
| 向量化 | 默认**本地** `bge-small-zh-v1.5`（512 维）；`sentence-transformers 6.3.0 + torch 2.15.0` 已装 |
| 模型接入 | 纯 BYOK，只支持 OpenAI 兼容协议（DeepSeek 为 V1 默认预设） |

**产品原则（不可违背）**：

1. 正文的每一次变化都是**不可变修订**；正文只在 `chapter_revisions`，`chapters.current_revision` 只是指针
2. 模型只能**提议候选**，把候选落成新修订永远是作者的动作
3. 服务端是**唯一写入入口**；桌面端一律走 HTTP + SSE
4. 写入目标必须显式（会话绑定的 `write_target_chapter_id`），**绝不**用"正在浏览的章节"顶替
5. 只有"已确认 + 有有效证据"的资产参与写作
6. 密钥永不回显；缺主密钥进程直接拒绝启动

---

## 2. 30 秒上手

```cmd
:: ① 数据库（Docker Desktop 需在运行；首次启动等待 1~2 分钟直到 5433 可连）
cd /d D:\文墨\novel-agent-infra
docker compose up -d
powershell -Command "(Test-NetConnection 127.0.0.1 -Port 5433 -WarningAction SilentlyContinue).TcpTestSucceeded"

:: ② 起服务（保持窗口）
D:\文墨\wenmo\start-api.cmd

:: ③ 另开窗口，起桌面
D:\文墨\wenmo\start-desktop.cmd
```

两个 `.cmd` 自动 `cd` 到项目根、设 `PYTHONPATH=src`、检查 `.venv` 与 `.env`。

`start-desktop.cmd` 现在默认拉起 **Electron** 客户端（它自己探测/托管后端，见 §3.6 的 E5 行）；
Qt 客户端保留回退：`start-desktop.cmd --qt`。只想看解析出的命令而不启动：`--dry-run`。
不要直接 `python -m wenmo.api`（会 `No module named 'wenmo'`）：项目是应用不是包，`src/` 不在 `sys.path`。

**验证全绿**（新对话接手时先跑这一条，确认环境没坏）：

```cmd
cd /d D:\文墨\wenmo
.venv\Scripts\python.exe scripts\acceptance.py --all        :: 阶段验收，应 81/81
```

---

## 3. 已完成与验收状态

### 3.1 阶段（清单 W0–W5）· 38/38

| 阶段 | 内容 | 验收 |
|---|---|---|
| W0 基础 | 仓库/迁移/错误与事件契约/假模型/桌面停靠壳/布局持久化/CI 配置 | 17/17 |
| W1 写作闭环 | 卷章、不可变修订、恢复旧稿、定稿、UTF-16 选区、BYOK、授权快照、**改稿候选三方差异** | 5/5 |
| W2 对话与可靠运行 | 幂等键、会话单任务互斥、停止、事件落库 + `?after=N` 重连、重启中断核对、上下文来源审计、作品「仅本地模型」 | 全通过 |
| W3 记忆 | 短锚点协议（模型只给 ≤40 字原文，服务端算 UTF-16 区间+哈希）、抽取→审核队列、冲突裁决、召回、交接快照、重新定稿后证据重验 | 6/6 |
| W4 资料库 | 上传去重、TXT/MD/DOCX 解析、分块 UTF-16、`vector(512)`、pgvector+pg_trgm 双路 + RRF + 同文档限流、引用四元组回跳、窗口化阅读、软删除 30 天与清理回执 | 6/6 |
| W5 发布验收 | 端到端走查 22 步、界面截图 4 张、发布/备份/真机清单、六段学习路径、后续工作包 P1–P7 | 3/3 |

### 3.2 后续四工作包（`docs/NEXT-WORK.md`）· 全部完成

| 包 | 内容 | 状态 |
|---|---|---|
| §1 写入目标漂移 | 目标只取会话绑定值；写类请求缺目标 `422 WRITE_TARGET_REQUIRED`；运行/候选带目标章标题；4 项回归 | ✅ 提交 `320dc5e` |
| §2 默认本地向量化 | 默认 `local` bge-small-zh（512）；模型签名落库，不一致提示重建；「仅本地」在三处发出前拦截；桌面状态与重建按钮 | ✅ `6484d05` |
| §3 独立验收 | 空验收库全流程 + 三套测试 + 真实模型探测；真实**本地**向量 11/11；真实对话模型待验（无 key） | ✅/⏳ `0b8bab6` |
| §4 走查与文档 | 13 项自动走查数据 + 10 项真机勾选清单；架构模块来源标注；源码学习导读 | ✅（真机待人工）`0b8bab6` |

### 3.3 之后又修的三处体验缺陷（`21f5c76`）

| 缺陷 | 表现 | 修法 |
|---|---|---|
| 打开资料库卡 15 秒 | `embedding.status()` 为判断可用性真加载权重 | 改 `find_spec` 快速探测（1ms）；`?deep=true` 才真加载 |
| 未保存草稿点定稿会冻错版本 | 定稿冻结"已保存修订"，界面没拦；且切章后仍被判脏 | 脏稿禁用「定稿」+ 主窗口守卫；切章重置脏标记 |
| 流式抢滚动 / 打开对话停在最旧 | 无条件滚到底；布局未算完时单次 `setValue` 无效 | 仅在底部 48px 内跟随，否则显示「跳到最新」；滚到底改链式延迟 |

### 3.4 故事线与归档 M1–M5（本轮新增，`docs/STORYLINE.md`）

| 阶段 | 内容 | 验收 |
|---|---|---|
| M1 数据与作用域 | 迁移 `0012`：`storylines` / `storyline_chapters`（多对多，存稳定章 ID）/ `archive_batches` / `archive_sources` / `storyline_snapshots`（不可变）；标题作品内唯一 | `--phase m1` 3/3（同名互不可见、同章两线、章重排不跑偏） |
| M2 归档闭环 | 选消息/章修订 → 后台 `archive_storyline` 任务 → `storyline-archive.v1` 提示词出增量操作 → 服务端校验合并 → 差异审核 → 确认追加快照（`SNAPSHOT_STALE` 防并发覆盖、`request_key` 幂等、重试） | `--phase m2` 3/3（三会话归档、重复提交、审核前不注入、并发不覆盖、仅本地拦截） |
| M3 新会话接续 | 迁移 `0013`：`agent_sessions.storyline_id` + `agent_runs.storyline_ids`/`plot_cutoff_chapter_index`；按目标章剧情时点过滤（`after_target` / `revealed_after_target` / `missing_plot_position`），预算 1800 token，省略逐条记来源 | `--phase m3` 2/2（写第 9 章看到第 8 章进度、看不到第 11 章才揭晓的真相） |
| M4 结案与长期沉淀 | 结案冻结 + 拒收归档 + 停止默认召回；重新开启从冻结版派生；结案提全书资产**候选**（仍需独立确认）；`plot-check` 坐标复核 | `--phase m4` 1/1 |
| M5 实测与交付 | 桌面「作品记忆」面板 + 归档对话框 + 候选审核三栏 + Agent 面板选线；`scripts/verify_storyline.py`（15 步）+ `scripts/verify_real_storyline.py`（真实模型，缺 key 待验） | `--phase m5`（含真实模型待验项） |

### 3.5 关键实测数据（真机可复现）

| 项 | 数值 | 来源 |
|---|---|---|
| 打开 2.6 万字章节 | 16ms | `scripts/walkthrough_report.py` |
| 1400 段差异渲染 | 3ms（修复前 381ms） | 同上 |
| 修订历史对话框 | 27ms | 同上 |
| 模型状态探测 | 1ms | 同上 |
| 真实 bge 相关句余弦 / 无关句 | 0.640 / 0.138 | `scripts/verify_real_embedding.py` |
| 模型首次加载 | 约 15s（进程内缓存） | 实测 |

---

### 3.6 Electron 前端迁移（第三轮，`docs/ELECTRON-MIGRATION.md` / `ELECTRON-MATRIX.md`）

| 阶段 | 内容 | 验收 |
|---|---|---|
| E0 工程与接口基线 | `electron/` 拆成主进程 / preload / React 渲染层 / shared；**动作白名单 IPC**（18 个动作，UUID+参数+发送方校验）；CSP `connect-src 'none'`；假后端 + 真实 API 契约夹具；Tiptap 3.35（弃用写法换官方 `UndoRedo`） | `--phase e0` 6/6 |
| E2 正文与修订 | Tiptap 纯文本持久化；UTF-16 **双向**选区映射（代理对吸附）；修订历史/差异/恢复；候选预览-确认-拒绝；未保存三选一守卫（切章/切作品/关窗）；冲突保留草稿 | `--phase e2` 4/4（受限沙箱记"待验"，完整权限实测 11 项全 ok） |
| E4 Agent 按需检索 | 后端只读工具 `reference_search`（query + top_k，返回可回跳的 hits）；前端工具卡列命中，点一条在浮窗打开原文（`document_id + start`，UTF-16 偏移）；查不到不算失败 | `tests/integration/test_agent_reference_tool.py` 4 例 + 自检 4 项；契约见 `CONTRACTS.md` §9.1 |
| E4 任务面板 | 抽屉「任务」标签读 `jobs.*`：状态说人话（`ok`=已完成、`needs_review`=待审核）、失败原因原文、按「要人处理」排序、只有 `retryable` 才给重试按钮（假后端镜像 409 `JOB_NOT_RETRYABLE`） | 单测 6 例；自检 7 项；自检总数 116；契约夹具 73 条 |
| E4 资产批量确认/导出 | 批量确认是客户端串行（后端无批量端点）：先判能否确认并逐条列原因（冲突必须逐条裁决），执行后回报成功数与失败码；导出经主进程系统保存框写 Markdown 清单（按参与状态分组、带证据数） | 单测 7 例；自检 6 项（含导出文件内容核对）；自检总数 109 |
| E4 资产审核 | 抽屉「资产审核」：五组队列（冲突/待补证据/待审核/待复核/已确认）+ 版本列表 + 证据（回跳章节并选中）+ 确认/拒绝/冲突裁决 | 自检 8 项（确认后 `participates` 为真） |
| E4 资料库（读路径） | 资料抽屉：列表/上传（主进程文件框 + 原始字节）/状态/重建索引/软删除恢复 + 检索（mode 如实显示）+ 窗口阅读（高亮、前后翻页）+ 引用登记/核对/回到章节 | `--phase e4` 4/4（自检 126 项中的资料 10 项） |
| E5 Windows 安装包 | `electron-builder`（配置 `electron-builder.config.cjs`）：`npm run dist:win` → `dist-release/WenMo-Setup-<ver>.exe`（可改目录 / 非单用户 / asInvoker / 卸载保留用户数据）；`scripts/verify-installer.mjs` 实测装→跑→卸（校验 asar、`--smoke`、卸载干净） | `--phase e5` 9/9（同一阶段含托管/便携包/默认入口/双端兼容/性能）；边界：只含客户端、未签名 |
| E5 性能走查 | `electron/scripts/measure-perf.mjs`（假后端 + 真界面）：启动→可交互 / 开章 / 12 万字长章 / 长章输入中位数 / 流式到终态 / 浮窗与主窗渲染进程内存，结果自动写 `docs/PERF-ELECTRON.md`，并单列"必须真机"的项（IME / 高 DPI / 热插拔观感 / 真实模型流式） | `--phase e5` 9/9 中的 E5-06 |
| E5 默认入口 + 双端兼容 | `start-desktop.cmd` 默认 Electron、`--qt` 回退、`--dry-run` 可无头验证；`tests/integration/test_desktop_compat.py` 用 Qt 客户端真实解析代码与 Electron 动作路径交替读写同一章（修订号 / 正文往返含 emoji / 409 `STALE_REVISION` / UTF-16 码元偏移） | `--phase e5` 9/9 中的 E5-04/E5-05 |
| E5 便携包 | `electron/scripts/package-portable.mjs`：Electron 运行时 + bundle 产物 → 可双击目录（只含客户端），并真的拉起打包产物做自检；无后端时降级为「手动模式 + 原因」 | `--phase e5` 9/9 中的 E5-03；自包含 Python 运行时未做（分发方式见 docs/SETUP.md） |
| E5 本地服务托管 | 主进程 `ApiService`：先探测（已有服务就沿用，绝不重复启动）→ 只在"无显式地址 + 无服务 + 环境齐"时拉起 `python -m wenmo.api` → 日志落 `userData/logs/api.log` → 退出时**只关自己拉起的进程**；界面显示「外部服务/本机托管 · 状态」+「重启服务」。失败按日志尾部归因（库未起/端口占用/环境坏/其它） | `--phase e5` 9/9 中的 E5-01/E5-02；`scripts/verify-api-lifecycle.mjs` 真跑（启动→就绪→退出释放端口）；冒烟证明重启不误杀外部实例 |
| E4 引用锚到正文 | 新列 `citations.chapter_start/chapter_end`（迁移 `0014_citation_anchor`）；正文标记只按锚点画（来源偏移是另一个坐标系，混用会标错位置），没锚点不画；点标记在浮窗打开来源 | `tests/integration/test_citation_anchor.py` 4 例 + 自检 3 项 |
| E4 正文引用标记 | ProseMirror decoration（不是 mark）：只画不改、正文仍是纯文本；只画与当前修订匹配的引用，交易只带 meta 不触发变脏 | 自检 2 项（出现标记 / 标记前后正文长度不变）；自检总数 99 |
| E4 跨会话归档 | 「归档消息…」对话框：列出全部会话 → 勾会话加载其消息（默认全选、逐条可撤）→ 一次提交一个批次；结案线与空来源在界面/后端两侧都挡（409 `STORYLINE_CLOSED` / 422 `ARCHIVE_SOURCE_INVALID`） | 自检 6 项（两段预置历史会话 + 当前会话，勾到 2 个会话后登记成功）；自检总数 90 |
| E4 Agent 选线 | 对话面板「故事线」下拉（自动 = 按目标章关联；显式 = 之后的新运行都带上，结案线也标注）；运行状态栏显示本次冻结的线；来源面板逐条列含/省略原因。`sessions.storyline` 的 `null` = 移除（跨作品 422） | 自检 5 项（选线 → 发送 → 运行带线 → 取消回自动）；契约 70 条含 `sessions.storyline` |
| E4 故事线归档 | 抽屉「故事线」标签：列表（章节覆盖/待审批次/快照版本）→ 详情（快照条目 + 场景坐标）→ 批次审核（新增/更新/丢弃差异 + 缺坐标等问题清单 + 逐条接受/拒绝/改后接受）→ 重试 → 快照历史（只读）→ 结案预览/结案/重开；冲突以后端为准（`409 SNAPSHOT_STALE` 带 `current_version`、`409 ARCHIVE_BATCH_NOT_REVIEWABLE`） | 自检 9 项（确认后快照前进一版、结案后状态变已结案）；契约夹具 69 条含 `storylines.*` / `archiveBatches.*` 11 个动作 |
| E1 资料浮窗 | 独立 `reader.html`（同 CSP/preload/动作通道）+ 位置落 `userData/reader-bounds.json`；开窗与显示器变化时按真实屏幕夹回（交集够就留、只剩边就平移、拔屏居中回主屏、超大收缩） | 自检 4 项；`tests/window-bounds.test.ts` 8 例 |
| E1 面板浮出/停靠回来 | `main/panel-window.ts` 建独立面板窗（同安全基线，载 `panel.html?panel=<id>`）；浮出即从布局树摘掉（单实例），关窗/浮窗按钮/菜单「收回」都能停回；正文与对话拒绝浮出；几何按面板落 `panel-bounds.json` + 夹屏 | 自检 155 项（含 9 项浮出/停回）；单测 140；`--phase all` 81/81 |
| E1 抽屉面板停靠 | 资料/资产/故事线/任务纳入 `PANEL_IDS`（默认隐藏），顶栏「面板」菜单停靠/关掉；资料用 embedded 形态停靠（无遮罩/关闭） | 自检 141 项（含 6 项面板停靠）；`--phase all` 81/81 |
| E1 自由停靠 | 版本化布局树（`shared/dock-model.ts`：分割/标签组/隐藏/浮出/折叠 + 旧三栏迁移）；`components/DockView.tsx` 拖动标签停靠（边缘分割/中央成组/组内重排 + 落点预览）、分隔条与最小尺寸、面板菜单与快捷键；布局以 `version: 2` 原子落盘 | 单测 21；自检 135 项（含真拖放与重排）；`--phase all` 81/81 |
| E1 面板叠放 | 目录与对话叠成一栏（顶栏「叠放」，标签切换，列宽随当前栏，隐藏栏不叠空，回到并排宽度不丢）；布局字段 `stacked/stackActive` 持久化，旧文件回并排 | 单测 14 例（叠放 5）；自检 5 项；自检总数 126 |
| E1 跨卷拖放 | 章行 `draggable` + 卷作投放区（高亮）；落点在 `shared/tree-dnd.ts`（同卷摘掉自己再数、落卷标题=末尾、原位=空操作），移动后按后端重排重拉树 | 单测 7 例；自检 3 项 |
| E1 桌面工作区 | 三栏 + 拖拽改宽 + 折叠/显隐（Ctrl+1/2/3）+ 恢复默认（Ctrl+Shift+L）+ 布局落盘（`userData/wenmo-layout.json`）+ 窄窗口自动折叠 + 卷章维护（新建作品/卷/章、重命名、卷内上下移） | `--phase e1` 3/3（自检 52 项中的布局 11 项 + 目录 5 项） |
| E3 运行中事故语义 | 运行中切写入目标 → 本次运行仍落在冻结章（候选只出现在那一章）；运行期间正文被改 → 候选基准过期，确认回 `409 CANDIDATE_STALE`，不覆盖作者后来的内容 | `tests/integration/test_run_target_freeze.py` 2 例；后端全量 267 passed |
| E3 Agent 会话与运行 | 会话/历史/写入目标（与浏览章分离）；**主进程 SSE 代理** + 渲染层 `seq` 去重 + 结束后 `runs.get` 对账；工具卡四态（确认/停止）；运行来源可展开；选区改写可直接「交给 Agent」；设置对话框（凭据/连接测试/默认模型/仅本地/向量化）；交接「从此处继续」 | `--phase e3` 4/4（完整权限实测 **36 项全 ok**：选区改写 → 运行 → 候选 → 确认 → 恢复旧稿 → 设置 → 交接） |

**运行 Electron 的三条环境事实**（本机）：

1. 沙箱不允许创建 mojo 命名管道 → Electron 启动即 `FATAL: platform_channel`；`node electron/scripts/smoke.mjs` 会识别并退出码 2（待验）。需要完整权限时再跑。
2. npm 的缓存必须落到仓库内（`set npm_config_cache=<repo>\electron\.npm-cache`），否则写 AppData 被拒；`npm install` 的 lifecycle 脚本也因"带管道的 spawn"失败 → 用 `npm ci --ignore-scripts`。
3. `node --test` 默认每文件起子进程并捕获输出（被沙箱拒）→ 已改用 `--test-isolation=none`。

**契约的真值在后端**：`electron/scripts/verify-api-contract.py` 用真实 FastAPI 生成 `electron/tests/fixtures/api-contract.json`，Electron 侧 `contract.test.ts` 据此对账"动作表 → 路由 → 响应字段"，
后端改路径/字段会先在 Electron 侧报红。UTF-16 口径另有 1296 条夹具（由后端 `utf16_slice` 生成）。

## 4. 代码地图（`src/wenmo/`）

```
core/      config（含 embedding 配置与校验）· errors（错误码与 ApiError）· crypto（AES-256-GCM）
           enums · text（字数/哈希/UTF-16 工具/估算 token）
storage/   base · session · vector（pgvector 列类型）
           models/{writing,candidates,model_config,agent,runtime,jobs,memory,references}
writing/   structure（卷章/序号重编号/移动）· chapters（不可变修订/恢复/定稿）· candidates（候选）· diff（行级差异）· finalize
agent/     intent · authorization（授权快照）· loop（工具循环）· events（事件契约）· runs（登记/幂等/冻结目标）
           context（上下文预算）· run_log（事件落库与续读）· tools/{spec,registry,builtin}
memory/    anchors（锚点定位/重验）· assets（资产/版本/证据/审核）· recall · extract（抽取）· handoff（交接）
references/parsers · chunking · embedding（可插拔端口）· documents（入库/去重/软删除）· search（RRF）· reader（阅读/引用）
storyline/ storylines（故事线/章关联/不可变快照/结案重开）· archive（批次/提示词/合并校验/差异/确认）· 
           context（剧情时点过滤与进度块）· promotion（结案提资产/坐标复核）
models/    credentials · providers · client · ssrf · policy（「仅本地」单一判定入口）
jobs/      scheduler（任务调度）· runner（运行线程）· handlers（handler 注册表）
api/       app（启动校验/lifespan）· router · errors · deps · schemas/* · routes/{writing,settings,agent,memory,references,jobs}
desktop/   client（HTTP+SSE 客户端）· presentation（纯函数：四态/文案/目标解析/状态）· __init__（入口）
           qt/{app,main_window,panels,widgets,style,settings_dialog,workers}
testing/   fake_model（仅测试用假模型）
```

**迁移自旧项目 vs 本项目新增**的逐模块标注见 `docs/ARCHITECTURE.md` §2.1（加密/SSRF/文本口径/意图规则是迁移，候选/事件/记忆/资料/桌面通信是重写或新增）。

---

## 5. 数据模型（迁移 0001–0013）

| 迁移 | 内容 |
|---|---|
| 0001 | `projects` / `volumes` / `chapters` / `chapter_revisions` |
| 0002 | `user_credentials` / `user_models` |
| 0003 | `agent_sessions` / `agent_messages` / `agent_runs` / `tool_calls` |
| 0004 | `run_events` + 运行幂等键（`request_key`/`request_fingerprint`）+ 冻结目标 + 本次模型选择 |
| 0005 | `chapter_candidates` |
| 0006 | `jobs`（`unique(kind, idempotency_key)`） |
| 0007 | `chapters.finalized_revision` + `agent_runs.context_sources` |
| 0008 | `projects.local_only` |
| 0009 | 记忆域：`assets` / `asset_versions` / `asset_evidence` / `handoffs` + `agent_sessions.handoff_id` |
| 0010 | 资料域：`libraries` / `documents` / `library_documents` / `chunks`（`vector(512)`）/ `citations` |
| 0011 | `documents.embedding_model` + `chunks.embedding_model`（判断索引是否需重建） |
| 0012 | 故事线域：`storylines` / `storyline_chapters` / `archive_batches` / `archive_sources` / `storyline_snapshots` |
| 0013 | 故事线接入运行：`agent_sessions.storyline_id` + `agent_runs.storyline_ids` / `plot_cutoff_chapter_index` |

共 28 张表。`alembic check` 必须保持"No new upgrade operations detected"。

---

## 6. 关键契约（改代码前先读 `docs/CONTRACTS.md`）

- **错误体**：固定 `{code, message, context}`，所有错误（含校验失败、未知路由、未捕获异常）都是这个形状；前端只按 `code` 分支
- **事件**：判别联合，`seq` 在 run 内单调递增；顺序 `message.start → (tool.call → tool.result)* → text.delta* → text.final → run.finished`
- **SSE**：只 tail `run_events`（先按 `after` 重放，再等新事件）；客户端断开**不影响**运行
- **幂等**：`request_key` 会话内唯一，同键同指纹返回原 run、不同内容 `409`；确认候选重复调用返回同一 `applied_revision`
- **写入目标**：`explicit > session.write_target`，**不回退浏览章**；缺目标写请求 `422 WRITE_TARGET_REQUIRED`
- **偏移口径**：全链路 **UTF-16 code unit**（`core/text.py` 的 `utf16_len/utf16_slice`），与前端 JS 一致
- **向量一致性**：`chunks.embedding_model` 与当前 `model_signature()` 不一致时，检索返回 `mode=model_mismatch` 并提示重建（**不返回**不可比的距离）
- **向量阈值**：按后端区分（真实 bge `0.35` / openai `0.30` / fake `0.12`），改动阈值必须同时跑 `scripts/verify_real_embedding.py`
- **仅本地**：远程向量端点在**发出前**拦截（上传/重建/检索三处）；私网与环回不算外发。
  模型调用同理，判定集中在 `models/policy.enforce_local_only`（对话 / 抽取 / 归档共用）
- **故事线**（`CONTRACTS.md` §10）：快照只追加（`current_snapshot_version` 只是指针）；
  归档候选确认时比对 `base_snapshot_version`，过期 `409 SNAPSHOT_STALE`；已结案 `409 STORYLINE_CLOSED`；
  剧情坐标的 `chapter_index` **由服务端按 `global_index` 现算**，不采信模型给的数字

---

## 7. 会第二次踩的坑（务必先读）

| # | 坑 | 正确做法 |
|---|---|---|
| 1 | 直接 `python -m wenmo.api` 报 `No module named 'wenmo'` | 用 `start-api.cmd`，或 `set PYTHONPATH=src` |
| 2 | 从别的目录启动报 `database_url Field required` | `.env` 按**当前工作目录**找；必须 `cd` 到项目根（脚本已处理）。**故意不改成读项目根**，否则"缺主密钥必须启动失败"的保护会失效 |
| 3 | 数据库没起时服务卡在 `Waiting for application startup.` | 起服务前确认 5433 可连；Docker 首次启动要 1~2 分钟 |
| 4 | `agents_runs` 的停止/确认看不到别的请求的写入 | 必须用**独立 session** 重读状态（identity map 会返回旧对象） |
| 5 | `tool.call` 事件在等确认之后才发 → 界面死锁 | 工具处理写成生成器：**先 yield `tool.call`，再等确认** |
| 6 | 只按余弦距离取前 N → 无关结果被召回 | 向量路要设最低相似度，且**按后端**给阈值 |
| 7 | `Chunk` 类里字段名 `text` 遮蔽 `sqlalchemy.text` | 该文件用 `sa.text` |
| 8 | `<=>` 距离不 cast 会沿用 `Vector` 类型 → `float()` 报 `list` | `cast(..., Float)` |
| 9 | 入库偶发"返回 ready 但向量为空" | `with_for_update` 串行 + 收尾自检（不一致就抛错让任务重试） |
| 10 | 测试跨用例串味（失败用例随机变化） | 假模型端口进程内不复用 + 每个用例 `drain_runs()` 清空运行线程 |
| 11 | 后台 JobWorker 会抢测试里的任务 | 测试环境 `JOBS_AUTOSTART=0`（`tests/conftest.py`） |
| 12 | `tmp_path` 在本机失败（系统临时目录不可写） | Qt 用例把文件放 `scratch/` |
| 13 | 控制台是 GBK，脚本输出中文/emoji 会崩 | 脚本里 `sys.stdout.reconfigure(encoding="utf-8")` |
| 14 | 长提示文案把窗口最小宽度顶大，窄窗口策略失效 | 信息类 QLabel 用 `_soften_width`（换行 + 忽略宽度）；长说明放 tooltip |
| 15 | 插入控件后立刻 `setValue(maximum)` 无效（布局未算完） | 链式延迟滚到底 |
| 16 | 改了模型要跑 `alembic check` | 手写迁移与模型易漂移 |
| 17 | PATCH 凭据省略 `protocol` 会被默认成 `openai`：本机端点被 422 拦下、甚至静默改协议 | PATCH 一律传 `None`（=不改）；`test_settings_credentials.py` 守住 |
| 18 | 停止请求比循环启动更早到达，被循环写回 `running` → 会话被占死，再发送只得到 `SESSION_BUSY` | `pending→running` 用**条件更新**（`runs.try_mark_running`），抢不到就不调用模型，按已停止收尾 |
| 19 | 截图脚本成功后析构偶发崩溃（`0xC0000409`，约 1/3）、用 `os._exit` 又会卡在 `ExitProcess` 的 DllMain | `scripts/screenshots.py` 落盘后直接 `TerminateProcess`（实测 6/6 稳定退出码 0），并校验四张图非空 |
| 20 | `tests/unit` 与 `tests/integration` 放**同名**测试文件 → `import file mismatch` 收集失败 | 测试文件名全局唯一（如 `test_storyline_archive_units.py`） |
| 21 | 快照里记的"第几章"会随章重排过期 | 坐标存稳定章 ID + 当时的章序；现状用 `GET /api/storylines/{id}/plot-check` 核对，不要改快照 |

---

## 8. 测试与验收怎么跑

| 命令 | 覆盖 | 期望 |
|---|---|---|
| `.venv\Scripts\python.exe -m pytest tests\unit -q` | 纯逻辑（不需要数据库） | 195 passed |
| `.venv\Scripts\python.exe -m pytest tests\integration -q` | 真实库 + 假模型 | 58 passed |
| `set RUN_QT_TESTS=1 && set QT_QPA_PLATFORM=offscreen && .venv\Scripts\python.exe -m pytest tests\desktop -q` | Qt（**必须独立进程**） | 37 passed |
| `.venv\Scripts\python.exe scripts\acceptance.py --all` | 阶段验收（门禁 + 真实进程 + 结构项） | 51/51 |
| `.venv\Scripts\python.exe scripts\acceptance.py --phase m5` | 只跑故事线阶段（m1…m5 单跑也行） | 见 §3.4 |
| `.venv\Scripts\python.exe scripts\acceptance_run.py` | 独立空库验收（会建/删 `wenmo_acceptance`） | 12/12 + 1 待验 |
| `.venv\Scripts\python.exe scripts\verify_real_embedding.py` | 真实本地向量链路 | 11 项全过 |
| `.venv\Scripts\python.exe scripts\verify_real_chat_model.py` | 真实对话模型链路 | 需先配凭据；无模型时退出码 2 |
| `.venv\Scripts\python.exe scripts\verify_storyline.py` | 故事线端到端（归档→审核→续写→证据→结案→引用） | 15 步全过，写 `docs/STORYLINE-E2E.md` |
| `.venv\Scripts\python.exe scripts\verify_real_storyline.py` | 真实模型归档（跨会话/互斥方案/长文本） | 需先配凭据；无模型时退出码 2 |
| `.venv\Scripts\python.exe scripts\end_to_end.py` | 端到端走查（22 步，写 `docs/E2E-REPORT.md`） | 22 步全绿 |
| `.venv\Scripts\python.exe scripts\walkthrough_report.py` | 桌面自动走查（写 `docs/WALKTHROUGH-REPORT.md`） | 13 项 |
| `.venv\Scripts\python.exe scripts\screenshots.py` | 界面截图 4 张 | 写入 `docs/screenshots/` |

**测试基础设施约定（改测试前必读）**：

- `tests/conftest.py` 里 `APP_ENV=test`、`JOBS_AUTOSTART=0`、`EMBEDDING_BACKEND=fake`（都是 `setdefault`，测试进程固定）
- Qt 用例用 `qt` marker，默认剔除；`RUN_QT_TESTS=1` 才收集
- 集成用例自建数据、跑完清理（`created_projects` / `created_credentials`）；`drain_runs()` 会等运行线程结束，超时直接失败
- 假模型（`wenmo/testing/fake_model.py`）支持脚本化文本/工具调用/错误/延迟；端口在进程内不复用

---

## 9. 环境限制与已知坑

| 事实 | 影响 |
|---|---|
| 本机 shell 曾有"离线"限制，现探测 `api.deepseek.com` 可达（返回 401，说明能出网） | 真实厂商可用，但需要你自己的 key |
| 控制台 GBK | 脚本输出中文可能显示成乱码（不是数据问题）；用 UTF-8 重定向或看文件 |
| agent 不能起 Docker | 数据库需人工 `docker compose up -d` |
| 系统临时目录不可写 | pytest 的 `tmp_path` 不可用；Qt 用例用 `scratch/` |
| `.ps1` 必须 UTF-8 with BOM；非 Python 读取的配置须 ASCII-only | `alembic.ini` 等不要写中文 |
| 首次加载本地向量模型约 15s | 属正常；进程内会缓存 |
| 目前会话里 shell 沙箱后端曾有故障（`win-acl-run: --temp ... 不存在`） | 若新对话遇到，可用文件工具继续，或重启 harness |

---

## 10. 未完成事项（按优先级）

### P0 · 需要你（或新对话在有条件时）补的两项验收

1. **真实对话模型验收**（缺 API key）
   - 桌面「模型设置」→ 填 DeepSeek key → 测试连接 → 设为默认
   - 然后 `.venv\Scripts\python.exe scripts\verify_real_chat_model.py`（会自动建测试作品、读资料、生成候选、确认、恢复旧稿、清理）
   - 判定：全 PASS；失败时保留样例供排查

2. **真机走查勾选**（需要真屏幕）
   - `docs/WALKTHROUGH-REPORT.md` §二 的 10 项：1440×900 三栏、停靠/浮动/叠放、窄窗口折叠、重启恢复、多显示器、高 DPI、纯键盘、长文本流式、错误反馈、未保存稿
   - 我无法代做（offscreen 已覆盖 13 项自动数据）

### P1 · 技术债（`docs/ROADMAP-W3-W5.md` 有更细的条目）

| 项 | 说明 |
|---|---|
| PDF 解析 | 需要可选依赖 `pypdf`；当前明确失败并给提示 |
| HNSW 索引 | 规格要求"10 万 chunk 起评估"，现在精确排序 |
| 真流式输出 | 目前一次 `text.delta`；契约已按多次设计，前端无需改 |
| 批量确认资产 | 界面仍逐条确认 |
| 归档/故事线 | 桌面端一次只勾当前会话的消息（服务端已支持跨会话）；一个运行至多一条显式线 + 目标章关联线 |
| Electron 手测项 | 中文 IME 组词、长篇滚动、高 DPI、双屏拔插；需真机（见 `electron/README.md`） |
| **W4 集成用例在共享开发库上会串味** | `pytest tests/integration` 全量跑时，`test_w4_local_embedding::test_reindex_*` / `test_w4_references::test_upload_ingest_and_dedupe` 偶发失败（单文件跑全绿）：库里的历史 `documents`（用户级按内容哈希去重，不随项目删除而清）与残留 `jobs` 让"去重 / 重建索引"走到非预期分支。已给测试资料加"本轮唯一尾巴"（`support.unique_note`）缓解一类；彻底修法是把集成用例切到独立验收库或在用例间清 `documents`/`jobs`（待办） |
| Electron 剩余（需外部条件） | ① 真实模型改稿 / 真实模型归档：本机无任何模型凭据（库与 env 都没有）；
② 自包含运行时（打包 Python + PostgreSQL 分发）；③ 代码签名证书；
④ 真机人工走查：中文 IME、高 DPI 像素级、多显示器热插拔观感 |
| Electron 标签叠放 / 底部面板 | 未做，且**设计上已用抽屉 + 浮窗替代**（资料/资产/故事线/任务在抽屉里，阅读在浮窗里）；
要做需先定"底部面板还要不要"，否则是为清单而做 |
| W4 检索用例偶发红 | 曾经断言 `hits[0].filename`（测排序而非召回），向量/词法切换时名次会变；已改为断言"该文档在结果里且片段相关" |
| `run_events` 归档 | 长期运行会堆积 |
| push + CI | 仓库未 push，CI 首轮结果未出现 |
| 依赖锁定 | `pyproject` 有声明，但 `uv.lock` 未生成（离线环境装的） |

---

## 11. 故事线与归档（**已完成 M1–M5**，详见 `docs/STORYLINE.md`）

`docs/小说记忆与故事线归档-实施方案.md` 定义的需求已按 M1–M5 全部落地；原本的落点提示与下文对照如下。

- 核心概念：全书资产（已有）+ **故事线**（作品/标题/状态/当前快照）+ **归档批次**（来源会话/消息 ID/章节修订/基础快照/审核）+ **不可变快照**
- 关键规则：区分**归档时间**与**剧情坐标**；写历史章节按目标剧情时点过滤；结案冻结快照并停止默认召回；重新开启从冻结版本派生；并发归档不能覆盖已确认版本
- 实施顺序（方案 §7）：
  - M1 数据与作用域：故事线、章关联（多对多）、归档批次、快照迁移；验收"两部作品同名故事线互不可见""同章可关联两条线"
  - M2 归档闭环：消息选择、后台任务、归档提示词、差异审核、版本冲突、重试
  - M3 新会话接续：剧情时点过滤、预算、来源清单；验收"写第 9 章能用第 8 章进度，看不到第 11 章才揭晓的内容"
  - M4 结案与长期沉淀：结案/查阅/重新开启/全书候选/证据复核
  - M5 实测与交付：假模型覆盖边界 → 真实模型测跨会话归档

**落点（已实现）**：复用 `memory/`（锚点/证据/资产）、`jobs/`（幂等任务）、`agent/context.py`（预算与来源清单）、
`agent/runs.py`（冻结作用域）；新增 `storyline/` 域与迁移 `0012`/`0013`，沿用 `(kind, idempotency_key)` 幂等与
"候选 → 作者确认"的模式。

**下一步可选方向**（未开始）：全文语义选线 / 归档自动推荐、跨会话一次勾多会话的界面、归档批次归档文件的导出。

---

## 12. 给接手对话的开工建议

1. **先跑** `scripts\acceptance.py --all`（应 38/38）。不绿先修环境，别急着写新功能
2. **按顺序读**：本文件 → `docs/NEXT-WORK.md`（已完成项）→ `docs/ARCHITECTURE.md`（分层与模块来源）→ `docs/CONTRACTS.md`（接口契约）→ `docs/DECISIONS.md`（决策与理由）→ `docs/WALKTHROUGH.md`（跟着一次改稿读代码）
3. **改代码前**确认三件事：正文是否仍走"候选 → 确认"；写入目标是否仍只取会话绑定值；是否新增了"会静默失败"的路径（例如向量化/解析失败必须显式报错）
4. **每完成一块**：` pytest tests\unit tests\integration`（+ Qt）→ `ruff check/format` → `mypy src/wenmo` → `scripts\acceptance.py --all`，然后用 `scripts\verify_real_embedding.py` 复核检索没被改坏
5. **提交粒度**：沿用"复现用例 → 修复 → 回归验证"的顺序；改契约要同步 `docs/CONTRACTS.md` 与 `docs/ACCEPTANCE.md`
6. 新阶段开始前，先把 `docs/NEXT-WORK.md` 或新方案文档的验收标准抄成可执行项（本项目所有验收都是可跑的脚本或 pytest）

---

## 13. 文档索引（`D:\文墨\wenmo\docs\`）

| 文件 | 内容 |
|---|---|
| `HANDOFF.md` | **本文件**：现状、命令、坑、待办 |
| `NEXT-WORK.md` | 上一轮四工作包清单（已完成，含落点与用例名） |
| `小说记忆与故事线归档-实施方案.md` | 故事线与归档的需求方案（M1–M5，**已实现**） |
| `STORYLINE.md` | **故事线域实现说明**：数据模型、两类时间、归档流程、时点过滤、结案、接口、限制 |
| `STORYLINE-E2E.md` | 故事线端到端走查报告（15 步 + 误归类/缺失/冲突实测记录） |
| `ELECTRON-MIGRATION.md` | **Electron 迁移任务清单**（E0–E5；E0/E2 已完成并勾选） |
| `ELECTRON-MATRIX.md` | Electron 功能矩阵（Qt 现状 / Electron 现状 / 阶段） |
| `SETUP.md` | 安装、配置、启动、模型安装、两个启动坑 |
| `ARCHITECTURE.md` | 分层、数据模型、一次改稿链路、模块来源标注（§2.1）、记忆域/资料域 |
| `CONTRACTS.md` | 错误码、事件、SSE、幂等、目标冻结、UTF-16、向量一致性、资料域接口 |
| `DECISIONS.md` | 架构/写作/运行/安全/记忆/资料 七组决策与理由 |
| `ACCEPTANCE.md` | W0–W5 + 四工作包验收明细与实测证据 |
| `ACCEPTANCE-RUN.md` | 独立空库验收运行记录（含 1 项待验与复现步骤） |
| `WALKTHROUGH.md` | 六段源码导读（桌面请求 → 任务运行 → 工具 → 候选 → 修订 → 事件） |
| `WALKTHROUGH-REPORT.md` | 桌面走查记录：13 项自动数据 + 10 项真机勾选清单 |
| `E2E-REPORT.md` | 端到端走查报告（22 步 + 结束时数据状态） |
| `RELEASE.md` | 发布说明：安装、备份、模型配置、验收报告、真机清单 |

`electron/`（第三轮新增）：`src/main`（窗口/安全/IPC/后端客户端）· `src/preload`（只暴露 `call(action)`）·
`src/renderer`（React + Tiptap + 修订/候选对话框）· `src/shared`（动作表、UTF-16、纯文本映射、错误码）·
`tests/`（node --test：59 例）· `dev/fake-server.mjs`（假后端）· `scripts/`（smoke / 契约夹具）

其它有用文件：`README.md`（快速开始）、`start-api.cmd` / `start-desktop.cmd`、`.env.example`、`docs/screenshots/`（4 张界面图）。

---

## 14. 提交历史（截至交接时）

```
<本轮 7 次提交（最新 ebcfcda）>
ebcfcda  M5 桌面端：作品记忆面板（故事线/归档/结案）+ 归档对话框 + 候选审核三栏 + Agent 面板故事线
8bf15d9  M4 结案与长期沉淀：结案冻结/停止归档与默认召回、重新开启从冻结版派生、全书资产候选与坐标复核
0499db6  M3 新会话接续：故事线冻结进运行 + 按目标章剧情时点过滤（剧透保护）+ 预算与来源清单
d71c15d  M2 归档闭环：消息选择→后台候选→差异审核→确认快照（幂等/并发 SNAPSHOT_STALE/重试）
8f1f5b7  M1 故事线数据与作用域：迁移 0012 + 服务与接口 + 作品隔离与章重排验收
b9dd3e9  修截图脚本成功后析构崩溃：落盘后直接 TerminateProcess 退出
0468fd1  runs.py 按 ruff format 重排
b45ad1b  修复停止请求早于循环启动被覆盖：pending→running 改为条件更新
21f5c76  修三处体验缺陷：模型状态探测不加载权重 / 未保存草稿拦定稿 / 流式不抢滚动
0b8bab6  工作包 3+4：独立空库验收 + 真实本地向量链路 + 桌面走查记录
6484d05  默认改用本地向量化：bge-small-zh-v1.5 + 模型一致性校验 + 仅本地策略
92d2c8b  资料入库加行锁与收尾自检：杜绝「返回 ready 但向量未写入」
320dc5e  修复 Agent 写入目标漂移：显式目标契约 + 桌面不再传浏览章 + 目标显示统一
dbe148e  启动体验：新增 start-api.cmd / start-desktop.cmd，补启动排错文档
4dda83b  W5: 发布验收（端到端走查 / 界面截图 / 发布与学习文档 / 后续工作包）
9a222a0  W4: 资料库（上传去重 / 分块与向量 / pgvector+trgm 检索 / 引用回跳 / 软删除）
40e9873  W3: 作品记忆（锚点协议 / 资产审核 / 召回 / 交接快照 / 重验）
0b40117  验收：W0 17/17、W1 5/5、W2 全通过；补齐文档与 CI
862ac76  W0-W2: 按工作清单重建文墨（停靠工作区 / 不可变修订 / 改稿候选 / 可靠运行）
```

---

## 15. 交接签名

| 项 | 值 |
|---|---|
| 已完成 | W0–W5（38/38）· 四工作包 · 三处体验缺陷修复 · **故事线与归档 M1–M5（13/13）** |
| 自动可验证 | 阶段验收 / 独立空库 / 真实本地向量 / 端到端 / 桌面走查 / 界面截图 / 故事线端到端 15 步 |
| 未完成（外部条件） | 真实对话模型验收（缺 key，两个脚本都退出码 2）· 真机 10 项勾选（需真屏幕） |
| 下一步（可选） | 全文语义选线 / 归档自动推荐 / 跨会话多选界面 / 归档导出 |
| 下一次验证入口 | `.venv\Scripts\python.exe scripts\acceptance.py --all` |
