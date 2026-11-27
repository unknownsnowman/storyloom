# 独立验收运行记录

> 运行时间：2026-11-27 15:48（`scripts/acceptance_run.py`）
> 验收库：`wenmo_acceptance`（每次从空库重建）

## 一、工程与数据（空库 → 迁移 → 测试）

| # | 检查 | 结果 | 证据 | 用时 |
|---|---|---|---|---|
| 1 | 验收库就绪（空库） | 通过 | wenmo_acceptance | 1.2s |
| 2 | 扩展可用（pgvector / pg_trgm） | 通过 | pg_trgm+vector | 0.2s |
| 3 | 从空库跑全部迁移 | 通过 | 空库 → head | 3.6s |
| 4 | 迁移后的表与向量列齐全 | 通过 | 23 张表，embedding=vector(512) | 0.0s |
| 5 | 单元用例（不需要数据库） | 通过 | 177 passed in 32.35s | 37.4s |
| 6 | 数据库集成用例（验收库） | 通过 | 41 passed in 72.01s (0:01:12) | 80.2s |
| 7 | Qt 工作区用例（独立进程） | 通过 | 30 passed in 14.56s | 16.3s |
| 8 | 提交流程端到端（假模型） | 通过 | 6 passed in 14.82s | 20.1s |
| 9 | 写入目标隔离 | 通过 | 4 passed in 12.71s | 18.1s |
| 10 | 资料库（去重 / 检索 / 引用） | 通过 | 7 passed in 4.37s | 10.1s |
| 11 | 外网可达（真实厂商可用） | 通过 | api.deepseek.com → 401 | 0.0s |
| 12 | 真实本地向量链路（中文上传/去重/专名/语义/无命中/引用回跳） | 通过 | 10 项全过 | 25.6s |

## 二、三条链路分别的结论

| 链路 | 状态 | 说明 |
|---|---|---|
| 假模型自动化（单元 + 集成 + Qt） | 见上表 | 全部通过即可用；不依赖外网与真实模型 |
| 真实本地向量（bge-small-zh-v1.5） | 通过（10 项全过） | 中文上传、去重、专名与语义查询、无命中、引用回跳 |
| 真实对话模型端到端（读取资料 → 生成候选 → 确认 → 恢复旧稿） | 待验 | 没有可用模型：ApiError: 尚未配置默认模型，请先在设置里填写凭据并选择模型 |

## 三、待验项的复现步骤

### 真实对话模型端到端（读取资料 → 生成候选 → 确认 → 恢复旧稿）

- 原因：没有可用模型：ApiError: 尚未配置默认模型，请先在设置里填写凭据并选择模型
- 复现：在桌面「模型设置」里配置并测试连接；验收库是空的，需要为它单独配一次

## 四、常用命令

```cmd
.venv\Scripts\python.exe scripts\acceptance_run.py            :: 本脚本（空库重跑）
.venv\Scripts\python.exe scripts\acceptance.py --all           :: 阶段验收（38 项）
.venv\Scripts\python.exe scripts\end_to_end.py                :: 端到端走查（假模型）
.venv\Scripts\python.exe -m pytest tests\unit tests\integration -q
set RUN_QT_TESTS=1 && .venv\Scripts\python.exe -m pytest tests\desktop -q
```

## 五、真实对话模型补验

使用已配置的 deepseek-flash 和内置测试文本运行 scripts/verify_real_chat_model.py。受限网络首次返回 ConnectError，联网重试退出码为 0，脚本的 9 项检查通过。

- 资料本地入库成功，Agent 成功结束并绑定正确目标章节。
- 实际调用 chapter_read、novel_get_context、chapter_read、chapter_propose，产生一条基于 r1 的候选。确认写入 r2，恢复旧稿生成 r3。
- 工具日志没有资料搜索或读取调用。脚本仅检查出现了工具调用，未验证 Agent 使用入库资料、引用定位和桌面差异视图。NEXT-WORK 的完整真实模型场景仍保留待验。
- 成功样例清理时出现 library_documents 重复删除的 SQLAlchemy 警告。首次失败样例由脚本保留。
