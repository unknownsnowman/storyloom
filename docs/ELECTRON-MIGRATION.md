# 文墨 Electron 前端迁移工作清单

目标是让 Electron + Tiptap 成为 Windows 默认客户端。FastAPI、PostgreSQL、Agent、RAG、记忆及后台任务继续作为现有服务运行。迁移期间保留 Qt 作为功能对照与回退入口，两端共用作品和修订数据。

当前起点是 electron/ 下的写作原型。前端构建与 Tiptap 挂载已有验证，真实章节读写、中文输入和选区仍待验收。下列各项是迁移工作。

| 阶段 | 交付 | 依赖 |
|---|---|---|
| E0 | API 基线与 Electron 工程边界 | 现有原型 |
| E1 | 可自由布局的写作工作区 | E0 |
| E2 | Tiptap 正文、版本与改稿闭环 | E1 |
| E3 | Agent 会话与可靠运行 | E0，可与 E2 并行 |
| E4 | 资料、全书记忆与故事线 | E1；Agent 联动依赖 E3 |
| E5 | Windows 安装与默认客户端切换 | E1–E4 |

## E0 · 工程与接口基线（已完成）

- [x] 对照 Qt 页面和已有 API 列出功能矩阵，记录 Electron 已实现、待迁移和两端共用的能力。 → `docs/ELECTRON-MATRIX.md`
- [x] 将原型拆分为主进程、preload、渲染层、API 客户端和公共 UI（React + TypeScript + esbuild 三产物）。 → `electron/src/{main,preload,renderer,shared}`
- [x] 固定依赖和锁文件。处理原型所用 Tiptap 依赖的弃用提示（`@tiptap/pm/history` → 官方 `UndoRedo`），验证干净安装（`npm ci`）、构建与启动。
- [x] IPC 按动作开放（18 个动作 + UUID/参数/发送方校验）；渲染进程 `sandbox`+`contextIsolation`+CSP `connect-src 'none'`；模型密钥由后端管理，主进程持有地址与令牌。
- [x] 建立假后端（`electron/dev/fake-server.mjs`）用于界面开发；真实 API 契约测试（`verify-api-contract.py` 生成夹具 + `contract.test.ts` 对账）。

## E1 · 桌面工作区

- [x] 默认左侧 Agent、中间目录、右侧 Tiptap（目录可折叠）。资料/资产审核/任务面板属 E4，尚未存在。
- [x] **自由停靠（本轮补齐）**：布局从三栏平铺换成**版本化布局树**（分割 / 标签组 / 隐藏 / 浮出 /
  折叠，`shared/dock-model.ts` + 21 单测），渲染器 `components/DockView.tsx` 支持
  拖动标签停靠（边缘分割 / 中央成组 / 组内重排，落点预览按几何判定）、分隔条拖拽与最小尺寸、
  面板菜单与 Ctrl+1/2/3、Ctrl+Shift+L；旧三栏配置自动迁移，布局以 `version: 2` 原子落盘。
  抽屉里的**资料 / 资产审核 / 故事线 / 任务**已是可停靠面板（顶栏「面板」菜单停靠/关掉，面板自己取数据；资料面板以 embedded 形态停靠，不再画遮罩与关闭按钮）。
  **浮出成独立窗口与停回来**已落地：`main/panel-window.ts` 用同一套安全基线建窗
  （载 `panel.html?panel=<id>`），几何按面板记 `panel-bounds.json` 并夹回可见屏幕；
  浮出时面板从布局树摘掉（单实例），关掉浮窗/浮窗按钮/菜单「收回」三条路都能停靠回来。
  正文与对话**不提供浮出**（两份编辑缓冲 / 重复 SSE）。
- [x] 面板支持**拖拽改宽、折叠、隐藏、重新打开、恢复默认**（Ctrl+1/2/3 显隐、Ctrl+Shift+L 恢复默认）。
  **面板叠放**：目录与对话可叠成一栏（顶栏「叠放」切换，标签切换、当前栏宽度决定列宽，
  隐藏的那一栏不会叠出空栏；再点回到并排，宽度不丢）。规则在 `shared/layout.ts`（单元测试 5 例）。
  资料阅览器是独立浮窗（见下一条），不占栏位。
- [x] 保存布局（`userData/wenmo-layout.json`，主进程落盘、临时文件+改名）；窄窗口（<1080）自动折叠目录、变宽还原且尊重手动折叠。
- [x] **资料浮窗**（独立窗口 `reader.html`）：与主窗口同一套安全基线（sandbox / contextIsolation / CSP `connect-src 'none'`）、同一套动作通道；位置落 `userData/reader-bounds.json`，开窗与显示器变化时都按**当前真实屏幕**重新夹（`shared/window-bounds.ts`：交集够就保留、只剩一条边就平移、副屏被拔就居中回主屏、超大就收缩），避免"窗口存在但看不见"。自检实测：浮窗打开 → 正文真的从后端读到 → 位置在可见屏幕内 → 关闭后落盘。
  仍未真机验证：高 DPI 缩放下的像素级表现、多显示器热插拔的实机手感（夹回逻辑已有单测）。
- [x] 作品切换、卷章树、**新建作品/卷/章、重命名、卷内上下移**、空状态、失败提示、未保存提示、键盘焦点（Ctrl+1/2/3）。
  **跨卷拖放**：章行可拖，卷是投放区（悬停高亮）；落点计算在 `shared/tree-dnd.ts`
  （同卷内"摘掉自己再数位置"、落卷标题=该卷末尾、拖回原位=空操作不发请求），
  移动后按后端重排重新拉目录树，不在本地猜 `global_index`。

## E2 · Tiptap 和修订

- [x] 跑通真实章节加载、编辑、保存（纯文本持久化）。连续空行/尾部换行/中文标点/emoji 由 45 例单测覆盖；撤销走官方 `UndoRedo`；**中文 IME 组词与长篇滚动仍需真机手测**（见 `electron/README.md` 手测清单）。
- [x] 建立 Tiptap 位置与后端 UTF-16 区间的**双向**映射（`src/shared/selection.ts`），跨段/边界/硬换行/代理对用例已自动化（16 例 + 后端 1296 条夹具对账）；数据模式自检里选区 0–12 往返一致。
- [x] 迁移修订历史、差异、恢复、定稿与未保存保护：切章/切作品/关窗三选一（保存并继续 / 丢掉改动 / 留在原地）；冲突保留本地草稿并把基准修订换成服务器最新。
- [x] 接入候选预览、确认与拒绝：同时展示依据版/当前正文/候选内容，过期候选不给确认。
- [x] 验收「选中跨段文字 → 生成候选 → 只替换选区 → 保存新修订 → 恢复旧稿」：动作层由契约测试覆盖（选区候选创建、确认、恢复、过期 409），界面链路覆盖到选区映射与候选对话框；真机手测清单见 README。富文本持久化另立迁移项。

## E3 · Agent 会话与运行

- [x] 迁移会话列表、历史、消息引用、新建（`sessions.*` + `runs.create` 带 `references`），以及「从此处继续」（`handoffs.preview/create` + 新会话带 `handoff_id`；交接只带上下文、不带写入授权）。浏览章与写入目标在面板上分两行显示、互不顶替。
- [x] 迁移动作与工具卡、模型临时选择、确认、停止及运行来源（工具卡四态、`runs.confirmCall`、`runs.stop`、`context_sources` 面板）。SSE 由**主进程代理**，渲染层按 `seq` 去重；流结束用 `runs.get` 对账。
- [x] 保留请求幂等和同会话单运行限制（`request_key`；`SESSION_BUSY` 时接管原 run 并继续流）。停止先显示「正在停止」，等 `run.finished` 才恢复可发送。
- [x] 迁移模型设置、连接测试、默认模型及「仅本地模型」选项（`settings.*` + 作品 `projects.patch`；密钥只回显末 4 位）。运行级临时模型选择仍在 Agent 面板。
- [x] 假模型已覆盖整链（选区改写 → 运行 → 候选 → 确认 → 恢复旧稿），并且补齐了两种"运行中出事故"的语义：
  **运行中切章**（写入目标冻结在本次运行，下一次才用新目标）与**目标修订过期**
  （候选基于冻结修订；确认 `409 CANDIDATE_STALE`，不覆盖作者后来写的内容）——
  `tests/integration/test_run_target_freeze.py`。断线重连另有 `test_agent_flow.py` / `test_runtime_reliability.py`。
- [ ] **真实模型**改稿与真实模型故事线归档仍待验：本机没有任何模型凭据（数据库与 env 都没有），
  这是唯一一处"语义已验、供应商行为未验"的缺口。

## E4 · 资料、记忆与故事线

- [x] 迁移资料列表、后台进度、索引重建、搜索、全文窗口（含高亮与前后翻页）和引用回跳；
  上传走主进程系统文件框 + 原始字节 POST。作品隔离由后端保证（跨作品 403），
  「来源撤回」用 `citations.verify` 的 `reason` 区分并在界面显示。
  正文里的引用标记用 **ProseMirror decoration**（不是 mark）：只画不改，正文仍是纯文本；
  **标记只按正文锚点画**（`citations.chapter_start/chapter_end`，迁移 `0014_citation_anchor`）——
  来源文档偏移与章节偏移是两个坐标系，混用会标错位置；没锚点的引用（历史数据 / 没选正文就引用）不画标记。
  点标记会在浮窗里打开这条引用的来源原文。
  未做：批量上传/拖放上传、资产批量确认与导出。
- [x] 迁移**任务面板**：`jobs.list/get/retry`（按创建时间倒序，`retryable` 以后端为准）；状态说人话（`ok`=已完成、`needs_review`=待审核，绝不把"待确认"写成"完成"）、失败原因原文折行显示；排序把"要人处理"的放最前；重试只在后端说可重试时给按钮。自检 7 项（面板/预置任务/失败在最前/原因可见/可重试数/重试回报/失败数下降）。
- [x] 迁移全书资产列表、审队队列分组、证据跳转（回章节并选中）、确认/拒绝、冲突裁决；
  界面明确标注「已确认事实 / 待复核 / 待补证据」与 `participates`（是否参与写作）。
  批量确认是**客户端串行**（后端没有批量端点）：先算「哪些不能确认」并逐条列原因
  （冲突 = `needs_review` + note 含「不一致」，批量确认会替作者选版本，所以必须逐条裁决），
  执行后如实回报成功数与失败码。资产导出走主进程系统保存框写 Markdown 清单（按参与状态分组、
  带证据数），自检用 `WENMO_SMOKE_EXPORT` 固定路径（只在 `--smoke` 下生效）。
- [x] 迁移故事线归档：标签页列故事线（章节覆盖、待审批次、快照版本）、故事线详情（当前快照条目、
  场景坐标、批次历史）、批次审核（新增/更新/丢弃差异、缺坐标等问题清单、逐条接受/拒绝/改后接受）、
  重试、快照历史（按版本回看，只读）、结案预览与结案/重开。冲突语义与后端一致：基础快照过期
  回 409 `SNAPSHOT_STALE`（带 `current_version`），已确认批次 409 `ARCHIVE_BATCH_NOT_REVIEWABLE`。
  归档入口是跨会话消息选择对话框（可同时勾多个会话里的消息，一次提交一个批次；已结案/空来源在
  界面先挡，后端也会以 409 `STORYLINE_CLOSED` / 422 `ARCHIVE_SOURCE_INVALID` 拒绝）。
  未做：真实模型归档（本机没有可用模型）。
- [x] 迁移 Agent 显式选线与上下文来源面板：对话面板「故事线」下拉（自动 = 按目标章关联进行中的线；显式 = 之后的新运行都带上它，已结案的线也可选并在界面标注）；运行状态栏显示这次运行冻结了哪几条线，上下文来源面板逐条列出含/省略原因。选线走 `sessions.storyline`（`null` = 移除，跨作品 422）。整链验收「多会话归档 → 确认 → 新会话续写 → 回写旧章时过滤后续揭晓 → 结案」的 Electron 侧数据自检覆盖选线 + 运行带线 + 结案，跨会话消息多选仍待补（见上一条）。
- [x] **Agent 按需检索已接入**：后端补了只读工具 `reference_search`（`query` + `top_k`，返回
  `hits[]`：`document_id`/`filename`/`chunk_id`/`start`/`end`/`text`/`score`）；
  前端工具卡直接列出命中片段，点一条就在**资料浮窗**里打开原文（`document_id + start`，UTF-16 偏移）。
  验收：运行日志出现实际资料命中（工具卡带 `hits`）、命中坐标可回跳、查不到不算失败（`ok=true` + 空 hits）、
  未绑作品/空查询明确失败。`tests/integration/test_agent_reference_tool.py`（4 例）+ 自检 4 项。

## E5 · Windows 发布与切换

- [x] 主进程管理本地 API 的启动、健康探测、退出和日志：**先探测再启动**（已有服务就沿用，不撞端口）、**只关自己拉起的进程**（外部实例/手动模式一律不碰）、日志落 `userData/logs/api.log` 并按尾部归因（`DB_NOT_READY` / `PORT_IN_USE` / `PYTHON_ENV_BAD` / `API_START_FAILED`）；界面显示「外部服务 / 本机托管 · 状态」并可「重启服务」。显式 `WENMO_API_BASE` = 只连不管；`WENMO_MANAGED_API=0` = 完全手动。真实验证 `scripts/verify-api-lifecycle.mjs`（启动 → 健康 → 退出释放端口）。未做：把 PostgreSQL 与本地向量模型打进安装包（分发方式仍走 docs/SETUP.md）。
- [x] **便携包**（`electron/scripts/package-portable.mjs`）：Electron 运行时 + 已 bundle 的前端组装成可双击目录，并真的把产物拉起来跑自检（验证 `__dirname` 路径、preload、CSP 在打包后仍成立）；没有后端时降级为「手动模式 + 明确原因」而不是白屏。
- [x] **生成 Windows 安装包（NSIS）**：`electron-builder` + `electron-builder.config.cjs`
  （`npm run dist:win` → `dist-release/WenMo-Setup-<version>.exe`；可改安装目录、非单用户、
  `asInvoker` 不提权、卸载保留用户数据）。**本机实测装→跑→卸**：
  `electron/scripts/verify-installer.mjs` 静默安装到 `.scratch/install` → 校验 `文墨.exe` + `resources/app.asar` →
  跑 `--smoke` 通过 → 静默卸载干净。
  未做/需人工：代码签名（无证书，Windows 会提示未知发布者）、干净机器上的升级与故障恢复走查、依赖许可清单复核。
- [x] **可量化的部分已量出来**（`electron/scripts/measure-perf.mjs`，结果落在 `docs/PERF-ELECTRON.md`）：
  启动→可交互、打开一章、12 万字长章加载、长章输入延迟（5 次中位数）、流式运行到终态、
  浮窗渲染进程私有内存（并与主窗口对比）。文档里**明确分开**"自动测量"与"必须真机"两类：
  中文 IME 组词、高 DPI 像素级、多显示器热插拔观感、真实模型流式观感仍待人工走查（已列清单）。
  Qt↔Electron 的能力对照本身在 `docs/ELECTRON-MATRIX.md`，逐行标了覆盖它的验收证据。
- [ ] 完成真实模型改稿和真实模型故事线归档验收。所有写入、归档、检索结果都有可追溯来源。
- [x] **默认启动入口已切到 Electron**（`start-desktop.cmd`：默认拉起 `electron/`；`--qt` 回退到 Qt；`--dry-run` 只打印解析结果，便于无头验证）。**双端数据兼容**已有回归：`tests/integration/test_desktop_compat.py` 让 Qt 客户端（真实解析代码）与 Electron 动作表路径交替读写同一章——修订号、正文往返（含 emoji）、409 `STALE_REVISION` 语义、UTF-16 码元偏移（切在代理对中间向外取整）逐项对齐。整体回退仍未撤回：Qt 客户端继续保留，直到矩阵逐项验收完成。

## 首个交付切片

先完成 E0 和 E2 的真实章节读写、修订冲突与选区映射，再接通 E3 的最小改稿流程。首个演示用例是「进入作品 → 打开章节 → 选区改写 → 检查差异 → 确认 → 恢复旧稿」。这一条跑通后，再逐个迁移可停靠面板、资料和故事线审核。
