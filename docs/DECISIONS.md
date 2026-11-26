# 设计决策记录

只记"会反复被问到 / 会踩第二次"的决定。新决策往下追加，注明影响面。

## 架构

| # | 决策 | 理由 |
|---|---|---|
| A1 | 包布局 `src/wenmo/{core,storage,writing,models,agent,jobs,api,desktop}`，`memory`/`references` 先建包占位 | 按工作清单的域划分；占位包让 W3/W4 的落点一眼可见 |
| A2 | 分层：`api` 只编解码，域层管事务并自己 commit，`storage` 只连接与模型 | 域层可脱离 FastAPI 单测；旧项目已证明这套分层省事 |
| A3 | **桌面端走 HTTP + SSE**，不直连服务层 | 工作清单一句话："桌面端通过 HTTP 提交命令，通过 SSE 接收过程"；单一写入入口 |
| A4 | 迁移 0001–0008 分批：写作核心 / 凭据 / 运行 / 运行事件 / 候选 / 任务 / 定稿与上下文 / 作品隐私 | 每批对应一个可验收能力，回滚粒度合适 |
| A5 | 运行循环跑在**后台线程**，事件写 `run_events`，SSE 只 tail | 客户端断线不杀任务；一次运行可能等确认 120 秒，不该占 HTTP 连接 |

## 写作域

| # | 决策 | 理由 |
|---|---|---|
| W1 | 正文只有 `chapter_revisions`，`chapters.current_revision` 是指针 | 引用/证据/候选的锚点必须是不可变版本 |
| W2 | 写正文必须带 `expected_revision`，不匹配 409 且**一个字都不写** | 并发覆盖是最难恢复的事故 |
| W3 | 恢复旧稿 = 把旧内容写成**新修订**（`created_by="restore"`） | 历史不可改写；作者能看出"这是恢复来的" |
| W4 | 候选独立成表，绑定 `base_revision` + 选区 + 替换文本 + 应用后全文 | "AI 提议"和"作者写定"必须可区分 |
| W5 | 应用候选：锁章行 → 校验 base_revision → 写修订 + 改候选状态（**同一事务**） | 过期候选绝不覆盖（W1 验收点） |
| W6 | 手动合入把候选的 `base_revision` **前移**到当前修订 | 作者是对着当前正文合入的，此时再判过期没意义 |
| W7 | 定稿只改 `status`/`finalized_revision`，不动正文；任务 key = `chapter:revision` | 重复定稿不该重复消耗模型调用 |

## Agent 与运行

| # | 决策 | 理由 |
|---|---|---|
| G1 | 工具集 = 读（`novel_get_context`/`chapter_read`/`candidate_list`）+ 提议（`chapter_propose`）+ 应用（`candidate_apply`，`always_confirm`） | 模型不直接写正文；应用候选是高危动作，要单独确认 |
| G2 | 授权快照落 `agent_runs.authorization`，每次工具调用都据它判定 | "当时为什么拒绝"永远可回溯 |
| G3 | 给模型的 tools 列表先按授权过滤，执行前**再**校验一次 | 双保险：列表干净 + 闸门还在 |
| G4 | `tool.call` 事件在等待确认**之前**发出 | 否则界面等事件、循环等确认 → 死锁（实测踩到） |
| G5 | 停止/确认一律用**独立会话**重读 | identity map 会返回旧对象，看不到别的请求写的状态 |
| G6 | 幂等键 `request_key` 会话内唯一，配 `request_fingerprint` | 同键同内容返回原 run；不同内容必须报错而不是"猜" |
| G7 | 会话内只允许一个活跃 run（`409 SESSION_BUSY`） | 两个 run 同时改同一章会让作者看不懂发生了什么 |
| G8 | 未结束的 run 在服务重启后标 `interrupted`（不是 `failed`） | 它可能已经写了半章，界面要说"待核对"而不是"失败" |
| G9 | 显式引用超预算 → 登记前 `422`，不落库 run | 静默截断会让模型答非所问，作者会怪模型笨 |
| G10 | 上下文来源（顺序/版本/是否省略）落 `agent_runs.context_sources` | 运行详情要能回答"凭什么这么答" |

## 模型与安全

| # | 决策 | 理由 |
|---|---|---|
| S1 | BYOK：密钥 AES-256-GCM，主密钥缺失**拒绝启动** | 不能带病运行到第一次写凭据才暴露 |
| S2 | 响应只给 `has_key` + 末 4 位；日志只给 `credential_id` + 错误码 | 密钥泄漏是最不可逆的事故 |
| S3 | SSRF 分级：`openai` 仅公网、`local` 允许环回/私网；都拒链路本地与保留段 | 本地模型必须能用，云元数据地址必须拒 |
| S4 | 连接测试失败分 7 类，`trust_env=False`、不跟随重定向 | 分类才能给可执行提示；不跟随重定向是 SSRF 防线的一半 |
| S5 | 作品 `local_only` 时外部调用在**发出之前**拦下 | 隐私承诺必须是"没发出去"，不是"发出去后过滤" |

## 桌面端

| # | 决策 | 理由 |
|---|---|---|
| D1 | `QDockWidget` + 稳定 objectName（`dock.catalog` 等） | 保存/恢复布局不能依赖标题文字 |
| D2 | 布局存 `QSettings`（state + geometry + 可见性），恢复时浮窗夹回屏幕 | 多显示器拔插后窗口不能跑到屏幕外 |
| D3 | 「恢复默认布局」只动位置与可见性，**不动面板数据** | 数据与布局是两件事 |
| D4 | 窄窗口（<1080）自动折叠目录，变宽还回 | 正文与当前操作入口优先 |
| D5 | QSS 不写 `line-height` / `:not()` / `font-size`；字体走 `QFont` | 这些东西会让**整张**样式表解析失败（旧项目实测） |
| D6 | 展示状态（四态 / 文案 / 候选可应用性）抽成纯函数 | 没有 GUI 也能测；换 GUI 工具包只替换 `qt/` |
| D7 | Qt 用例独立进程（`RUN_QT_TESTS=1`） | Qt 与多线程 SSE 同进程会 access violation（实测） |

## 工程

| # | 决策 | 理由 |
|---|---|---|
| E1 | `scripts/acceptance.py` 管门禁 + 真实进程 + 结构项，pytest 管功能行为 | 两类证据性质不同，混在一起会互相掩盖 |
| E2 | 测试临时文件放 `scratch/`（本机系统临时目录不可写） | `tmp_path` 在本机会直接失败 |
| E3 | 验收脚本强制 `sys.stdout.reconfigure(encoding="utf-8")` | 控制台 GBK 会把带 emoji 的输出打崩 |
| E4 | 假模型只在 `127.0.0.1:随机端口` 监听、静音访问日志 | 不出网、不污染 pytest 输出 |
| E5 | mypy 对 `desktop/qt` 放宽、对 `desktop/client` 关 `no-any-return` | Qt 绑定没有完整 stub；HTTP 响应形状由 schemas 与集成用例保证 |
