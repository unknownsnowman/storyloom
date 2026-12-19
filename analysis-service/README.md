# 作品分析服务

独立的 Node.js / TypeScript 进程负责创建、查询和重试作品分析任务，以及读取已发布结果。FastAPI 和 Python Agent 通过同一个内部 HTTP 适配器调用。Python 工作线程继续完成逐章分析、模型调用、缓存复用和故事线发布。服务使用现有 PostgreSQL 表和迁移。

## 本地运行

1. 使用 Node.js 24，在本目录执行 `npm ci`，将本目录的 `.env.example` 复制为 `.env`。
2. 在该文件填写 `ANALYSIS_DATABASE_URL`，指向已执行现有 Alembic 迁移的文墨数据库。生成一个随机调用令牌，例如运行 `node -e "console.log(require('node:crypto').randomBytes(32).toString('hex'))"`，填入本目录和仓库根目录的 `.env`，变量名均为 `ANALYSIS_SERVICE_TOKEN`。
3. 在**仓库根目录**的 `.env` 中设置 `ANALYSIS_SERVICE_URL=http://127.0.0.1:8763`。在**本目录**运行 `npm start`，然后重启 FastAPI 和桌面端。若调整本目录的 `ANALYSIS_SERVICE_PORT`，根目录地址也要同步。

服务只监听 `127.0.0.1`，内部接口要求调用令牌。它只需要分析数据库连接和调用令牌，模型密钥和加密主密钥由 Python 管理。启用独立服务后，如果服务不可用，界面会收到可见的错误。要切回 Python 实现，清空根目录的 `ANALYSIS_SERVICE_URL` 并重启 FastAPI。

配置好以后，也可在仓库根目录运行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\start-all.ps1`。脚本会依次启动相邻基础设施仓库里的 PostgreSQL、分析服务、Python API 和桌面端。关闭桌面端会停止本次启动的两个后端。数据库和提前启动的后端可继续运行。

`npm run typecheck` 检查服务类型。安装依赖后，设置 `RUN_TYPESCRIPT_ANALYSIS_TESTS=1`，从仓库根目录运行 `pytest tests/integration/test_book_analysis_tools.py`，可在已有集成测试库中分别验证 Python 与独立服务两种实现。
