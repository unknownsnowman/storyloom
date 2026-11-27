# Electron 迁移 · 功能矩阵（E0.1）

> 口径：以**后端接口为真值**（`docs/CONTRACTS.md`），逐项标注 Qt 现状、Electron 现状与迁移阶段。
> 阶段：E0 基线 · E1 工作区 · E2 Tiptap/修订 · E3 Agent · E4 资料/记忆/故事线 · E5 发布。
> 「已有」= 本轮之前原型就有；「✅」= 本轮已实现并有自动化验证；「—」= 未开始。

## 1. 工程与接口（E0）

| 能力 | 后端接口 | Qt 现状 | Electron 现状 | 阶段 |
|---|---|---|---|---|
| 窗口与安全边界 | — | PySide6 主窗口 | ✅ 主进程 + preload + 渲染层三段式；`sandbox`/`contextIsolation`、禁新窗口、禁导航、`connect-src 'none'` | E0 ✅ |
| 动作白名单 IPC | — | 不适用（同进程服务层） | ✅ 一条通道 + 18 个动作（`shared/actions.ts`），UUID 校验、参数校验、发送方校验 | E0 ✅ |
| 假后端 | — | 无（一直连真库） | ✅ `dev/fake-server.mjs`（含 409 冲突语义） | E0 ✅ |
| 真实契约测试 | 全部 | 无 | ✅ `scripts/verify-api-contract.py` 生成夹具 + `tests/contract.test.ts` 对账 | E0 ✅ |
| 类型与构建 | — | mypy strict | ✅ `tsc --noEmit`（strict）+ esbuild 三产物 + `node --test` 41 例 | E0 ✅ |
| 依赖锁定 | — | `pyproject`/`uv` | ✅ `package-lock.json`（`npm ci` 一致），Tiptap 3.35（官方 `UndoRedo`，弃用写法已换掉） | E0 ✅ |

## 2. 写作工作区（E1）

| 能力 | 后端接口 | Qt 现状 | Electron 现状 | 阶段 |
|---|---|---|---|---|
| 作品切换 | `GET /api/projects` | 目录面板下拉 | ✅ 下拉框 + 自动载入目录 | E1 起步 |
| 卷章树 | `GET /api/projects/{id}/tree` | 树控件（卷→章） | ✅ 列表（卷→章，标记定稿、字数提示） | E1 起步 |
| 新建作品 / 卷 / 章 | `POST /api/projects`、`/volumes`、`/chapters` | 有 | 动作已开放，界面未做 | E1 |
| 章重命名 / 移动 | `PATCH /api/chapters/{id}`、`POST /move` | 有（含序号重编） | 动作已开放，界面未做 | E1 |
| 可停靠/叠放/浮窗/布局持久化 | — | 7 个 dock + QSettings | 未开始（先做单窗口固定布局） | E1 |
| 窄窗口 / 高 DPI / 双屏回收 | — | 已做 | 未开始 | E1 |
| 空状态与错误提示 | 错误体 `{code,message,context}` | 有 | ✅ 状态栏 + 错误横幅（按 code 出人话） | E1 起步 |
| 主题（暖白/深青） | — | QSS | ✅ CSS 变量 | E1 起步 |

## 3. Tiptap 正文与修订（E2）

| 能力 | 后端接口 | Qt 现状 | Electron 现状 | 阶段 |
|---|---|---|---|---|
| 打开章节 / 编辑 / 保存 | `GET /api/chapters/{id}`、`PUT .../content` | 有（`expected_revision`） | ✅ 加载 / 编辑 / Ctrl+S 保存 / 修订号与字数 | E2 起步 |
| 纯文本往返（空行/尾部换行/emoji） | — | QPlainTextEdit | ✅ 45 例（含 1296 条 UTF-16 夹具对账） | E2 ✅ |
| 未保存保护 | — | 脏稿拦定稿 + 主窗口守卫 | ✅ 脏标记 + 切章确认（三选 UI 待做） | E2 起步 |
| 修订冲突 | `409 STALE_REVISION` | 重载最新并保留草稿 | ✅ 保留草稿 + 基准修订换成服务器最新 | E2 ✅ |
| 修订历史 / 差异 / 恢复 | `GET /revisions`、`/diff`、`POST /restore` | 修订对话框（差异渲染） | 动作已开放，界面未做 | E2 |
| 定稿 / 取消定稿 | `POST /finalize`、`/reopen` | 有（脏稿拦截） | 动作已开放，界面未做 | E2 |
| 选区 ↔ UTF-16 区间 | `references[]`（UTF-16） | QTextCursor 换算 | 纯逻辑已就绪（`shared/utf16.ts` 对账后端），编辑器层待接 | E2 |
| 候选预览/确认/拒绝 | `/candidates*` | 三方差异对话框 | 未开始 | E2 |
| 富文本持久化 | — | — | 明确不承诺（纯文本首版；另立迁移项） | 后续 |

## 4. Agent 会话与运行（E3）

| 能力 | 后端接口 | Qt 现状 | Electron 现状 | 阶段 |
|---|---|---|---|---|
| 会话列表/新建/交接 | `/api/agent/sessions*`、`/handoffs*` | 有 | 未开始 | E3 |
| 发送运行 + SSE | `POST /api/agent/runs`、`GET .../stream?after=` | 有（去重 + 重连） | 未开始 | E3 |
| 工具卡/确认/停止 | `/runs/{id}/confirm`、`/stop` | 有 | 未开始 | E3 |
| 写入目标显示与更新 | `PATCH /sessions/{id}` | 有（目标漂移已修） | 未开始 | E3 |
| 模型设置/连接测试/仅本地 | `/api/settings/*` | 设置对话框 | 未开始 | E3 |
| 运行来源可追溯 | `run.context_sources` | 运行详情 | 未开始 | E3 |

## 5. 资料 / 记忆 / 故事线（E4）

| 能力 | 后端接口 | Qt 现状 | Electron 现状 | 阶段 |
|---|---|---|---|---|
| 资料上传/进度/重建 | `/documents*` | 资料库面板 | 未开始 | E4 |
| 检索/窗口阅读/引用回跳 | `/search`、`/read`、`/citations*` | 有 | 未开始 | E4 |
| 资产审核（队列/证据/裁决） | `/assets*` | 三栏审核面板 | 未开始 | E4 |
| 故事线归档/审核/结案 | `/storylines*`、`/archive-batches*` | 作品记忆面板 + 两个对话框 | 未开始 | E4 |
| Agent 选线与来源面板 | `/sessions/{id}/storyline` | 有 | 未开始 | E4 |

## 6. 发布与切换（E5）

| 能力 | Qt 现状 | Electron 现状 | 阶段 |
|---|---|---|---|
| 启动/健康探测/日志 | `start-api.cmd` + 桌面端自检 | 未开始（当前需手工起服务） | E5 |
| Windows 安装包 | 无（源码启动） | 未开始 | E5 |
| 双端数据兼容（共用库） | 真值 | 契约测试固定读写形状，尚未做双端交叉验证 | E5 |
| 默认入口切换与回退 | 默认入口 | 未开始（Qt 仍为默认） | E5 |

## 7. 与首个交付切片的差距

切片要求：**E0 + E2 真实章节读写、修订冲突、选区映射 → 接 E3 最小改稿流程**，
演示用例「进入作品 → 打开章节 → 选区改写 → 检查差异 → 确认 → 恢复旧稿」。

| 切片步骤 | 状态 |
|---|---|
| 进入作品 / 打开章节 / 编辑 / 保存 | ✅ 已跑通（含冲突保留草稿） |
| 选区 → UTF-16 区间 | 纯逻辑就绪，编辑器层待接 |
| 差异检查 / 恢复旧稿 | 动作已开放，界面未做 |
| 选区改写（Agent） | 未开始（E3） |

下一步（按顺序）：E2 收尾（选区映射 + 修订历史/差异/恢复 + 定稿守卫）→ E3 最小改稿闭环 → E1 面板布局 → E4。
