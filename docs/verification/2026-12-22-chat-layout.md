# 长对话布局与阅读位置

Chrome 临时资料库复现了短窗口中审批内容把页面撑高的问题。812 × 375 视口展示长审批卡时，修复前页面高度为 516 px，消息区为 0 px。修复后外层高度为 375 px，消息区、审批区和输入框独立布局。长对话不再逐条强制滚动。向上阅读时显示「回到最新消息」，流式回复结束后仍保留阅读位置。

- `PYTHONPATH=. .venv/bin/python tests/chat_layout_browser.py /mnt/data/linger-layout` 通过。80 轮历史，三种主题，1366 × 768、375 × 810、375 × 568、812 × 375 共 12 组。检查了文档高度、输入框位置、上翻后流式追加、回到底部和长审批卡。桌面与手机截图为 `chat-1366.png`、`chat-375.png`。
- `PYTHONPATH=. .venv/bin/python tests/stream_browser.py` 通过。
- `PYTHONPATH=. .venv/bin/python tests/feed_browser.py /tmp/linger-layout-feed3` 通过。初次回归中视口外的流程图保留默认高度，改成渲染后立即发送尺寸，复测 iframe 高 86 px、图形高 70 px。
- `node --check` 检查 `web/main.js`、`web/feed.js`、`web/diagram.js`，`ruff check tests/chat_layout_browser.py` 与 `git diff --check` 通过。现有服务已返回新静态文件。未实测物理手机软键盘。
