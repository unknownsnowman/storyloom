# 发布说明（V1）

> 适用版本：`wenmo` 0.1.0（迁移 0001–0010）。
> 本文件回答四件事：怎么装、怎么备、怎么配模型、验收到了哪一步。

## 1. 安装

```cmd
:: ① 数据库：PostgreSQL 17 + pgvector + pg_trgm（宿主端口 5433）
cd /d D:\文墨\novel-agent-infra
docker compose up -d

:: ② 代码与依赖
cd /d D:\文墨\wenmo
set UV_CACHE_DIR=D:\文墨\.uv-cache
uv sync --extra desktop          :: 有网络时；离线环境见 docs/SETUP.md §2

:: ③ 配置 .env（数据库口令 + 主密钥）
copy .env.example .env
.venv\Scripts\python.exe -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"

:: ④ 建库与扩展
.venv\Scripts\python.exe scripts\setup_db.py
.venv\Scripts\alembic.exe upgrade head

:: ⑤ 启动（先服务，后桌面）
.venv\Scripts\python.exe -m wenmo.api
.venv\Scripts\python.exe -m wenmo.desktop
```

验收自检：`.venv\Scripts\python.exe scripts\acceptance.py --all`

## 2. 备份

要备两样东西，**少一样就恢复不了**：

| 备份对象 | 怎么备 | 说明 |
|---|---|---|
| 数据库 | `pg_dump -h 127.0.0.1 -p 5433 -U novel wenmo > wenmo-YYYYMMDD.sql` | 全部作品、正文修订、资产、资料分块与向量都在库里 |
| 主密钥 `SECRET_ENCRYPTION_KEY` | 抄到密码管理器（**不要**放进 git / 网盘明文） | 丢了它，已存的 BYOK 密钥全部解不开（`409 CREDENTIAL_UNREADABLE`），只能重填 key |
| 上传的原始资料（可选） | `scratch/uploads/` | 已入库的分块与向量在库里；只有"重新解析"才需要原始文件 |

恢复顺序：`createdb` → `psql -f wenmo-YYYYMMDD.sql` → 把同一把主密钥写进新机器的 `.env` → 起服务。
换主密钥等于放弃已存密钥（可以，但要准备好重填所有凭据）。

## 3. 模型配置

- 界面：**模型设置** → 填 `base_url` + API Key + 模型名 → **测试连接** → **设为默认模型**
- 支持任意 OpenAI 兼容端点：DeepSeek / OpenAI / 本机 Ollama、vLLM
- 端点校验：`protocol=openai` 只允许公网；`protocol=local` 才允许环回与私网；
  两者都拒链路本地（含 `169.254.169.254`）
- 密钥 AES-256-GCM 加密入库，界面只显示末 4 位；日志只留 `credential_id` 与错误码
- 作品可以单独设「仅本地模型」：外部端点调用在**发出之前**被拦下

向量化（资料库用）单独配置，走环境变量：

```ini
EMBEDDING_BACKEND=openai            # openai | local | fake(仅测试)
EMBEDDING_BASE_URL=http://127.0.0.1:11434/v1
EMBEDDING_MODEL=bge-small-zh-v1.5
EMBEDDING_API_KEY=
# EMBEDDING_BACKEND=local 时需要 sentence-transformers + 模型目录
EMBEDDING_MODEL_DIR=D:\文墨\novel-agent-infra\models\BAAI--bge-small-zh-v1.5
```

没配向量化时检索会自动降级为纯词法（`mode=lexical_only`），界面照样能用，只是语义召回弱一些。

## 4. 验收报告

| 阶段 | 结果 | 证据 |
|---|---|---|
| W0 基础 | **17 / 17** | `docs/ACCEPTANCE.md` W0 表 |
| W1 写作闭环 | **5 / 5** | 同上 |
| W2 对话与可靠运行 | **全通过** | 同上 |
| W3 跨对话与作品记忆 | **6 / 6** | 同上 |
| W4 资料库 | **6 / 6** | 同上 |
| W5 发布验收 | **见下** | 本文件 + `docs/E2E-REPORT.md` + `docs/screenshots/` |

复跑命令：

```cmd
.venv\Scripts\python.exe scripts\acceptance.py --all     :: 阶段验收（35 项）
.venv\Scripts\python.exe -m pytest -q                    :: 单元 + 集成（190 项）
set RUN_QT_TESTS=1 && .venv\Scripts\python.exe -m pytest tests\desktop -q   :: Qt（16 项）
.venv\Scripts\python.exe scripts\end_to_end.py           :: 端到端走查（22 步，出报告）
.venv\Scripts\python.exe scripts\acceptance_run.py       :: 独立验收（空库 + 三套测试 + 真实模型探测）
.venv\Scripts\python.exe scripts\verify_real_embedding.py :: 真实本地向量链路（11 项）
.venv\Scripts\python.exe scripts\verify_real_chat_model.py :: 真实对话模型链路（需先配凭据）
.venv\Scripts\python.exe scripts\screenshots.py          :: 界面截图（4 张）
```

## 5. W5 真机清单（需要人在真机上看）

以下几条**自动化覆盖不了**，发布前请人工过一遍（勾完再发布）：

- [ ] 1440 × 900 下三栏布局与设计一致；拖标题栏能把面板拖成浮窗、拖回来
- [ ] 窄窗口（< 1080）时目录自动折叠，`Alt+1` 能打开
- [ ] 关闭面板后用「布局」菜单能重新打开；「恢复默认布局」保留正文与稿件数据
- [ ] 多显示器：把阅读浮窗拖到第二块屏 → 关闭程序 → 重开（配置里记住的位置仍能显示）
- [ ] 拔掉第二块屏后重开：浮窗不会跑到屏幕外（代码已做夹紧，需真机确认）
- [ ] 高 DPI（125% / 150% 缩放）：字号与差异标记不发糊、不裁切
- [ ] 纯键盘：`Alt+1..6` 切面板、`Ctrl+Return` 发送、`Ctrl+Shift+S` 保存、
      `Ctrl++/-` 调字号、Tab 能走到「确认执行」
- [ ] 长文本：3 万字章节的打开 / 滚动 / 保存不卡顿；流式输出时滚动不被抢
- [ ] 错误反馈：断掉服务后点保存，界面给出可读原因（不是转圈）
- [ ] 真实厂商（DeepSeek）连通性：设置里「测试连接」成功，跑一次真实改稿

## 6. 已知限制

| 项 | 现状 | 影响 |
|---|---|---|
| PDF 解析 | 需要可选依赖 `pypdf`，未装时任务明确失败 | 上传 PDF 会提示"装 pypdf 或先转 txt" |
| 本地 bge 向量化 | 本机已装 `sentence-transformers` + torch，模型在 `novel-agent-infra\models\BAAI--bge-small-zh-v1.5\snapshots\master` | 首次加载约 15s（之后进程内缓存）；换机器需装 `uv sync --extra embeddings` 并配 `EMBEDDING_MODEL_DIR` |
| 真流式输出 | 目前一次 `text.delta` | 契约已按多次设计，前端无需改 |
| 桌面拖放排序 | 章树支持拖动与 `Alt+↑/↓`，但"拖到卷标题上"的视觉反馈还比较弱 | 用键盘移动更稳 |
| HNSW 索引 | 未建（精确排序） | 10 万 chunk 以内够用；再大要评估 |
