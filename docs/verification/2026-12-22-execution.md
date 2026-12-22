# 多步执行、预算和经验验证 · 2026-12-22

本轮修改普通模型执行、审批与轨迹（`agent.py`、`core/execution.py`、`stage2.py`、`app.py`）、持续研究检查点（`core/planner.py`、`core/workflows.py`）、偏好来源和版本（`core/experience.py`）、预算（`budget.py`、`stage3.py`、`pi_bridge/__init__.py`）、存储和逻辑恢复（`storage.py`、`maintenance.py`），以及 `web/main.js`、`web/work.js`、`web/journey.js` 和 `web/studio.js`。

## 复现

```sh
.venv/bin/python -m pytest -q
PYTHONPATH=. .venv/bin/python tests/execution_browser.py /mnt/data/linger-execution
PYTHONPATH=. .venv/bin/python tests/journey_browser.py /mnt/data/linger-execution
PYTHONPATH=. .venv/bin/python tests/memory_browser.py /mnt/data/linger-execution
ruff check core memory pi_bridge budget.py agent.py tests/{test_execution,execution_browser,journey_browser}.py
for file in web/{studio,main,work,journey}.js; do node --check "$file"; done
git diff --check
```

- 三组 Chrome 脚本均通过。临时工作区中通过表单选择输入、写入，确认审批前文件不存在，批准后核对文件内容与执行回执，检查 375 像素页面宽度。另测了统一预算开关、计划、偏好、单次 Pi 记忆交接和删除。截图位于 `/mnt/data/linger-execution/`。
- `tests/test_execution.py` 覆盖六步执行、越界和注入阻断、输入版本冲突、审批中撤销记忆、统一预算、偏好失效与清理、技能统计、旧备份和新备份恢复，以及同一期检查点重用和来源变化重算。执行模型和远端页面使用测试夹具，测试结果不能代表真实模型的工具选择成功率。没有调用付费模型。
- 限额开关使用独立表，默认不改变旧预算。老逻辑备份不含新表时按默认值恢复。撤销偏好不删除历史原文与备份。执行轨迹仅保存工具类型、状态和必要回执，原问题从原消息读取。服务中断期间状态不明的操作需要人工查验，不会自动回放。长期研究检查点为本地明文，阶段完成或取消后移除。

## 部署结果

全量 pytest 共 140 项通过，耗时 99.53 秒，1 条 FastAPI OpenTelemetry 弃用警告。上述 Ruff、JavaScript 与 Git 检查通过。在 `/api/health` 确认 `active=0`、`jobs=0` 后保存 `data/before-execution-20261222-112411.sqlite`，SQLite `quick_check` 通过，二次核对空闲后重启 `linger`。数据库与调度正常，混合检索已载入，队列为 0。`/api/research`、`/api/experience`、`/api/recovery`、`/api/executions`、`/api/studio` 返回 200。临时长测服务 `linger-soak` 仍在运行，未完成 72 小时和 7 天验证。此快照只包含 SQLite，回退前须保留升级后的消息、删除记录和独立文件，先在独立目录验证。
