# 主动跟进验证记录

在 `linger/` 使用临时 SQLite 库和隔离的 Chrome 实例验证。没有启动用户实际数据目录中的服务，也没有使用真实模型、付费搜索或向他人发消息。

## 验收路径

| 场景 | 验证方式和结果 |
|---|---|
| 自动兴趣优先 | 3 个手动标签和 1 个近期对话主题同时存在，检索列表中对话主题排首位，手动补充 1 个。手动证据过期后，同名对话主题保留，重新添加可续期。 |
| 主题聚合 | “表弟最近在找工作”和“表弟正在求职”合为 1 个主题，保留两条消息编号。重复扫描不增权。排除或删除原话，候选随之删除。 |
| 新闻 | 以当天的本机新闻卡片为夹具。单次弱提及低于 0.80，重复讨论并明确喜欢后命中。仅公开资讯模式、主题静音均不触发新闻匹配。 |
| 日期和提醒 | 按消息当日解释“明天”。前一天和过期后都不发，到期当天服务重启能重新准备，静默结束后才投递。 |
| 话术与纠偏 | 通过 `/api/chat` 发送离线对话，后台生成话术、问询和下一步。删除本机候选保留原话。归档、明确撤回关注和求职完成的用例均通过。 |
| 限频 | 关闭摘要不投递，并发请求只消费一次。每批最多 2 条，同一主题只选 1 条。每日上限和五分钟冷却分别阻止再次投递。 |
| 形象与入口 | Chrome 验证整理、等待确认和新提醒各自的姿势，覆盖朗读、思考、完成、空闲伸展、减少动画和双页面状态。兴趣标签面板可展开话术、清理本机候选、添加和删除手动标签。 |

## 日志样例

下列记录来自 `tests/test_proactive.py::test_event_digest_and_audit` 的临时数据库，按 JSON 展示。`sid` 表示来源会话，`mids` 表示关联消息，`item` 指向收件箱条目，新闻会填写 `card`。日志不复制对话原文。分数用于筛选和排序，未做概率校准。

```json
[
  {"trigger":"对话结束","item":1,"kind":"沟通话术","reason":"提到了他人的求职进展","sid":1,"mids":[1],"score":0.92,"card":null},
  {"trigger":"对话结束","item":2,"kind":"下一步","reason":"对话提到面试准备","sid":1,"mids":[2],"score":0.87,"card":null}
]
```

```sql
SELECT time, sid, result FROM audit WHERE action='主动推送' ORDER BY id DESC LIMIT 20;
```

## 执行记录

- `.venv/bin/python -m pytest -q -s tests/test_proactive.py` 通过 8 项，输出上面的日志。
- `PYTHONPATH=. .venv/bin/python tests/discovery_browser.py` 输出 `Discovery UI OK`。
- `node tests/portrait.cjs` 输出 `portrait OK`。
- `git diff --check` 通过。

首次全量测试发现旧备份兼容性和无创建日期的旧手动标签问题。恢复时已允许旧备份缺少新增表，无可核实日期的旧手动标签按失效处理。首次形象回归发现迟到的后台状态覆盖前台完成动作，调整状态优先级后通过。

修复后执行 `.venv/bin/python -m pytest -q`，收集到的 281 项全部通过，用时 148.66 秒。全量测试启动后补充了重启时静默测试和抽取规则的细化，单独重跑最新的 8 项主动跟进测试全部通过。两次 pytest 都只有 FastAPI 引用 OpenTelemetry 旧接口的弃用警告。

提交前从暂存区导出隔离目录，不依赖工作区未提交的记忆总结模块。运行 `.venv/bin/python -m pytest -q tests/test_{proactive,discovery,news_agent,feed,notification_policy}.py tests/test_features.py::test_export_restore_and_inspect`，44 项全部通过。再次执行上述两项 Chrome 回归，均通过。
