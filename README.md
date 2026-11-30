<h1 align="center">文墨 WenMo</h1>
<p align="center"><strong>为小说作者打造的 AI 写作工作区</strong></p>
<p align="center">在同一个作品里写正文、管设定、查资料，和智能体一起推敲下一段。</p>
<p align="center">
  <a href="#功能一览">功能一览</a> ·
  <a href="#故事线与作品资产">故事线与作品资产</a> ·
  <a href="#功能预览">功能预览</a> ·
  <a href="#下一步开发计划">下一步开发计划</a> ·
  <a href="#源码运行">源码运行</a> ·
  <a href="#文档导航">文档导航</a>
</p>

---

## 项目简介

文墨 v1 是一个 Windows 桌面工作区，适合从空白开写、整理已有稿件，或分析一部参考小说。智能体可以查资料、讨论剧情和提出改稿，作者在预览后决定哪些建议写入正文。

## 功能一览

| 你想做什么 | 文墨 v1 提供什么 |
| --- | --- |
| 开始一本小说 | 新建空白作品或导入 TXT、Markdown、EPUB，在同一个工作区管理卷章、大纲和设计集。 |
| 推敲和修改正文 | 选区改写、候选对照、确认写入和旧稿恢复。编辑器支持排版、查找替换和本地校对。 |
| 梳理剧情与关键转折 | 用连续概览生成全书或选定章节的主线，查看阶段梗概、章节依据，也可以并排对照两条故事线。 |
| 整理和复用人物设定 | 从正文分析中提取人物、关系和世界设定。把有依据的条目加入作品资产库，后续可以订正、检索并用于创作。 |
| 查资料和核对模型用量 | 从作品资料库检索并回到原文，可接入 Tavily 搜索。支持 OpenAI 兼容模型端点，可查看 token 消耗和缓存命中率。 |

## 故事线与作品资产

**故事线用来理清剧情如何推进。** 导入参考小说或保存自己的章节后，可以用「连续概览」按剧情目标和因果关系整理阶段。跨章发生的相关情节可以合成一个阶段，并保留原文依据。全书主线与选章主线支持并排对照，方便检查转折和前后衔接。智能体写作时可根据目标章节筛选故事线进度。

**作品资产用来保留可复用的设定。** 全书分析可以整理角色的身份、性格和动机，也可以提取人物关系与世界规则。作者可以查看依据、订正条目并加入资产库。章节定稿时，正文支持的新信息会补充到对应资产，供后续写作查阅和召回。

**例如，写一篇配角外传。** 先分析参考小说，梳理配角出场的章节和关键转折，再整理角色在原作中的动机、关系与行为边界。把筛选后的分析结果导出为 Markdown，导入新作品的资料库，写外传时就能查阅角色档案并核对设定。

## 功能预览

### 《疯狂山脉》作品演示

以 H·P·洛夫克拉夫特原著《疯狂山脉》为例。截图来自文墨的 Electron 客户端，正文取自 Markdown 样本，分析结果与对话为按原文整理的演示数据。

译稿来源为 GitHub 上的《克苏鲁神话（中文合集）》。[Rhino-Nine/COC_ZH](https://github.com/Rhino-Nine/COC_ZH)

**作品工作区** · 左侧浏览十二章目录，中间讨论丹弗斯外传的切入点，右侧查阅原作第十二章。

![《疯狂山脉》的作品目录、丹弗斯外传构思对话和第十二章正文](docs/screenshots/v1-mountains-workspace.png)

**故事线对照** · 并排查看全书主线和第 5–8 章主线，看看翻越山脉、探索古城和解读壁画怎样衔接。各阶段可以展开查看已有的章节依据。

![《疯狂山脉》全书主线与第 5–8 章主线并排对照](docs/screenshots/v1-mountains-storylines.png)

**全书分析** · 查看丹弗斯、莱克和远古者等分析结果，核对章节出处，也可以订正或加入资产库。

![《疯狂山脉》全书分析中的角色、世界设定和章节出处](docs/screenshots/v1-mountains-analysis.png)

**角色资产** · 写丹弗斯外传时，可以用角色卡核对他的身份、专长与动机，并从证据回到原文。

![丹弗斯的角色资产，含人物档案、创作参考及原文证据](docs/screenshots/v1-mountains-assets.png)

### 智能体改稿演示

以下截图使用演示作品和模拟模型响应。

**创作工作区** · 选中正文发起改写，工具调用和候选都显示在对话里。浏览章和写入目标可以分别设置。

![文墨工作区，左侧为卷章与会话导航，中间为智能体的改稿候选，右侧为正文](docs/screenshots/v1-agent-workspace.png)

**改稿确认** · 对照建议和当前正文，确认后保存为新修订。

![选区改写候选与当前正文对照](docs/screenshots/v1-rewrite-review.png)

**资料溯源** · 从对话中的检索命中打开资料原文。

![从智能体的检索命中打开资料原文](docs/screenshots/v1-agent-references.png)

## 下一步开发计划

1. **故事线可视化**　用时间轴展示剧情阶段、关键转折和章节范围，方便查看全书脉络，并从剧情节点回到对应章节。
2. **正文与智能体对话联动**　让正文选区更方便地带入对话，也能从智能体的建议回到对应段落，减少讨论、定位和改稿之间的切换。
3. **开放作品分析工具**　将作品分析等现有能力注册为智能体工具，让作者可以在对话中发起全书或指定章节的分析，并继续围绕结果提问。

## 源码运行

需要 Windows、Python 3.13、uv、Node.js 24，以及安装了 `vector`（pgvector）和 `pg_trgm` 扩展的 PostgreSQL 数据库。

在仓库根目录用 PowerShell 安装依赖并创建本地配置。生成一个新的主密钥，将其填入 `.env` 的 `SECRET_ENCRYPTION_KEY`，再填写自己的 `DATABASE_URL`。

```powershell
uv sync
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -c "import base64, secrets; print(base64.b64encode(secrets.token_bytes(32)).decode())"
```

配置完成后，在同一个 PowerShell 窗口运行以下命令。进入文墨后，可以在「设置」里添加模型端点并设为默认。

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location).Path 'src')
.\.venv\Scripts\alembic.exe upgrade head
Set-Location electron
npm.cmd ci
npm.cmd start
```

使用本地资料向量检索时，另需运行 `uv sync --extra embeddings`，并在 `.env` 中将 `EMBEDDING_MODEL_DIR` 指向本机模型目录。

## 文档导航

文墨桌面端使用 Electron、React 和 Tiptap，服务端使用 FastAPI 和 PostgreSQL。

| 文档 | 内容 |
| --- | --- |
| [环境配置](docs/SETUP.md) | 数据库、模型配置和启动排查 |
| [Electron 客户端](electron/README.md) | 桌面端开发与验证 |
