# 文墨 Electron 客户端

Qt 桌面端仍在，作为功能对照与回退入口；两者共用同一套后端（FastAPI + PostgreSQL + Agent +
RAG + 记忆 + 后台任务）与同一份正文修订数据。本目录是 Electron 客户端（React + TypeScript + Tiptap）。

## 目录结构

```
electron/
  src/main/            主进程：窗口、安全策略、IPC、后端 HTTP 客户端（唯一知道服务地址与令牌的地方）
  src/preload/         contextBridge：只暴露 window.wenmo.call(action)
  src/renderer/        渲染层：React + Tiptap（无网络权限；所有数据经 IPC）
  src/shared/          两端共用：动作表（IPC 白名单）、UTF-16 口径、纯文本映射、错误码、API 类型
  tests/               node --test 单元/契约测试（原生跑 .ts）
  dev/fake-server.mjs  假后端（界面开发，不需要数据库）
  scripts/             smoke、接口契约夹具生成（Python 侧）
  dist/                构建产物（git 忽略）
```

## 常用命令

```cmd
cd /d D:\文墨\wenmo\electron
set npm_config_cache=D:\文墨\wenmo\electron\.npm-cache   :: 沙箱环境必须；否则 npm 写 AppData 会被拒
npm ci --ignore-scripts                                  :: 依赖按锁文件安装（原因见"沙箱限制"）
npm run typecheck                                        :: tsc --noEmit（strict）
npm run test                                             :: node --test（41 例）
npm run build                                            :: esbuild 三产物 + 静态文件
npm start                                                :: 构建并启动（需要 Electron 能启动）

:: 假后端（不连数据库）
npm run dev:fake
set WENMO_API_BASE=http://127.0.0.1:8761
npm start

:: 自检（真实 DOM 断言）
node scripts/smoke.mjs                 :: 基础挂载
node scripts/smoke-data.mjs            :: 起假后端 + 真实读写/选区/Agent 整链（推荐）
```

后端默认地址 `http://127.0.0.1:8760`；若后端配置了访问令牌，用环境变量 `WENMO_API_TOKEN`
提供（只在主进程读取，渲染层拿不到）。

## 契约测试（真实后端）

```cmd
cd /d D:\文墨\wenmo
.venv\Scripts\python.exe electron\scripts\verify-api-contract.py   :: 用真实 FastAPI 生成夹具
cd electron && npm run test                                        :: contract.test.ts 对账动作表与响应字段
```

`tests/fixtures/api-contract.json` 由真实应用生成，Electron 侧据此断言：动作表生成的请求路径/方法与
后端一致、前端依赖的响应字段真的存在、过期修订确实回 `409 STALE_REVISION` 且带 `current_revision`。

`tests/fixtures/utf16-cases.json` 由后端 `utf16_slice` 真实实现生成（1296 条），
保证选区/证据区间在两端逐字一致。

## 设计约定（改代码前请先读）

- **渲染层不出网**：CSP 里 `connect-src 'none'`，服务地址与令牌只在主进程；渲染层只能 `call(action)`
- **动作表是唯一契约**：加能力就加动作，不出现裸路径；动作在边界校验 id（UUID）与参数
- **纯文本持久化**：文档模型只有 `paragraph + text (+hardBreak)`，不加格式——
  纯文本存不下格式，装上去只会让作者以为排版丢了
- **偏移一律 UTF-16**：与后端 `core/text.py` 同口径；切片不切开代理对
- **错误只按 code 分支**：`{code, message, context}`，人话在 `shared/errors.ts`

## 沙箱限制（本机开发环境）

| 现象 | 原因 | 处置 |
|---|---|---|
| `npm install` 报 `EPERM spawn` | 沙箱禁止"带管道的 spawn"，npm 生命周期脚本用管道 | 用 `npm ci --ignore-scripts`（electron/esbuild 二进制已在 `node_modules` 里） |
| `npm --version` 报 PowerShell 拒绝执行 `npm.ps1` | 执行策略 | 用 `npm.cmd`，或直接 `node <npm-cli.js>` |
| 跑测试报 `EPERM spawn` | `node --test` 默认每个文件起子进程并捕获输出 | 已改用 `--test-isolation=none`（同进程跑，也更快） |
| Electron 启动 `FATAL: mojo platform_channel` | Chromium 进程间通信需要命名管道，沙箱拒绝 | `node scripts/smoke.mjs` 会识别并退出码 2（待验）；需要完整权限时再跑 |
| npm 缓存写 `AppData` 被拒 | 沙箱只放行工作区 | `set npm_config_cache=<repo>\.npm-cache` |

## 当前进度

见 `docs/ELECTRON-MATRIX.md`（功能矩阵）与 `docs/ELECTRON-MIGRATION.md`（任务清单）。
- **E0 工程与接口基线**：动作白名单 IPC、假后端、真实契约测试
- **E2 正文与修订**：打开 → 编辑 → 保存 → 冲突保留草稿 → 纯文本往返 → 修订历史/差异/恢复 → 候选确认 → 未保存三选一
- **E3 Agent 会话与运行**：会话/历史/写入目标/交接、主进程 SSE 代理 + seq 去重、工具卡（确认/停止）、运行来源、
  设置对话框（凭据/连接测试/默认模型/仅本地/向量化），选区改写可直接「交给 Agent」
  ——`smoke-data.mjs` 一条命令跑通「选区改写 → 运行 → 候选 → 确认 → 恢复旧稿 → 设置 → 交接」

- **E1 资料浮窗**：抽屉「在浮窗打开」→ 独立窗口（同 CSP/preload/动作通道），位置记在
  `userData/reader-bounds.json`，拔屏/改分辨率后自动夹回可见范围（`shared/window-bounds.ts`）
- **E1 跨卷拖放**：章行拖到别的卷（卷高亮为投放区）；落点算法在 `shared/tree-dnd.ts`，原位=空操作
- **E1 面板浮出**：面板菜单「浮出」或把手拖出主窗口 → 独立面板窗（`panel.html`）；关窗/按钮/菜单「收回」停回；
  正文与对话不支持浮出（避免两份编辑缓冲/重复 SSE）；几何见 `userData/panel-bounds.json`
- **E1 面板停靠**：顶栏「面板」把资料/资产审核/故事线/任务停靠进工作区（各自取数据，可拖到任意边）
- **E1 自由停靠**：布局树（分割/标签组/隐藏/浮出），拖动标签停靠 + 落点预览 + 组内重排 +
  分隔条/最小尺寸 + 面板菜单；旧三栏配置自动迁移，`wenmo-layout.json` 以 `version: 2` 落盘
- **E1 面板叠放**：顶栏「叠放」把目录与对话叠成一栏（标签切换；隐藏栏不叠出空栏；宽度保留）
- **E1 桌面工作区（起步）**：三栏（目录/Agent/Tiptap）、拖拽改宽、折叠与显隐（Ctrl+1/2/3）、
  恢复默认（Ctrl+Shift+L）、布局落盘到 `userData/wenmo-layout.json`、窄窗口自动折叠、
  卷章维护（新建作品/卷/章、重命名、卷内上下移）

- **E4 Agent 按需检索**：工具卡列资料命中（文件名 + UTF-16 坐标 + 摘要），点一条在浮窗打开原文
- **E4 任务面板**：抽屉「任务」标签（状态说人话 / 失败原因原文 / 要人处理的排最前 / 后端说可重试才给按钮）
- **E4 资产批量确认/导出**：勾选框 + 批量确认（不能确认的逐条给原因，冲突必须逐条裁决）+
  「导出清单」写 Markdown（系统保存框）
- **E4 资产审核**：抽屉「资产审核」标签（五组队列、版本与证据、确认/拒绝/冲突裁决、证据回跳）
- **E4 资料库（读路径）**：资料抽屉（列表/上传/重建索引/软删除恢复）、检索（语义+词法，降级如实显示）、
  窗口阅读（高亮与翻页）、引用登记/核对（来源撤回要能看出来）、回到章节并选中区间
- **E4 故事线归档**：抽屉「故事线」标签（列表 → 详情 → 批次审核：差异/问题/逐条裁决 →
  重试 → 快照历史 → 结案预览/结案/重开）；冲突以后端为准（`409 SNAPSHOT_STALE` /
  `409 ARCHIVE_BATCH_NOT_REVIEWABLE`），界面不自己发明状态

- **E5 安装包**：`npm run dist:win` → `dist-release/WenMo-Setup-<version>.exe`（NSIS，可改目录、非单用户、
  asInvoker、卸载保留用户数据）；`node scripts/verify-installer.mjs` 装→跑→卸自检
- **E5 性能走查**：`node scripts/measure-perf.mjs` 量启动/开章/长章输入/流式/浮窗内存，写 `docs/PERF-ELECTRON.md`
- **E5 默认入口**：仓库根 `start-desktop.cmd` 默认拉起 Electron（`--qt` 回退 Qt，`--dry-run` 只打印命令）
- **E5 便携包**：`node scripts/package-portable.mjs --verify` 组装可双击目录并拉起产物自检
  （只含客户端；后端分发见 docs/SETUP.md）
- **E5 本地服务托管**：主进程先探测再启动（已有服务就沿用）、只关自己拉起的进程、日志落
  `userData/logs/api.log` 并按尾部归因；状态栏显示「外部服务/本机托管 · 状态」+「重启服务」。
  `node scripts/verify-api-lifecycle.mjs` 真跑一遍启动→就绪→退出释放端口
- **E4 跨会话归档**：「归档消息…」对话框（列全部会话 → 勾会话加载消息 → 逐条可撤 → 一次登记一个批次）
- **E4 正文引用标记**：装饰层画引用区间（只画不改，正文仍是纯文本；旧修订的引用不画）
- **E4 Agent 选线**：对话面板「故事线」下拉（自动/显式，结案线标注）+ 运行状态显示本次冻结的线
  + 来源面板列含/省略原因

下一步：E3 真实模型联调 → E1 剩余（高 DPI 实机走查）→ E4 剩余（资产批量确认/导出）
→ E5 剩余（自包含 Python 运行时；代码签名；真实模型验收）。
