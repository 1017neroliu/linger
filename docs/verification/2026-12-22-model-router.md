# 智能路由与会话分级

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest -q tests/test_model_router.py
PYTHONPATH=. .venv/bin/python tests/model_roles_browser.py
ruff check core/model_router.py core/model_roles.py agent.py app.py tests/test_model_router.py tests/test_model_roles.py tests/model_roles_browser.py maintenance.py
for f in web/{main,model-roles,work,workspace,feed}.js; do node --check "$f" || exit 1; done
git diff --check
```

全量回归 188 项通过，118.44 秒，1 条 OpenTelemetry 弃用警告。全量收集后新增的分类协议与预算用例随路由专项单独运行，专项 4 项通过。静态检查和 Chrome 隔离场景通过。

- 本机规则、模型分级、工具优先、缺档回退、分类超时、非法字段、配置冲突、手动指定和离线设置均有测试。模拟流式响应检查路由请求没有带历史和工具，预算不足时未发出分类请求。
- Chrome 验证用途分配、360 像素宽度、快速和旗舰档的实际请求及历史来源、手动退出和自动模式按会话恢复。模型使用测试夹具，未测量真实模型分类准确率、延迟和成本。
- 确认无活跃对话、后台任务和推荐生成后，使用 SQLite 在线备份保存 `data/before-model-router-20261222-171234.sqlite`，`PRAGMA quick_check` 通过。重启本机 `linger.service` 后数据库与调度器正常，未启用自动分级、自动精简或外部模型。备份仅包含 SQLite，不包括单独保存的文件。
