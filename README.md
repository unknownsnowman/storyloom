# 文墨 WenMo

人主导、AI 辅助的中文长篇写作工作区。桌面端（Qt）通过 HTTP 提交命令、通过 SSE 接收过程；
服务端（FastAPI + PostgreSQL）是唯一写入入口。

> 本仓库按 `文墨V1-项目结构与工作清单.md` 重建，阶段顺序 W0 基础 → W1 写作闭环 →
> W2 对话与可靠运行 → W3 跨对话与作品记忆 → W4 资料库 → W5 发布验收。
> 当前状态见 [`docs/ACCEPTANCE.md`](docs/ACCEPTANCE.md)。

## 现在能做什么（W0–W5 已交付）

- 建作品、卷、章；卷内排序与跨卷拖放（含键盘移动）；改名
- 写作：正文保存产生**不可变修订**，乐观并发（过期写入被拒，一个字都不写）
- 修订历史 + 行级差异 + **恢复旧稿**（产生新修订，历史不可改写）+ 定稿/撤稿
- 选区局部改写：选中正文 → 「让 Agent 改写」→ 带 UTF-16 区间引用发出去
- BYOK 模型配置：密钥 AES-256-GCM 加密、界面只显示末 4 位、端点 SSRF 校验、连接测试分类
- Agent 运行：意图授权快照、只读 + 提议改稿工具、高风险工具确认、SSE 过程展示
- **改稿候选**：模型只提议；作者在编辑器里看三方差异（生成时原文 / 当前正文 / 候选），
  确认才落成新修订；过期候选不覆盖、可手动合入
- 可靠运行：请求幂等键、同一会话单任务互斥、停止进入「正在停止」、事件落库可按序号重连、
  服务重启把未结束的 run 标成 `interrupted` 并提示核对
- 作品记忆（W3）：定稿 → 后台抽取候选（模型只给 ≤40 字锚点，区间由服务端定位）→
  审核队列（冲突 / 待补证据 / 待审核 / 待复核）→ 确认后才参与写作；正文改写后旧证据自动重验，
  失去全部证据的资产进「待复核」
- 交接（W3）：「从此处继续」把会话整理成可编辑、可移除的摘要；交接只带上下文，**不带写入授权**
- 资料库（W4）：TXT/MD/DOCX 上传（重复内容只解析一次）、分块 + UTF-16 区间 + 512 维向量、
  pgvector + pg_trgm 双路检索（RRF 融合、同文档限流）、窗口化阅读与可回跳引用、软删除 30 天与清理回执
- 阅读浮窗：命中卡 → 浮窗定位原文并高亮 → 「引用到当前章节」把引文插入正文并留下引用四元组

## 快速开始

```cmd
:: 1) 数据库（PostgreSQL 17 + pgvector + pg_trgm，宿主端口 5433）
cd /d D:\文墨\novel-agent-infra
docker compose up -d

:: 2) 项目
cd /d D:\文墨\wenmo
copy .env.example .env          :: 填 DATABASE_URL 与 SECRET_ENCRYPTION_KEY
.venv\Scripts\alembic.exe upgrade head

:: 3) 起服务（桌面端要靠它）
D:\文墨\wenmo\start-api.cmd

:: 4) 起桌面端（另开一个窗口）
D:\文墨\wenmo\start-desktop.cmd
```

两个 `.cmd` 会自动切到项目根、设置 `PYTHONPATH=src` 并检查 `.env` —— 从任何目录调用都行。
手敲等价命令、常见启动错误（`No module named 'wenmo'`、`database_url Field required`、
服务卡在 startup）见 [`docs/SETUP.md` §6](docs/SETUP.md)。

## 常用命令

```cmd
.venv\Scripts\python.exe -m pytest -q                        :: 单元 + 集成（155 项）
set RUN_QT_TESTS=1 && .venv\Scripts\python.exe -m pytest tests\desktop -q   :: Qt 工作区（独立进程）
.venv\Scripts\python.exe scripts\acceptance.py --phase w0     :: W0 一键验收（17 项）
.venv\Scripts\python.exe scripts\acceptance.py --phase w1     :: W1 一键验收
.venv\Scripts\python.exe scripts\acceptance.py --all          :: 全部阶段
.venv\Scripts\ruff.exe check . --no-cache                     :: 门禁
.venv\Scripts\ruff.exe format --check .
.venv\Scripts\mypy.exe src/wenmo                             :: strict
.venv\Scripts\alembic.exe check                              :: 模型与迁移是否漂移
```

## 目录

```
src/wenmo/
  core/       配置、错误契约、加密、枚举、文本与 UTF-16 口径
  storage/    连接、事务与模型（works 表 / 候选 / 运行事件 / 任务）
  writing/    作品卷章、不可变修订、差异、改稿候选、定稿
  models/     BYOK 凭据、厂商预设、统一解析入口、OpenAI 兼容客户端
  agent/      意图、授权快照、上下文组装、工具、运行循环、事件日志
  jobs/       后台任务调度 + 运行线程
  api/        路由、请求/响应模型、错误序列化、SSE
  desktop/    HTTP 客户端、展示纯函数、Qt 工作区（停靠面板）
  memory/     资产 / 版本 / 证据锚点 / 召回 / 交接快照
  references/ 资料库：解析 / 分块 / 向量化 / 检索 / 阅读与引用
migrations/   Alembic 迁移 0001–0010
tests/        unit（纯逻辑）/ integration（真库 + 假模型）/ desktop（Qt）
docs/         安装、架构、接口契约、阶段验收、后续路线
```

## 文档

| 文件 | 内容 |
|---|---|
| [`docs/SETUP.md`](docs/SETUP.md) | 安装、配置、启动、测试、Qt 注意事项 |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | 分层、数据模型、一次改稿的完整链路 |
| [`docs/CONTRACTS.md`](docs/CONTRACTS.md) | 错误体、事件、幂等、SSE、UTF-16 等接口约定 |
| [`docs/ACCEPTANCE.md`](docs/ACCEPTANCE.md) | W0/W1/W2 验收项与实测证据 |
| [`docs/ROADMAP-W3-W5.md`](docs/ROADMAP-W3-W5.md) | 各阶段遗留与后续工作包（P1–P7） |
| [`docs/RELEASE.md`](docs/RELEASE.md) | 安装 / 备份 / 模型配置 / 验收报告 / **真机清单** |
| [`docs/WALKTHROUGH.md`](docs/WALKTHROUGH.md) | 学习路径：跟着一次改稿读代码（六段） |
| [`docs/E2E-REPORT.md`](docs/E2E-REPORT.md) | 端到端走查报告（22 步 + 数据状态） |
| [`docs/screenshots/`](docs/screenshots/) | 界面截图（宽 / 窄 / 面板 / 阅读浮窗） |

## 许可与来源

本仓库为本项目自有实现。参考项目 `Chevoink-main/`（AGPL-3.0）只借设计思想，**不复制代码**。
