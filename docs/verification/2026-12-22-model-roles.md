# 按用途分配模型

## 验证结果

```sh
.venv/bin/python -m pytest -q
PYTHONPATH=. .venv/bin/python tests/model_roles_browser.py
ruff check agent.py app.py assistant_feed.py core/{conversation,continuity,model_roles,notification_policy}.py memory/semantic.py recall.py stage2.py storage.py tools.py maintenance.py tests/test_{notification_policy,model_roles}.py tests/model_roles_browser.py
for f in web/{main,model-roles,work,workspace,feed}.js; do node --check "$f" || exit 1; done
git diff --check
```

全量 pytest 185 项通过，124.26 秒，1 条 OpenTelemetry 弃用警告。Chrome 场景和静态检查通过。

- `tests/test_model_roles.py` 验证用途持久化、无效配置整体回滚、过期版本拒绝、模型变更后绑定失效、`main` 调度、提取授权与撤销来源。模型夹具验证长对话按记忆模型、主力模型的顺序调用，选取原句、保留决定，以及行号越界或格式错误时沿用本机摘要。
- 重排测试使用 `httpx.MockTransport` 核对本机 Ollama 地址、输入顺序和模型名，验证相似度排序、异常维度回退、调用用量和关键词模式。
- `tests/model_roles_browser.py` 使用独立临时目录、临时端口和真实 Chrome。核对用途分配、自动精简授权、360 像素视口无横向溢出、新会话默认模型、旧会话保留、取消提取不调用模型、核对草稿后再登记。

没有使用正式资料库或调用真实模型服务。测试不证明特定模型支持结构化返回，也未测量实际延迟、召回质量和费用节省。没有变更 Pi 的模型选择、已有任务的目标模型或生产服务进程。
