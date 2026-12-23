# 根据对话反馈临时调整通知

## 验证方法

```sh
.venv/bin/python -m pytest -q tests/test_notification_policy.py
ruff check agent.py core/conversation.py core/notification_policy.py core/continuity.py assistant_feed.py tests/test_notification_policy.py
node --check web/main.js && node --check web/feed.js
git diff --check
```

- 使用临时 SQLite 资料库核对拒绝、冲突、恢复、到期、工作时段、周末、跨年午夜、静默和每日额度。普通动态在工作时间保持未提示状态，定时提醒可以单独送达。摘要领取与统计写入处于同一个事务。
- 用固定日期记录多日摘要，核对混合摘要只计一次、提醒按条计数、窗口外日期清理和仅有提醒时不弹降频卡。统计从新版本开始，不将收件箱消息数量当作历史投递次数。
- 使用 `httpx.MockTransport` 分别检查 OpenAI 和 Ollama 请求里的工具定义，模拟分片工具调用，验证引文展示、拒绝和确认。每轮只发送一次模型请求。没有接入真实模型，不能据此推断真实语义识别率。
- Chrome 与临时服务中依次发送“最近工作太忙了，每天推送这么多消息有点烦。”、“今天通知太频繁了”、“恢复通知节奏”。分别拒绝、批准、批准，检查 `/api/today` 中 `reducedUntil` 依次为缺省、次日零点、缺省。基础静默时段和每日上限保持不变。
