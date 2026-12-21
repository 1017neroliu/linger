# 每日资讯 Agent 验证记录

2026-12-21 在 `linger/` 执行。自动化用临时资料库，联网冒烟测试仅用公开话题，无真实模型调用。

- `.venv/bin/python -m pytest -q --tb=short` 通过 102 项，出现 1 条 OpenTelemetry 弃用警告。
- `PYTHONPATH=. .venv/bin/python tests/discovery_browser.py` 通过。覆盖旧服务缺接口时的提示、默认模式、SearXNG 设置、仅公开资讯隐藏模型、取消授权、查看进度、跨面板停止、重新生成和收藏。
- `node --check web/discovery.js`、`ruff check discovery.py news_agent.py browsing.py tests/discovery_browser.py tests/test_news_agent.py` 和 `git diff --check` 通过。
- 仅公开资讯模式实际请求 4 个 RSS 源，尝试读取 5 页，4 页可读取，生成 3 张近期动态。未调用模型。
- 智能自动搜索使用示例话题 Python，规划和卡片模型使用固定响应。DuckDuckGo 与 Bing 浏览器共搜索 2 次，读取 6 页，第三轮决定停止。上限 2 张，落库链接为 `https://www.python.org/downloads/release/python-3150/` 和 `https://devguide.python.org/versions/`。
- 本机 8765 主服务已重启，状态与进度接口返回 200。保留原单源配置。16:40 的原定时任务在提取兴趣时返回结构化结果错误，未检索。随后增加代码围栏、数组兼容及阶段提示，未重放用户历史或主动调用用户的模型。真实模型兼容性仍需后续正常运行验证。

## 兴趣标签与图文卡片复核

- 后续加入标签、城市匹配和原文配图后，`.venv/bin/python -m pytest -q --tb=short` 通过 108 项，有 1 条 OpenTelemetry 弃用警告。
- 提交前重跑推荐相关的 25 项测试和 `tests/discovery_browser.py`，均通过。浏览器覆盖批量添加与移除标签、缩略图加载，以及 1280px 和 390px 下滚动查看第四条推荐和展开列表。
- `.venv/bin/python -m pip check` 通过。升级需按 README 安装包含 Pillow 的依赖。

免费网页可能因地区、改版和限流缺失。读取成功只说明可打开文本。主题匹配和标题比对不等同于新闻事实核查。停止生成无法撤回已发出的请求。未对第三方付费搜索做联网测试。
