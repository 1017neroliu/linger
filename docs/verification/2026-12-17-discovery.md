# 2026-12-17 每日联网推荐（动态/点子）验收记录

## 已执行

- `.venv/bin/python -m pytest -q tests/test_discovery.py`：4 项管线层测试通过（可控模拟搜索结果与模型）。
- `.venv/bin/python -m pytest -q`：85 项全部通过（原 81 项无回退）。
- `PYTHONPATH=. .venv/bin/python tests/feed_browser.py /tmp/discovery-shots`：原有浏览器回归通过（截图表面积、点子、收件箱、移动端）。
- `node --check web/discovery.js web/feed.js web/workspace.js`：语法检查通过。
- 真实搜索连通性自测（只读，仅一次 DuckDuckGo HTML 请求，不调用模型、不发聊天原文）：返回 3 条结果。

## 未执行 / 限制

- 未使用真实模型 + 真实搜索做盲测生成（需要用户在设置里配置搜索服务与模型后自行点「立即刷新」）。
- 未在真实浏览器中截图验证「已配置」状态下的联网推荐卡片 UI（现有自动化夹具不配置搜索服务，只覆盖未开启状态与回归）。
- 费用仅为预估：DuckDuckGo、SearXNG 显示 0，Tavily/Brave 预估也记为 0，实际以服务商账单为准。
