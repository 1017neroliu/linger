# 2026-12-28 阶段 0 请求诊断与首页告警

对应《Linger 优化与自主进化方案书》11.7、13.3。验证使用临时资料库、本地 Chrome 与模拟模型，没有修改运行中的服务或真实用户数据。

- `.venv/bin/python -m pytest -q tests/test_request_audit.py tests/test_phase0.py --tb=short` 通过 41 项。覆盖并发请求隔离、路由参数和异常文本脱敏、全局日志超过 100 条、访问检查、审计写入失败、流式失败和索引暂停。
- `.venv/bin/python -m pytest -q tests/test_stage1.py tests/test_stage2.py tests/test_feed.py tests/test_features.py --tb=short` 通过 27 项。两组测试均有 FastAPI 引用 OpenTelemetry 的弃用警告。
- `node --check web/main.js` 与 `node --check web/feed.js` 通过。
- `PYTHONPATH=. .venv/bin/python tests/phase0_browser.py` 首轮发现新版首页索引告警位于 940 px 视口下方。调整后通过首屏及侧栏命中检查、文件读取失败查询、历史卡片过期、面板 422 脱敏查询与修正提示。截图保存在运行时输出的临时目录，含 `health.png`、`tool-error.png`、`panel-error.png`。

查询只展示匹配请求的允许字段。全局操作记录仍有独立入口。未通过本机访问检查的请求不写诊断。审计库不可写时保留原始响应，查询可能为空。流开始后无法重写 HTTP 状态码，依赖原有 Run 失败事件。未验证真实供应商、移动端或后台任务跨请求关联。
