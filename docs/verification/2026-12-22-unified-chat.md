# 统一对话与自然语言设置

- `core/conversation.py`、`app.py`、`storage.py`、`maintenance.py` 管理可见会话、独立项目上下文和当前目标。新表为 `conversation_projects` 和 `conversation_focus`。旧接口未启用统一参数时仍执行原有会话校验。项目首次在新界面继续时，原会话号和消息编号保留，项目记录归入独立上下文。聊天历史按消息编号合并。普通模型上下文、记忆检索和项目执行分别读取所属数据。
- `agent.py`、`pi_bridge/__init__.py` 和 `pi_bridge/history.py` 处理日常设置、审批和项目任务。项目审批未通过时不切换最近目标。`assistant_feed.py`、`core/experience.py`、`core/continuity.py` 处理搜索、归档、时间线和进度入口。Web 输入框移除项目选择器，使用已有的模型设置与审批卡片。
- `tests/test_conversation.py` 验证中文时段、跨年提醒、重复安排去重、拒绝不写、停用偏好、取消提醒、旧会话迁移、内容隔离、搜索和归档同步。`tests/paths_browser.py` 在同一会话中进行项目修改、刷新、日程查询、继续核对、拒绝切换、批准新路径、创建周提醒、设置偏好、解除关联。`tests/memory_browser.py` 验证显式选择额外资料。

```sh
.venv/bin/python -m pytest -q
for t in paths_browser memory_browser execution_browser journey_browser continuity_browser chat_layout_browser; do
  PYTHONPATH=. .venv/bin/python "tests/$t.py" /mnt/data/linger-unified
done
ruff check app.py core pi_bridge agent.py assistant_feed.py maintenance.py storage.py tests/{paths_browser,memory_browser,test_conversation}.py
for f in web/{main,journey,continuity,work}.js; do node --check "$f"; done
git diff --check
```

使用临时数据库、真实 Chrome、真实 Pi CLI 与本机模型夹具。未调用真实云端模型，未改变正式环境的用户提醒、偏好或密钥。路由基于明确表达和最近目标，不能保证任意口语均可识别。普通聊天仍使用已有的模型选择，额外资料共享、文件读写和实际设置变更保留审批。示例截图为 `one-chat.png` 和 `reminder.png`。

## 部署结果

全量 pytest 171 项通过，114.72 秒，1 条 OpenTelemetry 弃用警告。六组浏览器回归和上述静态检查通过。服务空闲时保存 `data/before-unified-chat-20261222-144437.sqlite`，SQLite 快速检查通过。重启后首页已无项目模式选择器，数据库与调度器正常，混合检索队列为零。首页、研究、经验、恢复、执行记录和工作台接口均为 200。升级前快照只含 SQLite，恢复前应保留新数据和独立文件。
