# 灵儿个人助理体验验收记录 · 2026-12-16

本轮覆盖助理交互和原有能力回归。浏览器截图来自同一条隔离流程，使用临时 SQLite、合成配置、模型协议夹具和模拟网页。未把个人对话、记忆或图片发送给模型。未使用提前指定的业务题材验证推荐质量。正式盲测待用户出题。

## 如何复测

在 `linger/` 运行以下命令。Chrome 专项使用临时端口，结果写入指定目录。

```sh
./release.sh
PYTHONPATH=. .venv/bin/python tests/feed_browser.py reports/assistant-ui
PYTHONPATH=. .venv/bin/python tests/acceptance_browser.py
.venv/bin/python -m pytest tests/test_feed.py -q
```

## 逐项判定

| 内容 | 结果与复现 | 边界 |
|---|---|---|
| 首页、空对话、伙伴栏 | 部分。查看 01-home，选择模型并批准生成，展开依据，开始后进入新会话。伙伴栏显示目标最新稿的下一步、提醒时间和未读数量 | 空库展示记录入口。初始只有本地线索，需确认才能生成。每次最多发 40 条来源和近期主题反馈，生成最多 8 条。时间为模型估计，云端金额未知。目标下一步按文本标记抽取，未完成判断可能有误 |
| 反馈与去重 | 部分。02-feedback 记录拒绝一张后同组两张同时消失。单测核对 604800 秒期限，稍后隐藏一小时，开始后隐藏一天 | 相同来源和已识别同类会过滤，主题归一化和词项相似度可能误判。没有实等七天或真实模型跨题验证 |
| 收件箱 | 已做。08-inbox 展开变更。首次建立基线、原值重复、数值变化三轮只收一条，比较原会话全部消息不变。支持已读、未读、稍后、查看关联对话或产物 | 既有投递留在原位置。巡检失败仍在任务记录和审计中查看。旧私聊渠道收件独立保留 |
| 节奏 | 已做。收件箱打开通知节奏。单测检查静默、上限零、两类合并、已读和稍后 | 默认 22 点至 7 点静默，每天最多三次。首次可立即提示，之后至少间隔五分钟，页面轮询时归并。无系统推送，静默不暂停执行 |
| 安排与选择 | 部分。03 到 06 为单选、多选、滑块和确认，最后直接自由输入。脚本校验四次后续输入。07 为独立巡检审批，批准后建立基线 | 卡片由模型函数调用产生，普通确认不能批准工具。自然语言提醒、后台分析和公开 HTTPS 网页巡检依赖模型正确提取参数，未测真实模型命中率 |
| 审批、进度、取消 | 部分。01-progress、01-stopped 验证生成取消后服务端退出，旧建议顺序不变。聊天支持阶段、时间、字数及停止，任务中心可取消。写文件、外发及新增付费入口有确认 | 普通聊天按发送时选择的模型计费，无逐条二次询问。未统一所有旧流程的确认样式。既有请求可能计费，无法撤销已执行行为 |
| 上下文 | 已做。原会话 7 共 10548 字，摘要与近期正文合计 10000 字，摘要非空。单测覆盖单条超过 15000 字、旧决定和末尾保留 | 按字符计，系统指令、记忆及工具另计。超长单条保留尾部并从之前部分提取摘要，可能丢细节，原文仍在 |
| 产物 | 已做。09-preview 从我的产物打开并排预览，Chrome 断言 KaTeX 节点和隔离 iframe 内流程图 SVG 均存在 | 支持 Markdown 预览中的公式和 Mermaid flowchart、graph。下载源文保留代码。窄屏上下分区。未经人工逐图审美验收 |
| 会话 | 已做。10-manage 搜索后打开管理，接口验证正文搜索、置顶、改名、标记批量归档、恢复。11-mobile 检查 375 × 810 页面宽度 | 批量仅限标题以 [test] 或 [acceptance-test] 开头的对话，保留原文。真实库未批量处理。移动端使用 Chrome 模拟 |
| 内部细节、连接和文件 | 部分。操作细节折叠，常见计划转自然语言。Google 标明仅手动。文件声明与工作区整份覆盖规则一致，检测部分错误否认时补充能力说明 | 高级设置、旧记录、审计可见技术字段。未增加 Google 自动工具，未测外部账号端到端或真实模型文件理解 |
| 正式盲测 | 未做 | 等待临时场景。协议夹具和已有素材均不能替代 |

## 验证和数据保护

发布日志 `reports/20261216-110131.log`，70 项 Python 测试通过，1 条 OpenTelemetry 弃用警告。专项 `feed_browser.py` 和 `acceptance_browser.py` 退出码均为 0。初次取消测试暴露断开轮询未结束服务端请求，改为直接等待断开信号；第二次发现取消前卡片提前换序，修正后完整复测通过。

重启前确认活动对话和任务均为零，重启后数据库和调度器健康，在用 `feed.js` 与工作区一致。只读比对六个验收会话、42 条相关消息及前 75 条审计的分组哈希相同。`data/workspace/acceptance-test-20261215.txt` 的 SHA-256 仍为 `0b33e5d44359d6bc62f34436a565280149715538b59eabff5cb64832aba9d0dd`。

## 变更文件

- 推荐、动态、选择和工具涉及 `assistant_feed.py`、`decisions.py`、`agent.py`、`tools.py`、`app.py`、`storage.py`。
- 任务及兼容涉及 `jobs.py`、`studio.py`、`host_metrics.py`、`stage2.py`、`stage3.py`、`maintenance.py`。
- 界面涉及 `web/feed.js`、`web/feed.css`、`web/index.html`、`web/main.js`、`web/work.js`、`web/studio.js`、`web/watch.js`、`web/portrait.js`、`web/extensions.js`、`web/diagram.html`、`web/diagram.js`、`web/vendor/` 下的 KaTeX、Mermaid、字体与许可证。
- 验证涉及 `tests/test_feed.py`、`tests/feed_browser.py`、`tests/test_stage2.py`、`tests/test_stage3.py`、`tests/test_watch_format.py`、`tests/clock.py`、`tests/browser.cjs`、`tests/portrait.cjs`、`tests/acceptance_browser.py` 和 `README.md`。工作区另有前轮形象与验收修改，未提交 Git。
