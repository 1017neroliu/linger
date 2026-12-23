# 独立 Embedding 与语义召回

```sh
.venv/bin/python -m pytest -q
PYTHONPATH=. .venv/bin/python tests/rerank_browser.py
PYTHONPATH=. .venv/bin/python tests/model_roles_browser.py
ruff check memory/{service_profiles,embeddings,rerank,semantic}.py core/model_roles.py tests/{test_embeddings,rerank_browser}.py app.py budget.py maintenance.py storage.py stage2.py recall.py
node --check web/main.js && node --check web/model-roles.js
git diff --check
```

- 通过临时数据库和 HTTP 模拟服务验证独立档案与复用 OpenAI 兼容档案的请求地址、Bearer 认证、响应乱序、重复下标、向量长度与维度变化处理。增量测试检查未变化记录不重复请求、排除后删除向量、项目消息隔离、跨模型丢弃过期结果、恢复备份后关闭远程索引。530 条合成记录验证跨页检索。
- 两组 Chrome 测试通过。临时 HTTP 服务接收固定测试样例，取消授权时未收到记忆。确认后索引 3 条合成记录，模拟 `coffee` 查询匹配不含该关键词的中文记录。手动重建验证接口先清空派生向量，随后再次达到 3/3。项目预览的本机查询不请求远程服务。包含 360 像素宽度和原有 Rerank 回归。
- 静态检查通过。所有模型响应来自测试夹具，不代表特定厂商协议、召回精度或实际计费。

全量 200 项通过，138.69 秒，1 条 OpenTelemetry 弃用警告。确认本机服务空闲后保存 `data/before-embeddings-20261222-180025.sqlite`，SQLite 快速检查通过。重启后数据库和调度器正常，模型档案、用途与重排配置保留，标准 Embedding 远程索引未启用。
