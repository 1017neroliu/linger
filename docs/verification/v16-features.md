# Linger 四项新功能实现与验证（v16）

本轮在 v9–v15 已验收能力之上新增四项功能，全部在临时资料库与模拟服务下验证，不触碰真实配置与真实计费请求；未提交 Git。

## 一、功能说明

### 1. 多模型配置与切换

- 数据表 `model_profiles(id,name,kind,model,base_url,secret,created)`，标识为 `profile:<id>`；保留原有 `config` 表与内置 `offline` / `openai` / `ollama` 行为。
- `storage.py`：`provider_kind()` / `provider_label()` / `model_config()` / `profiles()` / `configure_profile()` / `delete_profile()` / `target()`。`profiles()` 只返回 `has_key` 与 `fingerprint = sha256(secret)[:10]`，不含明文；`clean()` 会抹除所有已知密钥值。
- `app.py`：
  - `GET /api/models`、`POST /api/models`（新增/编辑）、`POST /api/models/{id}/delete`；
  - 校验：名称 1..40；模型 `^[\w.:/-]{1,100}$`；OpenAI `base_url` 仅 https、无凭据/query/fragment、自动去掉尾部 `/chat/completions`；密钥 `[!-~]{10,512}`；Ollama 拒绝非空密钥；**更换 base_url 时必须重新输入密钥**（400「切换地址需要重新输入密钥或勾选删除，旧密钥不会自动转发」）；对话/任务忙时 409；
  - `/api/probe` 对不存在或 offline 的配置返回 400；`/api/home` 增 `profiles`；
  - `agent.py` 改为按 `kind` 决定协议（OpenAI 兼容与 Ollama 都走 `/v1/chat/completions`，Ollama 固定 `http://127.0.0.1:11434`），并保留 `model(store, provider, messages, allow)` 调用签名；
  - `budget.py` 费率判定改用 `provider_kind`；`jobs.py` / `stage3.py` / `stage4.py` / `assistant_feed.py` provider 校验放宽到 `profile:N`，后台分析拒绝 offline；
  - `maintenance.py`：检查 profile 的 base_url 与密钥；导出时清空 profile 密钥；恢复白名单加入 `model_profiles` / `attachments` / `message_attachments` / `response_feedback` 与 `attachments/` 目录；凭据扫描跳过附件内容。
- 前端：对话顶部 `#provider` 由 `refresh()` 动态重建，含内置项与自定义 `profile:N`（带 `data-kind`）；设置 → 模型与密钥 → 选择模型与管理密钥 底部新增 `.modelManager`：列出配置卡（名称、类型、模型、地址、密钥指纹）、添加/编辑/保存修改/切换使用/删除，表单字段名为 `profileName/profileKind/profileModel/profileBase/profileKey`，避开既有 `[name=key]` 与 `.primary` 选择器。`feed.js`/`studio.js`/`work.js`/`extensions.js` 的 provider 判定改用 `providerKind()`。

### 2. 对话附件（图像 / 文件 / 视频）

- 数据表 `attachments(id,sid,name,mime,size,kind,text,stored,created)` 与 `message_attachments(message INTEGER,attachment INTEGER,PRIMARY KEY(message,attachment))`；文件保存在 `<数据目录>/attachments/`（目录 0700、文件 0600、随机 token 文件名、拒绝软链）。
- 上传 `POST /api/attachments`（multipart `file` + `sid`）：
  - 图片 png/jpg/jpeg/gif/webp，magic bytes 校验；视频 mp4/mov/webm 校验 `ftyp` / EBML 头；文本 txt/md/csv/tsv/json/log/yaml/yml 必须 UTF-8 且不含 NUL；SVG/HTML/JS 等仅作 `kind=file` 以 `.bin` 保存，只展示元数据；
  - 大小上限：图片/文本 10 MiB、视频 20 MiB、单条最多 8 个（超出 413 / 提示）；文本截取前 20000 字符注入上下文；
  - `GET /api/attachments/{id}` 需要 `X-Linger`，带 `X-Content-Type-Options: nosniff`，媒体 `inline`，其它 `attachment`；未关联消息前可删除，已发送返回 409。
- 发送：`/api/chat` 新增 `attachments: [id]`，`text` 允许为空（无文本无附件返回 400「请输入内容或添加附件」）；续写不能带附件；用户消息插入后绑定 `message_attachments` 并更新 `attachments.sid`。
- 模型注入：`Store.context` 在用户内容后追加 `attachment_notes`（文本摘要 + 元数据）；`Run.loop` 仅 OpenAI 兼容类型且最新用户消息带 ≤4 张 ≤5 MB 图片时，经 `store.vision_messages()` 把最后一条 user 消息转为 OpenAI 多模态数组（`data:<mime>;base64,...`）；Ollama 只给元数据；离线模式回复「离线模式不支持读取附件，请切换模型后再发送。」。
- 历史 `/api/history/{sid}` 仅在附件非空时附加 `attachments` 字段（保持 `history/1` 两次调用一致）。
- 前端：`#chat` 按钮行首位新增 `#attach`（40px 热区）+ `#attachInput` + `#attachmentTray`；串行上传、可逐个移除；消息气泡内图片/视频通过 `X-Linger` fetch 转 blob URL 显示，其它文件显示回形针与大小；`openSession` 清理待发附件并 revoke blob URL；发送逻辑支持空文本带附件。

### 3. 复制按钮

- 用户消息：`.userRow > .user(.userText) + .userActions`，复制按钮读取用户原文。
- AI 输出：`.replyActions` 首位「复制」，`copyText()` 优先 `navigator.clipboard`，失败回退临时 textarea + `execCommand("copy")`，1.2 秒内显示「已复制」或「复制失败」。

### 4. 点赞 / 点踩与偏好记忆

- 数据表 `response_feedback(mid INTEGER PRIMARY KEY, sid INTEGER, rating INTEGER, reason TEXT, stamp TEXT)`；`POST /api/feedback`（`mid/rating∈{-1,0,1}/reason≤300`）：
  - 仅允许 assistant/partial 消息；`rating=0` 删除；其它即时写入 `memory/USER.md` 受控块 `[反馈 #mid] 满意/不满意：原因`（最多保留 20 条，atomic 写入）；
  - 写入记忆失败返回 500「偏好记忆写入失败，请检查记忆文件权限」；审计记录「回答反馈」。
- 反馈给 AI：`Run.loop` 读取最近 6 条反馈，非空时在系统提示追加「以下是用户近期对回答的反馈…」JSON 块。
- 流式 `mid` 事件：`Run.start` finally 中在 `state 空闲` 之前发送，前端 `reply?.setMid(v)` 绑定消息 id。
- 前端：`markdown.js` 的 `replyActions` 增加「复制 / 有帮助 / 没帮助」；点踩展开 `.feedbackReason`（最多 100 字），保存后按钮 `aria-pressed="true"`；历史加载通过 `setFeedback` 回显状态和 `.feedbackResult`。

## 二、验证记录

| 检查 | 命令 | 结果 |
|---|---|---|
| Python 全量回归 | `PYTHONPATH=. .venv/bin/python -m pytest -q` | 80 passed（新增 `tests/test_features.py` 5 项），1 个 opentelemetry 弃用警告 |
| 新功能浏览器回归 | `PYTHONPATH=. .venv/bin/python tests/features_browser.py` | `features browser OK`（profile 新增/编辑/删除/切换、图片多模态请求、文本附件移除、附件 tray、复制、点踩原因写入 USER.md、刷新回显；三主题 + 390 的对话页与多模型管理页 AUDIT 均无 <40px 按钮、对比度 ≥4.5、无水平溢出） |
| 既有工作区布局 | `node tests/workspace.cjs` | `390 OK`、`320 OK`（含 320px `#chat` 按钮同行断言） |
| 既有端到端 | `node tests/browser.cjs` | `browser OK` |
| 既有验收 | `.venv/bin/python tests/acceptance_browser.py` | `acceptance browser OK` |
| 视觉审计（临时资料库，输出 `/tmp/v16`） | `.venv/bin/python tests/visual_browser.py /tmp/v16` | 通过：无 `<40px` 按钮、对比度全部 ≥4.5、无水平溢出、390/320 工具栏同行；三主题与 1440/390 截图已生成 |
| 动态 / 伙伴 / 流式 / 产物修订 | `tests/feed_browser.py`、`tests/portrait.cjs`、`tests/stream_browser.py`、`tests/revision_browser.py` | 分别输出 `... OK` |

### 兼容性实测要点

- 320px 按钮行加入 `#attach` 后，`@media (max-width: 390px)` 隐藏 `#chatLook/#shortcuts/#voice` 的图标并去掉 gap，实测 320/360/375/390 四个宽度五个按钮 y 坐标完全一致、无换行，热区均 ≥40px。
- `tests/test_feed.py` 的 `history/1` 一致性断言通过（附件/反馈仅在非空时返回）。
- 发送前移除待发附件时改为重绘整个托盘（`renderTray()`），修复移除最后一个附件后 `#attachmentTray` 仍显示空容器的问题。
- 所有 75 项既有 pytest（含 `model()` 签名、离线 400 不泄露密钥、header/trust_env 断言）未改动通过；新增 5 项覆盖 profile 校验与预算、附件上传白名单/绑定/上下文、反馈记忆与提示注入、备份导出恢复与 `maintenance.inspect`。

## 三、未验证边界与说明

- 真实 OpenAI 兼容网关、真实 Ollama、真实图片/视频识别未在真实服务上调用；多模态请求只通过生成 `data:` 数组的模拟 `agent.model` 验证。
- `#attach` 上传中的忙碌态、20 MiB 视频大文件、浏览器剪贴板在无权限下的回退路径由代码路径与单测覆盖，未做真实大文件与受限权限的手工点测。
- 真实用户资料库、服务地址与密钥未读取或修改；未提交 Git。
- 当前模型仍不能直接查看截图画面；截图只作为产物留存在 `/tmp/v16`，未像素级复核。

## 四、多模型切换与上下文 / 记忆（本轮补充）

### 行为事实

- **文字上下文不丢失**：`Store.context(sid)` 每轮都从同一 `sid` 的 `messages` 表重建摘要 + 近期正文（`CONTEXT_LIMIT=10000` 固定，不随模型变）；`agent.Run.loop` 在新一轮按请求的 `provider` 解析配置，但携带的仍是同一会话历史。实测同一会话第 1 轮用 `profile:N`、第 2 轮切 `openai`，第 2 轮 `agent.model` 收到 `system / user / assistant / user`，包含第 1 轮问题和回答。
- **长期记忆不丢失**：`memory/USER.md`、`MEMORY.md`、daily、反馈偏好（`feedback_rows(6)`）是全局注入，与 provider 无关；切换模型后系统提示仍包含人设、记忆、摘要与反馈偏好。
- **不会边生成边切**：`busy()` 在对话/生成中禁用 `#provider`；服务端在活跃会话或后台任务运行期间对配置新增/修改/删除返回 409；后台任务（定时/巡检/产物生成）绑定创建时的 provider + `target` 快照，配置变化会报「模型配置已变化，请重新创建任务」。
- **图片能力与 provider 绑定**：只有 OpenAI 兼容类型且最新一条用户消息带图时才以多模态数组发送；旧图片、Ollama、离线只得到 `attachment_notes` 元数据；离线模式带附件直接回复不支持读取附件。

### 本轮补齐

- 数据表 `message_meta(mid INTEGER PRIMARY KEY, provider TEXT, label TEXT, model TEXT)`：保存每条助手/续写消息生成时的 provider 标识、显示名（`离线回答` / `OpenAI · gpt-x` / `Ollama · qwen` / `自定义名 · model`）与模型名；不写任何密钥，随备份导出/恢复（已加入 `maintenance.restore` 白名单）。
- `agent.Run.checkpoint` 在创建或更新 partial/assistant 时记录来源（续写切换模型会更新为最终写入者）；历史接口 `/api/history/{sid}` 在来源非空时附加 `provider` 与 `model` 字段（空时不加，保持既有历史接口形状与 `history/1` 一致性）。
- 前端：
  - 切换模型（`#provider` change）时在当前会话末尾追加非持久化 `.notice`：在线→「已切换至 {名称} · 上下文与记忆继续保留，下一轮将发送给新模型」；离线→「已切换至离线指令 · 不调用模型，历史与记忆保留在本机」；
  - 旧配置被删除/失效时（`refresh()` 回退或 `openSession` 读到失效保存值）提示「原模型配置已删除或失效，已切换为离线指令 · 历史与记忆保留在本机」；在模型管理页删除正在使用的 profile 也会给出同样提示；
  - 同一会话存在多个模型来源时，在每条助手回答顶部显示 `由 {来源} 生成` 的 `.modelSource` 标签；单一来源会话不显示；
  - `#provider` 提示与多模型管理说明补充“切换不会清空当前会话，历史与记忆保留；图片识别仅 OpenAI 兼容模型且仅最新一条消息”。
- 兼容性：切换提示只写入 DOM `.notice`，不写 `messages` 表；新来源标签不在 `.assistant .markdown` 内，不改变既有精确文本断言；代码中保留 `mode()` 无提示路径用于 `openSession` 程序化设置。

### 验证

| 检查 | 结果 |
|---|---|
| `tests/test_features.py::test_switch_model_keeps_context_and_records_source` | 同会话 `profile:N` → `openai` 第 2 轮消息含 `system/user/assistant/user`、USER.md 偏好；历史分别返回 profile 与 OpenAI 来源；离线回答来源为 `离线回答`；删除 profile 后旧配置 400；备份导出恢复含 3 条 `message_meta` |
| `tests/features_browser.py` | 切换模型出现 `.notice` 且含「不调用模型，历史与记忆保留在本机」/「上下文与记忆继续保留」；刷新后 `.modelSource` 为 `由 备用网关 · gpt-test 生成` 与 `由 离线回答 生成`；三主题与 390 的 AUDIT 无 <40px 按钮、对比度 ≥4.5、无溢出 |
| 全量回归 | `pytest -q` 81 passed；`workspace.cjs`（820/390/320）、`browser.cjs`、`acceptance_browser.py`、`visual_browser.py /tmp/v17`、`feed_browser.py /tmp/fb17`、`portrait.cjs`、`stream_browser.py`、`revision_browser.py /tmp/rev17` 全部通过 |
