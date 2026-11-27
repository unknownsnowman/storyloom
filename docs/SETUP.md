# 安装与环境

## 1. 依赖

| 项 | 值 |
|---|---|
| Python | 3.13（本项目用 `uv` 管理；目录里已带 `.venv`） |
| Web | FastAPI + SQLAlchemy 2 + Alembic + psycopg 3 + pydantic v2 |
| 数据库 | PostgreSQL 17 + `pgvector` + `pg_trgm`（宿主端口 **5433**，库名 `wenmo`） |
| 桌面 | PySide6 6.12（`[project.optional-dependencies] desktop`） |

## 2. 装依赖

有网络时：

```cmd
cd /d D:\文墨\wenmo
set UV_CACHE_DIR=D:\文墨\.uv-cache
uv sync --extra desktop
```

**离线环境**（本机当前状态）：`uv` 缓存里没有部分 wheel（如 PySide6、SQLAlchemy 2.1），
`uv sync --offline` 会报 "not found in the cache"。此时用已准备好的 venv：

```cmd
:: venv 由同一台机器的既有环境复制而来（含 Qt 与全部依赖），开箱即用
.venv\Scripts\python.exe -c "import fastapi, sqlalchemy, PySide6; print('ok')"
```

`pyproject.toml` 仍是依赖的唯一声明来源（版本区间、extras、dev 组）；
换到有网络的机器上直接 `uv sync` 即可，不需要改任何代码。

## 3. 数据库

```cmd
:: 起 PostgreSQL（compose 在隔壁 infra 仓库）
cd /d D:\文墨\novel-agent-infra
docker compose up -d

:: 建库（只需一次）
.venv\Scripts\python.exe -c "import psycopg; c=psycopg.connect('host=127.0.0.1 port=5433 user=novel password=<见 infra/.env> dbname=postgres', autocommit=True); c.execute('create database wenmo owner novel')"
```

## 4. 配置 `.env`

```ini
APP_ENV=development
LOG_LEVEL=INFO
DATABASE_URL=postgresql+psycopg://novel:<password>@localhost:5433/wenmo
SECRET_ENCRYPTION_KEY=<32 字节 base64>
```

生成主密钥：

```cmd
.venv\Scripts\python.exe -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"
```

**主密钥缺失或格式不对，进程直接起不来**（这是有意设计：不能带病运行到第一次写凭据才暴露）。
主密钥只用于加密 BYOK 密钥；**换主密钥等于丢掉已存密钥**，需要重填。

## 5. 迁移

```cmd
.venv\Scripts\alembic.exe upgrade head     :: 0001 → 0008
.venv\Scripts\alembic.exe check            :: 模型与迁移是否漂移（应输出 No new upgrade operations）
.venv\Scripts\alembic.exe downgrade base   :: 回滚（验收会用）
```

## 6. 启动

### 方式一：双击 / 一条命令（推荐）

```cmd
:: 先确认数据库在跑（第一次起可能要等 1~2 分钟才就绪）
cd /d D:\文墨\novel-agent-infra
docker compose up -d

:: 服务（保持这个窗口开着）
D:\文墨\wenmo\start-api.cmd

:: 另开一个窗口，桌面工作区
D:\文墨\wenmo\start-desktop.cmd
```

两个脚本会自动做三件事：切到项目根、把 `src` 加进 `PYTHONPATH`、检查 `.venv` 与 `.env` 是否存在
（缺了会直接告诉你缺什么）。所以**从任何目录调用都可以**。

### 方式二：手敲（等价，便于调试）

```cmd
cd /d D:\文墨\wenmo
set PYTHONPATH=src
.venv\Scripts\python.exe -m wenmo.api          :: 默认 127.0.0.1:8760
.venv\Scripts\python.exe -m wenmo.api --port 9000 --reload
.venv\Scripts\python.exe -m wenmo.desktop      :: 另开一个窗口
```

### 两个必须知道的点

| 现象 | 原因 | 解决 |
|---|---|---|
| `ModuleNotFoundError: No module named 'wenmo'` | 项目是应用不是包（`uv` 的 `package = false`），`src/` 不在 `sys.path` 上 | 用启动脚本，或先 `set PYTHONPATH=src` |
| `database_url Field required` | `.env` 按**当前工作目录**找（pydantic 常规约定），从别处启动读不到 | 用启动脚本（会 `cd` 到项目根），或手动 `cd /d D:\文墨\wenmo`。**故意不改**成"永远读项目根"：那会让"缺主密钥必须启动失败"的保护失效 |
| 桌面顶部显示「服务：未连接」 | 服务没起 | 先跑 `start-api.cmd` |
| 服务卡在 `Waiting for application startup.` | 数据库没起或容器还在启动（Docker 第一次起要 1~2 分钟） | 等容器就绪；`Test-NetConnection 127.0.0.1 -Port 5433` 为 True 再起服务 |

启动顺序：**先服务后桌面**。桌面端所有写操作都走 HTTP，服务是唯一写入入口。

## 6.5 资料库向量模型（默认本地）

资料库的默认向量后端是**本地** `bge-small-zh-v1.5`（512 维）：原文与查询都不出这台机器。

### 装依赖（二选一）

```cmd
:: 有网络
set UV_CACHE_DIR=D:\文墨\.uv-cache
uv sync --extra embeddings

:: 或者手工装进现有 venv
.venv\Scripts\python.exe -m pip install sentence-transformers
```

### 放模型

把下载好的 `bge-small-zh-v1.5` 放到一个目录（离线环境直接整目录拷过来），
在 `.env` 里指过去：

```ini
EMBEDDING_BACKEND=local
EMBEDDING_MODEL=bge-small-zh-v1.5
EMBEDDING_MODEL_DIR=D:\文墨\novel-agent-infra\models\BAAI--bge-small-zh-v1.5
```

本机可用的真实路径（HF 缓存式布局，模型在 `snapshots/master/` 下）：

```ini
EMBEDDING_MODEL_DIR=D:\文墨\novel-agent-infra\models\BAAI--bge-small-zh-v1.5\snapshots\master
```

代码会自动识别这种布局：只给到 `...BAAI--bge-small-zh-v1.5` 这一层也行
（它会往下找 `snapshots/*/config.json`）。两者都不是目录时**直接报错**，
不会把模型名当 HuggingFace 仓库名去联网下载（离线环境那会得到一个看不懂的 401）。

实测（本机，CPU）：加载约 15s，512 维；相关句余弦 0.64、无关句 0.14。

### 验证

```cmd
:: 快速探测（1ms，不加载权重；界面用的就是这条）
.venv\Scripts\python.exe -c "from wenmo.references.embedding import status; print(status().to_dict())"

:: 深度自检（真加载模型，约十几秒；配置完想确认一次时用）
.venv\Scripts\python.exe -c "from wenmo.references.embedding import status; print(status(deep=True).to_dict())"
```

期望：`{'backend': 'local', 'available': True, 'local_only': True, ...}`。
`available: False` 时界面「资料库」顶部会显示"不可用"并把修复提示放在 tooltip 与状态行里。

### 真实模型两条验收

```cmd
.venv\Scripts\python.exe scripts\verify_real_embedding.py     :: 真实本地向量（11 项）
.venv\Scripts\python.exe scripts\verify_real_chat_model.py    :: 真实对话模型（需先配凭据）
```

第一个不依赖外网；第二个会在没有可用模型时返回退出码 2 并打印修法（不算失败）。

### 想改用远程 / 本地服务端点

```ini
EMBEDDING_BACKEND=openai
EMBEDDING_BASE_URL=http://127.0.0.1:11434/v1   # 本地 Ollama/vLLM 也算本地
EMBEDDING_API_KEY=
```

指向公网端点时，作品的「仅本地模型」策略会在**发出请求前**拦下资料入库、重建与检索。
换过模型后请对文档「重建索引」（模型不一致时检索会直接提示重建，不返回不可比的结果）。

## 7. 测试

```cmd
:: 单元（纯逻辑，不需要数据库）
.venv\Scripts\python.exe -m pytest tests\unit -q

:: 集成（真实 PostgreSQL + 本地假模型，不出网）
.venv\Scripts\python.exe -m pytest tests\integration -q

:: Qt 工作区：必须独立进程（Qt 与多线程 SSE 同进程会 access violation）
set RUN_QT_TESTS=1
set QT_QPA_PLATFORM=offscreen
.venv\Scripts\python.exe -m pytest tests\desktop -q

:: 全部
.venv\Scripts\python.exe -m pytest -q
```

## 8. 本机环境限制（踩过的坑）

| # | 事实 | 影响 |
|---|---|---|
| 1 | 系统临时目录不可写 | pytest 的 `tmp_path` 会失败；Qt 用例把临时文件放 `scratch/qt-cases/` |
| 2 | 控制台是 GBK | 脚本输出中文可能显示成乱码；`scripts/acceptance.py` 已把 stdout 固定成 UTF-8 |
| 3 | agent 沙箱不能起 Docker | 数据库需人工 `docker compose up -d`；`docker ps` 也会被拒 |
| 4 | 离线无 PyPI | 见 §2；自动化验收全程用本地假模型，不需要真实厂商连通性 |
| 5 | `.ps1` 必须 UTF-8 with BOM；非 Python 读取的配置文件必须 ASCII-only | 否则 PS 5.1 / configparser 会按 GBK 解码中文而报错 |

## 9. 换机器 / 换 GUI 工具包

- 换 GUI 工具包：只替换 `src/wenmo/desktop/qt/`；HTTP 客户端与展示纯函数不动
- 换数据库：`storage/session.py` 里的引擎与迁移；业务层不写原生 SQL 方言（除已验证的窗口函数/行锁）
- 换队列：`jobs/scheduler.py` 的 worker 循环；表结构与调用方不动
