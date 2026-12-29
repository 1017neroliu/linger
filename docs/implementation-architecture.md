# 灵儿 Linger 实现架构手册

## 1. 文档范围

本文描述当前代码已经实现的架构，适用于仓库根目录下的 `linger/` 项目。内容以 `app.py`、`agent.py`、`storage.py`、`jobs.py`、`memory/`、`core/`、`pi_bridge/`、`stage*.py` 和 `web/` 的实际代码为依据。

第 1 至 22 节说明当前工作树，第 23 节单列目标和差距。当前系统是单机单用户个人助手，服务绑定本机回环地址，没有账号体系、远程访问层或多租户隔离。

## 2. 架构概览

```text
浏览器 Web UI
  ├─ 统一聊天与流式响应
  ├─ 任务中心、收件箱、设置和记忆页面
  └─ 形象、语音、附件和浏览器交互
          │ HTTP JSON / NDJSON / WebSocket
          ▼
FastAPI 应用层 · app.py
  ├─ 本地请求边界和安全响应头
  ├─ 路由注册与生命周期管理
  ├─ 统一聊天入口 /api/chat
  └─ 领域路由装配
          │
          ├─ agent.Run                对话状态机、模型循环、工具审批
          ├─ Jobs                     提醒、后台分析和周期任务
          ├─ core/                   对话设置、执行计划、路由、研究、经验
          ├─ memory/                 索引、事实、图谱、Embedding、Rerank
          ├─ pi_bridge/              Pi 项目上下文、副本和命令隔离
          ├─ discovery.py            兴趣画像、资讯收集和推荐
          ├─ assistant_feed.py       动态、收件箱和通知节奏
          └─ stage2.py ~ stage4.py  任务、工作台、扩展和历史能力
          │
          ├─ SQLite linger.sqlite
          ├─ data/memory/            USER.md、MEMORY.md、日期日记
          ├─ data/workspace/         普通工作区文件
          ├─ data/attachments/      用户上传附件
          ├─ data/vault.key          Fernet 主密钥
          └─ 独立加密凭据文件        workers.enc、muse.enc 等
```

## 3. 运行形态

### 3.1 服务进程

入口是 `run.sh`。

```text
./run.sh
  └─ .venv/bin/python -m uvicorn app:create_app --factory
       └─ 127.0.0.1:${PORT:-8765}
```

`app.create_app()` 创建一个 `Store`、一个 `Jobs` 实例、一个 FastAPI 应用和一个 `Presence` 状态广播器。服务生命周期由 `stage2.lifecycle()` 管理。

生命周期中会启动以下后台协程。

- 运行时监督和任务调度
- SQLite 记忆索引维护
- 本机 ONNX 语义索引维护
- 远程 Embedding 索引维护
- 记忆候选队列检查（未授权不调模型）
- 推荐调度器
- 必要的设计任务和后台任务清理

`service.sh` 使用用户级 `systemd-run` 启动临时服务，设置 `UMask=0077`，异常退出后自动重启。正式运行时应保证一个数据目录只由一个服务实例使用。

### 3.2 请求边界

`app.py` 的中间件执行以下检查。

- Host 只能是 `127.0.0.1` 或 `localhost`。
- Origin 存在时必须与当前 Host 匹配。
- `/api/` 请求必须带 `X-Linger: 1`。
- 添加 `Cache-Control: no-store`、`Referrer-Policy` 和 Content Security Policy。
- 静态页面与 API 使用同一回环服务，不提供账号登录。

这套边界适合可信单用户电脑。它不替代操作系统权限，也不防护同一用户下的其他本地进程。

## 4. 应用装配和模块边界

`app.py` 只负责应用装配、全局 HTTP 入口和若干基础接口。领域逻辑分散在专用模块中。

| 模块 | 主要职责 |
|---|---|
| `agent.py` | 普通模型循环、上下文装配、工具调用、审批、流式输出、断点、回答来源 |
| `jobs.py` | 一次性提醒、重复提醒、后台分析、任务执行、结果投递、取消和重试 |
| `storage.py` | SQLite 连接、数据目录、加密密钥、敏感信息清洗、基础查询、审计、文件路径 |
| `tools.py` | 工具 schema、参数校验和工具执行，包括读写、搜索、网页、命令、记忆和提醒 |
| `core/conversation.py` | 明确中文设置解析、统一对话设置、确认卡和实际写入 |
| `core/model_roles.py` | 主力、快速、旗舰、路由、记忆、Embedding 和 Rerank 的用途绑定 |
| `core/model_router.py` | 简单、常规、复杂任务分级和模型选择 |
| `core/execution.py` | 多步执行计划、工具顺序、输入版本和执行轨迹 |
| `core/planner.py`、`core/plan_review.py` | 计划结构、依赖校验、草稿复核 |
| `core/workflows.py` | 持续研究的周期、步骤、检查点和版本 |
| `core/experience.py` | 用户偏好、反馈关联、候选规则、冷却和暂停 |
| `core/continuity.py` | 项目进展、接续提示、静默和注意力状态 |
| `memory/index.py` | SQLite FTS5 派生索引、来源摘要和有效性复核 |
| `memory/context.py` | 会话上下文预算、近期正文和重要历史摘录 |
| `memory/facts.py` | 事实版本、日期、生效范围和冲突提示 |
| `memory/graph.py` | 人物、项目、技术、事件、决定和待办的关系图 |
| `memory/semantic.py` | 可选本机 ONNX Embedding 和语义检索 |
| `memory/embeddings.py` | OpenAI 兼容 Embedding 服务、远程向量索引和混合召回 |
| `memory/rerank.py` | `/rerank` 服务档案、候选精排和响应校验 |
| `memory/service_profiles.py` | Embedding、Rerank 专用服务档案及加密密钥 |
| `pi_bridge/` | Pi 项目授权、文件副本、工具 RPC、命令沙箱、历史隔离 |
| `assistant_feed.py` | 动态项、通知摘要、收件箱、主动通知节奏 |
| `discovery.py` | 兴趣画像、公开资讯、联网推荐、封面缓存 |
| `stage3.py` | 工作台目标、产物、巡检、关系和经验入口 |
| `stage4.py` | 技能、私聊渠道、Google OAuth、审计和迁移扩展 |
| `identity.py`、`character.py`、`live.py` | 身份、头像、姿态、生图任务、语音和实时状态 |

## 5. 前端架构

前端是静态 JavaScript、HTML 和 CSS，没有前端构建框架。

### 5.1 入口脚本

`web/index.html` 依次加载页面基础脚本、主聊天脚本、工作台脚本、对话接续、产物、巡检、扩展和形象相关脚本。

| 文件 | 职责 |
|---|---|
| `main.js` | API 客户端、会话列表、模型切换、聊天流解析、审批卡、回答操作和全局设置 |
| `workspace.js` | 设置分组、工作台导航、页面路由和公共表单入口 |
| `work.js` | 记忆检索、事实登记、任务中心部分入口、目标和图谱链接 |
| `journey.js` | 持续研究、经验、执行记录、恢复和接续提示 |
| `studio.js` | 目标、产物、巡检、关系、整理和预算 |
| `feed.js` | 首页、点子、动态、收件箱和通知节奏 |
| `model-roles.js` | 模型用途、Embedding、Rerank、记忆模型和路由配置 |
| `extensions.js` | 技能、私聊渠道、Google 服务、扩展设置 |
| `chat-look.js`、`portrait.js`、`live.js` | 生图、头像、姿态、语音和实时状态 |

### 5.2 通信模式

- 普通设置和查询使用 `/api/*` JSON 请求。
- 聊天使用 `POST /api/chat`，响应为逐行 NDJSON。
- 实时运行状态使用 WebSocket `/api/presence`。
- 附件使用 multipart 上传，附件内容通过独立接口读取。
- 生成、任务和推荐状态通过页面轮询或收件箱读取。

聊天客户端对以下事件做专门处理。

- `sid`：绑定新会话编号。
- `state`：连接、思考、工作、等待确认和空闲状态。
- `text`：流式回答片段。
- `tool`：工具进展。
- `approval`：需要用户确认的动作。
- `close`：关闭确认卡。
- `decision`：普通对话选择卡。
- `route`：模型路由结果。
- `error`、`notice`：失败、中断或拒绝。
- `mid`：回答持久化后的消息编号。

## 6. 数据与持久化

### 6.1 SQLite

主数据库为 `data/linger.sqlite`，SQLite 以 autocommit 连接打开，并设置 `Row` 行工厂。`Store` 在启动时创建和迁移需要的表。

数据可以分为四层。

#### 核心会话层

- `sessions`
- `messages`
- `message_time`
- `message_meta`
- `session_flags`
- `conversation_projects`
- `conversation_focus`
- `decisions`
- `response_feedback`
- `audit`

#### 任务和工作台层

- `jobs`
- `job_parts`
- `activity_items`
- `activity_links`
- `watches`
- `host_watches`
- `goals`
- `drafts`
- `versions`
- `writing`
- `design_tasks`
- `design_trace`
- `workflows`
- `workflow_steps`
- `analysis_checkpoints`
- `workflow_events`

#### 记忆和关系层

- `recall_docs`
- `recall_fts`
- `recall_queue`
- `recall_state`
- `recall_files`
- `memory_anchors`
- `recall_embeddings`
- `recall_service_vectors`
- `memory_facts`
- `knowledge_links`
- `relations`
- `preferences`
- `preference_history`
- `rule_use`
- `topic_pause`
- `excluded`

#### 配置和扩展层

- `config`
- `model_profiles`
- `model_roles`
- `embedding_profiles`
- `rerank_profiles`
- `limits_config`
- `pi_budget`
- `usage`
- `servers`
- `skills`
- `integrations`
- `discovery_*`
- `portrait_sets`
- `peers`
- `inbox`

派生表和索引会在删除来源时由触发器或维护逻辑清理。向量表不属于逻辑备份的核心业务数据，恢复后需要按授权重新建立。

### 6.2 文件数据

| 路径 | 内容 |
|---|---|
| `data/vault.key` | Fernet 主密钥，与数据库同目录保存 |
| `data/memory/USER.md` | 用户档案和偏好 |
| `data/memory/MEMORY.md` | 长期记忆、决定和待办 |
| `data/memory/YYYY-MM-DD.md` | 日期日志 |
| `data/workspace/` | 普通聊天工作区文件 |
| `data/attachments/` | 上传的图片、视频和文本附件 |
| `data/workspace/avatars/` | 头像和动作校准数据 |
| `data/workers.enc` | Cloudflare 生图凭据 |
| `data/muse.enc` | Muse 生图凭据 |
| `data/pi/` | Pi 会话和工具记录，独立于普通聊天上下文 |

文件写入采用临时文件加 `os.replace()` 的原子替换方式。数据目录、数据库、主密钥和关键凭据文件不能是软链接。

## 7. 统一聊天执行链路

### 7.1 请求入口

```text
浏览器填写文本
  ↓
web/main.js sendChat()
  ↓ POST /api/chat
app.py 校验 provider、会话、项目、附件、计划和参数
  ↓
创建 Run 或 PiRun
  ↓
保存用户消息
  ↓
启动 run.start()
  ↓
NDJSON 事件流返回浏览器
```

`POST /api/chat` 会处理以下分支。

- `provider=offline`：本地离线指令。
- `provider=main`：解析已配置的主力模型。
- `provider=auto`：交给智能路由选择本轮模型。
- `project`：创建或沿用 Pi 项目上下文。
- `attachments`：绑定当前用户消息的附件。
- `continuation`：接续项目或历史任务。
- `resume`：续写未完成回答。
- `review`：复用已核对的计划草稿。
- `answer_only`：关闭本轮工具。

### 7.2 Run 循环

`agent.Run.loop()` 的主要顺序如下。

1. 绑定当前模型和预算作用域。
2. 拦截密钥原文请求。
3. 优先处理本地休息、明确设置、记忆变更和可直接核验的个人事实问题。其他请求再按配置选择回答模型。
4. 读取会话压缩摘要与近期正文。
5. 读取身份、技能与跟进线索，离线指令在此返回。
6. 按授权精简早期摘录，匹配已确认事实与关系。
7. 必要时请求用户批准额外事实与资料。
8. 构造系统提示、人格、历史、记忆和当前问题。
9. 调用流式模型。
10. 解析文本和工具调用。
11. 对工具参数、执行顺序、来源版本和授权状态做复核。
12. 对需要副作用的动作发送确认卡。
13. 执行工具并把工具结果返回下一轮模型上下文。
14. 持久化回答、来源和审计记录。
15. 发送空闲事件并关闭流。

普通前台模型循环最多 6 步。计划或研究流程拥有自己的步数限制。模型输出包含工具调用时，当前轮前导文字只作为操作说明保存，不直接作为完整回答继续展示。

### 7.3 工具授权

工具权限由 `tools.py` 的 schema 和 `Run.tool()` 控制。读取类工具和写入类工具的授权边界不同。

需要重点确认的动作包括：

- 多步计划中向云端提供指定工作区文件。普通 `/读取` 可直接在本机读取。
- 写入或覆盖文件。
- 执行本机命令。
- 访问网页、搜索和浏览器操作。
- 调用 MCP。
- 创建提醒和周期任务。
- 写入记忆、事实、产物和报告。
- 发送项目文件给 Pi。
- 发送私聊、邮件或外部服务请求。

确认卡保存 token、工具名和参数。确认等待最多 60 秒，来源、文件版本、计划版本或模型配置在等待期间发生变化时，旧确认失效。

## 8. 多模型编排

### 8.1 用途绑定

`core/model_roles.py` 保存用途与模型档案的绑定，并对模型地址、模型名和密钥变化生成绑定指纹。

| 角色 | 代码标识 | 默认状态 | 主要职责 |
|---|---|---|---|
| 主力 | `main` | 沿用会话选择 | 聊天、工具、规划和最终回复 |
| 路由 | `router` | 关闭 | 任务难度分类 |
| 快速 | `fast` | 关闭 | 寒暄、短文本和简单问题 |
| 旗舰 | `expert` | 关闭 | 复杂推理和长文本 |
| 记忆 | `mem` | 关闭 | 事实提取和摘要整理 |
| 向量 | `embed` | 本机自动 | Embedding 召回 |
| 重排 | `rerank` | 关闭 | 候选精排 |

### 8.2 自动路由

`core/model_router.py` 先使用本机规则处理明显情况。

- 工具、联网、文件、提醒、记忆和配置请求优先交给主力模型。
- 简短问候和明确短文本任务可交给快速模型。
- 超长输入和明显复杂推理可交给旗舰模型。
- 其他请求可发送给路由模型分类。
- 路由分类最多接收当前问题的一部分，不接收历史和工具结果。
- 分类超时或结构错误时回到主力模型。路由配置版本冲突时停止并提示重新核对。

自动路由不改变工具确认和外部发送授权。

### 8.3 记忆模型

记忆模型有两条调用路径。

- 检索页的「提取摘要与事实」：用户先确认单条来源，模型只接收选中原文前 550 字，返回结构化草稿，用户编辑并确认后才能登记。
- 长对话精简：默认关闭。开启后将摘要和本轮问题前 300 字发给记忆模型，模型只返回需要保留的原句行号，程序保留决定和待办等优先内容。无效结果回退本机摘要。

### 8.4 Embedding 与 Rerank

```text
关键词候选 + 本机 ONNX 或远程 Embedding 语义候选
                ↓
            混合召回
                ↓
        最多 30 条候选记忆
                ↓
          可选 Rerank
                ↓
            最多 5 条结果
```

`memory/embeddings.py` 使用 OpenAI 兼容 `/embeddings` 接口，分批建立 `recall_service_vectors`。每批最多 16 条，每条最多 550 字。绑定版本、向量维度和来源摘要均会校验，模型切换时旧向量不复用。

`memory/rerank.py` 使用 `/rerank` 接口。只采用服务返回的候选下标和分数，不采用服务返回的文档正文。异常时回退召回排序。

## 9. 记忆子系统

### 9.1 关键词索引

`memory/index.py` 从普通用户消息和允许的 Markdown 记忆生成 `recall_docs` 和 FTS5 索引。

- 通过 SQLite 触发器记录新增、修改和删除队列。
- 后台维护器增量处理队列。
- `index.resolve()` 在使用命中前重新校验源文件和 digest。
- `excluded` 立即从索引中排除。
- Pi 私有会话、命令消息和助手消息不进入普通记忆索引。

### 9.2 上下文预算

`memory/context.py` 先保留近期消息，再用决定、待办、承诺、偏好等优先词筛选历史片段。普通上下文默认约 10000 字预算，较长历史会生成本地摘要，不改变原始消息。

### 9.3 事实与图谱

事实记录包含主体、属性、范围、生效日期、来源和重要度。同一主体、属性和范围按日期形成版本链，替代旧版本需要当前版本校验。

知识图谱记录实体、关系、来源和适用项目。图谱候选需要用户确认才进入有效关系。删除关系不会删除原始记忆。

### 9.4 跨会话个人资料核对

同一 `Store.root` 的 `USER.md`、`MEMORY.md`、日期文件与 SQLite 记录跨 `sid` 共享。用户切换须由不同数据根和本机访问权限隔离，`sid` 仅关联消息及来源。普通聊天资料不向 Pi 项目自动传递。

1. `app.chat` 保存用户发言，`Run.loop` 先处理显式指令。`memory_request` 识别前置与句尾保存请求，`memory_name` 为档案、长期决定和日记分流。`Run.tool` 校验参数并等待本轮批准。`tools.execute` 去重、检查容量和脱敏差异，原子替换、回读比对，再调用 `index.files` 检查文件版本。原文已写而索引不可用与回读未确认有各自回执。普通消息历史与记忆文件是独立来源，明确记忆指令通过 `excluded` 排除，避免拒绝后从原话重现。
2. `personal.resolve_query` 判断本轮意图和追问指代。直接核对按亲属、属性、上位概念、用户自定义字段匹配原文。`lookup` 合并近期陈述、核心文件、当天日记、有效全局事实和可核验总结。缺少主体或属性时，回查日期归档和普通历史。历史先按展开词做本机 SQL 预筛，再排除提问、假设、附件、归档、项目、已配对外部会话及已排除来源。按来源优先级排序，每层最多 32 条合格候选，输出最多 8 个片段。分值用于排序，不代表概率。`extract` 检查属性，`answer` 只从证据构造回答。明确个人事实直答不经过聊天模型、外部检索或任务路由模型。
3. 普通模型回答仍由 `Store.context` 组装当前会话。`visible_notes` 过滤过期、已排除和显式私密记录，`select_notes` 对每份笔记按 2000 字预算选择相关行。`Run.loop` 在发出请求前记录装配统计。`recall.search`、`retrieve`、`ranked_search` 以及 `/api/recall` 对个人查询复用原文核对，普通搜索保留 FTS5、语义和精排。云端补充额外历史仍需用户确认，审批后校验证据。流式输出按回执检查常见写入及检索声明，不能证明任意生成文本都真实。
4. `memory.revisions` 生成更正或遗忘预览，`Run.change_memory` 审批后重算计划，版本有变化即中止。修改目标文件后回读，并用 `excluded` 撤销列出的来源，依靠现有触发器失效关联项。多文件操作在捕获异常时尝试恢复原文，进程崩溃不具备跨文件和 SQLite 的原子事务保证。独立保留的总结、转述、第三方数据及旧备份需分别核对。
5. 新日志复用 `audit`。`个人资料核对` 记录来源类别、编号、排序分、可用片段数、补查和服务状态，`记忆写入核验` 记录文件及结果，`记忆上下文装配` 记录字符数及请求组装检查。它们不记录问题和家庭正文。`injected` 仅表示发往模型的消息已组装，不能证明服务端最终采用。

详见 [复现及回归记录](verification/2026-12-28-personal-memory.md)。

## 10. 任务和后台调度

`jobs.py` 维护任务队列并执行以下类型。

- `reminder`：一次性和重复提醒。
- `agent`：后台模型分析。
- `watch`：网页、周末、日程、主机资源和灵儿任务巡检。
- `curate`：定期整理日记。

调度器负责到期扫描、并发上限、任务状态、结果持久化、收件箱投递、取消和重试。后台任务独立构造模型消息，不自动携带普通聊天历史。定时任务在服务停止期间不会执行，恢复后根据状态处理过期等待项。

任务重试区分两种含义。

- 继续生成：沿用已保存断点，禁用工具并追加后文。
- 重试原任务：清除旧断点并重新提交原任务，可能再次计费。

### 10.1 独立公开新闻监测

`core.hot_lists` 解析公开热榜与财经、科技快讯。榜单快照按平台独立保存，`TrendIndex` 按标题相邻词组关联媒体事件，每个平台只计一次，日榜归档不参与评分。榜单不会作为验证来源。

`stage2.lifecycle` 管理 `core.news_watch.Watch`，通过 `discovery_state` 中的 `news_watch_*` 键持久化设置、轮询时间、报道、关注状态和已发标记。`Watch.refresh` 并发读公开源、合并并核对候选，和每日 `Discovery.tick` 分开运行。纯公开资讯模式跳过对话兴趣读取，混合模式只在本机进行兴趣加分。`deliver` 在 SQLite 事务中检查额度、写入已公告的 `activity_items`、更新 `rhythm`、统计与审计。网页与可选桌面提示共享一次投递，失败时不重复扣额，收件箱保留记录。`GET /api/news` 读取新闻页，`POST /api/news/settings`、`/api/news/refresh` 和 `/api/news/{id}/{mode}` 分别处理设置、刷新和反馈。见 [实测记录](verification/2026-12-28-news-watch.md)。

## 11. 工作台与研究

### 11.1 多步执行

`core/intent.py` 从目标文本提取可用操作、输入文件和输出文件。预览阶段不读文件、不调用模型、不执行副作用。

`core/execution.py` 约束工具顺序和输入版本。常见顺序是读取或检索 → 报告或写入 → 提醒。计划确认、模型复核和实际工具审批分别存在，任何一层失败都不能自动扩大权限。

### 11.2 持续研究

`core/workflows.py` 保存研究目标、公开 URL、计划期次、步骤、检查点和版本。研究运行时调用网页读取、模型分析和产物保存，步骤状态支持暂停、继续、取消、重试和验收。来源、模型、目标或上游结论变化时，旧检查点不能直接复用。

### 11.3 本机文件工作流

`app.chat` 在普通模型选择之前调用 `core.local_files.parse` 和 `pi_bridge.paths.read_intent`。文件任务沿用 `path_question` / `path_result` 保存，普通聊天上下文和用户消息索引不自动收录。`Store.file_context` 按可见会话维护目录、结果路径、已选路径和过期时间，不缓存正文。`pi_bridge.preview` 执行受限读取。多文件分析使用单独的无工具模型请求，审批后核实模型绑定、授权和实际预览。

可信目录使用数据根下的 `trusted-directories.json`，原子写入规范绝对路径、设备号、inode 和过期时间。默认空，重启后仍按有效期和目录身份核对。使用 `/api/local-files/roots` 读取设置，`/add` 和 `/remove` 变更。没有数据库迁移，不将此文件作为跨机器授权转移。原有 `session_roots`、Pi 项目审批、文件写回和对外分享均独立处理。见[验证记录](verification/2026-12-28-local-files.md)。

## 12. Pi 项目隔离

Pi 项目由 `pi_bridge/` 负责，不和普通聊天工具共享执行上下文。

```text
用户路径或预配置项目
  ↓ 用户确认范围
项目路径解析与安全校验
  ↓
临时只读或写入副本
  ↓
Pi RPC
  ├─ 读取、搜索、查找和列目录
  ├─ 写入与编辑副本
  └─ 只读命令沙箱
  ↓
工具回执、差异和用户审批
  ↓
必要时写回真实项目
```

主要边界包括：

- 路径必须是受支持的绝对路径或服务用户主目录下路径。
- 禁止根目录、主目录整体、系统路径、隐藏目录、链接和硬链接。
- 单文件目标没有 project_bash。临时目录允许受限只读命令，测试及构建检查仅预配置项目可另行申请。
- 项目消息不会进入普通记忆检索。
- 普通聊天不会整体注入 Pi 历史。
- 写回必须显示差异并单独确认。
- 文件变化后旧读写计划失效。
- Pi RPC 的模型登录和费用不计入普通模型预算。

`/改进` 限制为灵儿自身三个指定记忆模块中的一个，或七个指定 CSS 中的一组已有文件。记忆模块在只读隔离副本上跑固定对照，样式走第 22 节的静态预览。两类均要求单独审批。

## 13. 主动性与通知

### 13.1 收件箱

`assistant_feed.py` 将任务结果、巡检结果、推荐和提醒写入 `activity_items`。页面根据 `seen`、`later`、`announced` 和通知节奏显示动态。

### 13.2 通知节奏

`rhythm` 保存静默起止、每日上限、当天已发送次数和最近发送时间。`core/notification_policy.py` 还记录近 7 日摘要统计和临时降频状态。

明确自然语言设置由 `core/conversation.py` 解析。需要更改的设置先生成确认卡，批准后使用当前值和版本条件执行。

当前已实现的潜在需求路径是通知降频。

- 直接抱怨通知过多可以建议临时降低摘要频率。
- 「今天」限定到本地次日零点，否则默认 7 天。
- 定时提醒与普通动态分开处理。
- 拒绝、超时和设置冲突不生效。
- 仅有定时提醒时，不生成无效的普通动态降频建议。

## 14. 推荐和外部服务

### 14.1 每日推荐

`discovery.py` 管理兴趣、主题、公开资讯、搜索服务、封面缓存和推荐卡片。支持自动搜索、DuckDuckGo、SearXNG、Tavily、Brave 和公开订阅模式。推荐来源按内容模式区分是否可读取私人历史。

联网推荐有独立的每日搜索和卡片上限，失败也计搜索次数。网页原文需经过读取和来源核对，卡片反馈支持收藏、忽略、不感兴趣、主题暂停和提醒。

`discovery.recent_sources` 在增量游标之外补查近七天已确认且当前生效的单条记忆。`discovery_state.confirmed_sources` 保存成功处理的消息编号，清空画像时重置。`memory_sources` 复核已保存总结版本和原始引用。`valid_evidence` 核对消息签名、排除状态、隐私和候选状态。`card_available` 在卡片发布、封面读取、操作和主动投递前核对引用。

`GET /api/discovery` 的 `quality.personal` 与 `quality.news` 分开统计。`discovery_cards` 新增 `reaction` 和 `reminded`，前者只写被用户直接操作的卡片，后者标记曾成功设过提醒。旧备份缺少字段时按空字符串和 0 恢复。`feedback_window` 每次从最近七天的卡片重算，不把新反馈永久写入基础兴趣分。`interests[].feedback` 返回本轮反馈修正值。

### 14.2 Google

`integrations.py` 通过本地 OAuth 回调保存 Gmail、Calendar、Drive 权限。Google 查询只在设置页手动执行，不直接开放给普通聊天模型。邮件发送需要单独 `gmail.send` 权限，并经过预览确认。

### 14.3 私聊渠道

`stage4.py` 支持 Telegram 和 Slack 的配对、同步、拟稿、预览和发送。渠道消息进入专属会话和收件箱，发送前允许编辑，断开会清理本地配对状态。外部发送不能由普通模型工具绕过预览确认。

## 15. 形象、语音和生图

### 15.1 身份和头像

`identity.py` 保存称呼、语气、姿态、主题和动画偏好。`character.py` 保存头像素材包、候选图片和姿态任务。头像状态变化使用版本号阻止并发页面覆盖。

### 15.2 生图

当前支持 Cloudflare 和 Muse 两类独立服务。

- 描述、主图、参考图和姿态权限在提交前确认。
- 候选图和状态图以后台 `design_tasks` 记录。
- 取消、超时、失败和重试都有独立状态。
- 迟到的旧候选不能覆盖已变化的主图。
- 生图凭据保存在独立加密文件，不和普通聊天模型密钥混用。

### 15.3 语音和实时状态

`live.py` 处理头像校准和本机 eSpeak 朗读，浏览器负责语音输入和音量分析。`presence.py` 通过 WebSocket 广播等待审批、思考、工具工作、后台任务和送达状态。

## 16. 安全和数据边界

### 16.1 凭据

普通模型配置、模型档案、Embedding 和 Rerank 档案的密钥使用 `vault.key` 加密。Cloudflare 和 Muse 使用独立加密文件。页面只显示密钥指纹或配置状态，不显示明文。

`Store.clean()` 会对已知密钥和部分常见凭据格式做遮蔽。它不能替代人工审核，日志、附件、工作区和模型输入仍可能包含用户自行写入的敏感内容。

### 16.2 审批和版本

高风险副作用依赖以下条件。

- 当前用户确认 token 有效。
- 工具参数未发生变化。
- 文件、记忆、事实、项目或模型绑定版本未发生变化。
- 当前任务不处于运行冲突状态。
- 审批没有超时。

任一条件失败都会停止当前动作并要求重新核对。

### 16.3 外部发送范围

| 场景 | 默认状态 | 外发内容 |
|---|---|---|
| Ollama 聊天 | 本机 | 当前发送给 Ollama 的历史和工具结果 |
| OpenAI 兼容聊天 | 需用户配置和手动选择 | 当前对话按上下文策略发送 |
| Embedding | 默认关闭远程 | 授权后的可检索记忆批次和查询 |
| Rerank | 默认关闭 | 授权后的查询和候选文本 |
| 记忆提取 | 默认关闭 | 用户确认的单条片段 |
| 联网推荐 | 按模式与授权 | 主题、必要的本地活动城市、筛选后的依据 |
| Pi | 项目确认后 | 选定项目副本内容和工具回执 |
| Google | 设置页手动 | 用户选择的查询或邮件内容 |
| 私聊 | 配对、拟稿和发送确认 | 渠道消息和用户最终确认的回复 |

## 17. 备份、迁移和恢复

`maintenance.py` 提供 `audit`、`export`、`import`、`migrate` 和 `reindex`。

```text
停服务
  ↓
保存 SQLite 和私有文件目录
  ↓
加密导出核心数据库、记忆、工作区、附件和配置
  ↓
恢复到不存在的新目录
  ↓
重放删除记录并关闭需要重新授权的能力
  ↓
核对计划任务、渠道、模型用途和外部索引
  ↓
再启动恢复实例
```

默认逻辑备份不包含托管密钥。显式包含密钥时会把加密凭据作为加密备份的一部分保存。远程 Embedding 派生向量不作为逻辑业务数据恢复，恢复后需重新启用和建立索引。私聊渠道需要重新配对，联网推荐默认关闭，等待中的研究默认暂停。

## 18. 可观测性和失败降级

### 18.1 观察入口

- `/api/health`：数据库、调度器、运行中对话、任务、断点和磁盘。
- `/api/presence`：前台和后台实时状态。
- `/api/jobs`：任务状态、运行次数、断点和结果。
- `/api/recall/status`：关键词、ONNX、远程向量和重排状态。
- `/api/embedding/status`：向量索引数量、维度和错误。
- 操作记录页面和 `audit` 表：审批、配置、任务和数据动作。

### 18.2 降级策略

| 失败点 | 当前处理 |
|---|---|
| 路由模型超时或结构错误 | 回到主力模型 |
| 快速或旗舰模型未配置 | 回到主力模型 |
| 记忆模型失败 | 使用本机摘要或不生成草稿 |
| Embedding 服务失败 | 使用关键词召回 |
| Rerank 服务失败 | 保留召回排序 |
| 本机 ONNX 加载失败 | 使用关键词检索 |
| 网页来源不可用 | 尝试受限重试或记录失败 |
| 模型流中断 | 保存已接收正文，标记未完成 |
| 文件或记忆版本变化 | 停止旧动作，要求重新核对 |
| Pi 服务中断 | 标记中断待核，不自动重放 |
| 生图请求失败 | 保留任务失败状态，可手动重试 |

## 19. 当前明确限制

- 仅支持可信单用户本机使用，没有用户登录和远程多租户隔离。
- 自然语言意图识别仍由有限规则和可选分类模型组成，不保证任意口语理解。
- 模型的事实正确性、工具选择质量和推荐质量不能由程序审批替代。
- 模型凭据、外部服务授权和文件写入仍需要用户配置或确认。
- Pi 的第三方模型费用不归入普通 Linger 预算。
- 推送、邮件、私聊和 Google 查询的真实供应商行为受第三方限流和接口变化影响。
- 远程向量与 Rerank 的准确率取决于模型和服务协议，程序只验证响应结构和来源版本。
- 备份和恢复不会自动恢复所有外部授权和派生索引。
- 浏览器模拟不能覆盖真机软键盘、系统麦克风授权、系统通知横幅和真实账单。

## 20. 研究来源、执行回执与能力记录

| 实现 | 存储与接口 | 生命周期 |
|---|---|---|
| `core/report_sources.py` | `report_inputs`，`GET /api/drafts/{ident}` | 新持续研究版本和引用同事务写入。清单记录本期实际输入的清洗后网页摘录指纹（最多 2200 字的输入）、URL、采集时间、期次及正文链接标记。历史报告输入使用 `linger://artifact/{draft}/version/{revision}` 和前 1200 字指纹。没有网页全文副本 |
| 收件箱来源核对 | `source_reviews`，`GET/POST /api/source-reviews` | 在可见且未取消的研究中，按完整 URL 比较最近一次成功报告使用的摘录与历史摘录。同 URL 和新指纹共用一条处理状态，动态计算受影响集合。处理时复核集合、状态和处理版本，冲突返回 409。核对不改变报告本身 |
| `core/receipts.py` | `action_receipts`，`GET /api/action-receipts`、`GET /api/action-receipts/{ident}/check` | 一次审批分配一个随机操作号，输入指纹包含会话、动作和参数。内部同号复用，审批令牌仍一次有效。SQLite 任务与产物同事务，文件先记待核再替换。操作号不是远端重试凭证，核对不自动重写 |
| `core/capabilities.py` | `capability_checks`，`GET /api/model-capabilities` | 按档案与能力保存最近一次测试时间、成功标记、非敏感说明和目标指纹。`POST /api/probe` 的 `capability` 支持 `chat`、`tools`、`schema`，向量与重排沿用已有接口。指纹不符时隐藏，恢复时清空测试记录 |

`Jobs.commit_result` 将任务状态、业务写入、通知编号、关联和审计绑定在一个 SQLite 事务中，提交后才广播。启动恢复按中断状态单独提交，不自动补做外部动作。没有通知的运行不新增关联。

`memory/embeddings.py` 将 `embedding_error`（后台暂停）与 `embedding_block`（停止向量请求）分开。部分建库失败允许核对仍有效的向量，查询异常回退关键词。暂停标记在进程内，重启后按持久化配置和索引继续检查。已授权的向量查询仍可能计费。

## 21. 代码入口速查

| 需求 | 入口文件 |
|---|---|
| 启动服务 | `run.sh`、`app.py` |
| 数据库和密钥 | `storage.py` |
| 普通聊天 | `agent.py`、`tools.py` |
| 中文本地设置 | `core/conversation.py` |
| 多模型用途 | `core/model_roles.py`、`core/model_router.py` |
| 记忆检索 | `recall.py`、`memory/index.py`、`memory/context.py` |
| Embedding | `memory/embeddings.py`、`memory/semantic.py` |
| Rerank | `memory/rerank.py`、`memory/service_profiles.py` |
| 事实和关系 | `memory/facts.py`、`memory/graph.py` |
| 提醒和后台任务 | `jobs.py`、`stage2.py` |
| 多步执行 | `core/intent.py`、`core/execution.py`、`core/plan_review.py` |
| 持续研究 | `core/workflows.py`、`core/planner.py` |
| Pi 项目 | `pi_bridge/`、`app.py` |
| 通知和收件箱 | `assistant_feed.py`、`core/notification_policy.py` |
| 联网推荐 | `discovery.py` |
| 产物和巡检 | `stage3.py`、`studio.py` |
| 私聊和 Google | `stage4.py`、`integrations.py` |
| 身份和生图 | `identity.py`、`character.py`、`chat-look.js` |
| 页面入口 | `web/index.html`、`web/main.js`、`web/workspace.js` |
| 测试 | `tests/test_*.py`、`tests/*_browser.py`、`tests/*.cjs` |

## 22. 2026-12-23 工作树的实际路径

本节以代码为准，不代表旧进程已经加载变动。服务端装配文件是 `app.py`、`stage2.py`、`stage3.py` 和 `stage4.py`。仓库没有 `stage5.py`，第五阶段行为分布在 `identity.py`、`jobs.py`、`agent.py` 等文件。

| 领域 | 写入与读取 | 数据边界和失败行为 |
|---|---|---|
| 对话 | `web/main.js` → `POST /api/chat` → `core/conversation.route`、`pi_bridge/paths.parse` → `agent.Run` 或 `PiRun` | `literal=true` 使用普通文本、禁止工具和项目。本机访问检查通过后，响应头 `X-Linger-Request` 对应运行审计。聊天与通用错误卡可通过 `GET /api/audit/{trace}` 查询本次请求最近 100 条记录中的脱敏摘要。API 错误按路由模板、状态码、耗时记录，流式执行失败沿用运行审计。部分模块仍有独立提示 |
| 身份 | `identity.UserProfile`、`GET/POST /api/profile`、`core/conversation.configure` | 称呼当前值、修订号及最近 20 条更改前值、时间和来源原子写入 `memory/identity.json`。首页、设置、记忆手册、称呼检索和普通及 Pi 人格读取同一份状态。不会改写旧聊天或清空旧笔记。旧称呼原文仍可能从历史命中 |
| 场景偏好 | `identity.UserProfile.preferences`、`core/experience.py`、`core/conversation.py` | `preferences` 表为唯一规则来源。对话和设置共用 `save_preference`，启用前核对依据及版本。`GET /api/profile` 返回生效规则，模型按场景选取至多 6 条。归档、排除等使来源失效后，下次读取会停用对应规则 |
| 项目 | `core/session_root.py`、`conversation_focus`、`pi_paths`、`pi_bridge/project.ts` | `/目录` 选择现有目录，按可见会话在 `Store.session_roots` 缓存 30 分钟授权。重新验证路径及设备号、inode。操作历史进入独立项目分支。授权不随重启恢复。手输命令对过滤副本做有限只读操作，`core/file_access.py` 统一生成只读确认卡，目录绑定仅用于定位。普通模型与 Pi 分享审批独立，后续任务重新确认。设置撤销可信目录会清除重叠的会话授权与文件列表。Pi 在副本发送与写回前核对原授权，新文件按批展示差异，已有文件单独确认。普通 `/执行` 仍使用普通工作区，云端读取按任务确认文件快照 |
| 工具 | `agent.tool_set` 与 `SCHEMA` 生成该步实际工具列表，`agent.missing_tools` 检查核心注册 | `GET /api/today` 返回缺失工具、索引与候选告警。`/能力` 提供注册概览。[执行环境能力清单](file-access.md) 与模型的能力问答共用 `core.file_access.description`，清单外的模型自述不能证明服务可连 |
| 记忆 | `memory/candidates.py`、`stage2.lifecycle`、`core/model_roles.extract`、`memory/facts.py` | `model_roles` 的 `extract` 指纹单独授权；新增非离线普通发言经规则筛选后排队。`memory_candidates` 存消息 ID、来源摘要、目标指纹、创建时间、状态、重试次数与草稿。每 5 秒检查，失败后 60、120 秒各补试一次。确认前不写 `memory_facts`，拒绝清草稿，排除或删除会清理候选。原发言依然属于普通历史和独立检索授权范围 |
| 动态 | `discovery.recent_sources` → `extract_interests` → `active_interests` → `news_agent.NewsAgent` → `personal_cards` → `publish_cards` | 最近 7 日普通发言及可用记忆，自动新主题先待确认。已确认主题按持续天数、搜索历史和衰减分筛前 5，缺少可用近期主题才选手动关注。仅公开资讯沿用独立模式。可用时本机编码器对个人卡片做相似度加权。最多每天 3 张新卡。仍有文本匹配和来源检查，不保证推荐精准 |
| 任务 | `core/task_runtime.py`、`core/recovery.py`、`core/text_pipeline.py` | 复用 `planner.Outline` 规划 1 至 4 步，依赖满足的节点并发执行。`POST /api/decision` 的 `unattended` 仅适用于本轮分析审批。`stage2.lifecycle` 启动单消费者，恢复记录由 `GET /api/executions` 返回。临时工具支持固定文本算子及 `core/tool_forge.py` 的受限逐行表达式。沙箱测试和运行确认分离，保存沿用 `skills.save_skill` |
| 自改 | `pi_bridge/improvement.py`、`pi_bridge/ui_review.py`、`pi_bridge/releases.py`、`core/quality_gate.py` | 审批绑定项目快照指纹。内置对照和可选独立评分通过后另行确认写入。双主题、双尺寸、三种场景检查。恢复点加密落盘，`stage2.lifecycle` 在启动时核对并回退未完成批次。保留旧版 JSON 恢复入口。 |

候选接口 `GET /api/memory/candidates` 读取可核对的候选与失败项。`POST /api/memory/candidates/{mid}/{action}` 只处理 `retry`、`reject`。`POST /api/facts` 接受 `candidate` 和 `source`，核对后在同一事务保存事实和候选状态。配置关闭时清除排队任务，备份恢复不自动开启后台提取。

## 23. 目标架构与迁移路线（尚未全部落地）

| 顺序 | 目标 | 当前差距与下一道验收条件 |
|---|---|---|
| 0 | 对话诊断与请求追踪 | 已支持错误卡按请求查询。仍需覆盖独立提示和后台任务、按实际供应商校准价格，复核具体凭据告警文件 |
| 1 | `conversation / identity / projects / memory / tasks / discovery / extensions` 各自拥有唯一写入口 | 称呼、场景偏好已分别收敛。已实现任务内多文件确认及单进程撤销传播。模型、兴趣与目录授权仍由各自服务管理，未实现跨进程撤销广播。详见 [阶段 1 验证](verification/2026-12-29-phase1.md) |
| 2 | 从活跃问题生成可解释动态 | 已接入来源复核、七天反馈统计和有限排序调整。[固定对照](verification/2026-12-29-phase2.md) 覆盖本机语义排序。仍需独立盲测和实际使用数据评估相关性、采纳与误推。 |
| 3 | 有依赖、预算、检查点与降级的任务运行时 | [无人值守恢复演练](verification/2026-12-29-unattended.md) 已覆盖连续中断、完成节点及工具结果复用。自动恢复限明确授权的只读任务，写入和外发不自动重放。 |
| 4 | 自改前后统一盲评与发布回滚 | [阶段 4 验证](verification/2026-12-29-phase4.md) 已接入构建绑定的外部评分、样式联合审批和中断回退。已接入[运行态交互、改进建议、技能评估和托管发布](verification/2026-12-29-runtime-release.md)。仍需独立题集和真实生产环境验收。权限、迁移、凭据不在自改范围。 |
| 5 | 精简入口与视觉统一 | 取得七日真实主动使用次数、成本、失败率和维护成本后逐项定级。未取样前不隐藏核心入口，不根据模拟通过数决定去留 |


## 24. 运行态验收和托管发布

`core/improvement_signals.py` 按结构化事件汇总七天改进建议，并根据三十天临时工具使用记录生成技能候选。`GET /api/experience` 返回 `proposals` 与 `skill_candidates`。`POST /api/improvements/{kind}/dismiss` 忽略一批建议，`POST /api/skill-candidates/{key}` 绑定最近记录与方法版本，命名后保存，空名称表示暂不保存。统计表不进入逻辑备份。

`pi_bridge/runtime_review.py` 使用 bubblewrap、独立 Uvicorn 进程和临时 Unix 套接字，浏览器只访问本机随机端口。完整项目在 `improvement.evaluate` 中依次验收基线及候选。托管模式的 `pi_bridge/canary.py` 使用固定入口转发 HTTP 和 WebSocket 字节流。`POST /api/recovery/canary` 将已经批准的 `.staged` 暂存记录切换到 `.requested`。通过独立预检和空闲检查后进入 `.trial`，健康观察通过后提交 `.release`，异常则恢复原版。`POST /api/recovery` 对托管版本提交 `.rollback` 请求。托管进程启动时优先处理未完成的 `.trial`，未执行的申请恢复为待批准状态。旧版恢复点仍保留原兼容逻辑。
