# Linger 界面重构自测记录

本轮使用本机 Chrome、临时资料库和测试脚本内的模型及图片服务夹具。正式盲测路径由验收方临时指定。未进行真人十秒识别测试，也未调用真实模型验证计费或生成质量。

## 阶段一 · 信息架构

- 已做。主导航保留对话、动态、点子、产物。目标、巡检、关系、任务中心从动态进入。侧栏底部保留头像、状态和设置按钮。设置按形象、模型与密钥、扩展与连接、记忆、数据与安全、高级分组。
- 已做。动态、点子、产物、设置使用右侧抽屉，网址记录页面与主要子页，刷新恢复抽屉位置。产物链接包含版本和编辑页签。搜索、置顶、归档、重命名复用原有操作。批量归档可只勾选以 `[test]` 或 `[acceptance-test]` 开头的对话，确认后可从归档恢复。
- 部分完成。`app.py` 在 `/api/home` 的只读查询中比较标题和第一条用户消息前 28 字。仅对匹配的标题在前端提炼动作与主题，复杂长句仍可能截断。手动改名和原始消息保持原存储方式。手动改回与原文前 28 字完全相同的标题仍会匹配。刷新不恢复未保存的表单、已展开的动态正文或已加载的历史分页。
- 主要文件为 `app.py`、`web/index.html`、`web/workspace.js`、`web/workspace.css`、`web/main.js`、`web/feed.js`、`web/studio.js` 和 `web/extensions.js`。
- 对照图在 `reports/muse/0-*-chat.png` 和 `reports/muse/1-*-chat.png`。

## 阶段二 · 对话主线

- 已做。按称呼和时段问候，展示今日摘要、一个点子与未完成事项。在点子抽屉保留原先的三条推荐和反馈补位。没有资料时展示记录偏好的起步卡。今日面板复用相同数据，保留悬浮球和形象定制。
- 已做。统一选项、进度、审批、产物卡片，折叠一般工具步骤，保留压缩标记和失败状态。将自定义执行计划、巡检选择器、服务地址、备份命令、预算收进高级设置。
- 部分完成。网络、鉴权、限流等常见错误提供处理建议。为方便用户核对授权范围，审批保留操作参数、目标和必要的原文。用户输入、模型回复、历史记录以及第三方服务返回的内容仍可能含技术用语。
- 主要文件为 `web/feed.js`、`web/main.js`、`web/companion.js`、`web/portrait.js`、`web/chat-look.js`、`web/watch.js`、`web/work.js`、`web/studio.js`、`web/extensions.js` 和 `web/workspace.js`。
- 对照图在 `reports/muse/1-*-chat.png` 和 `reports/muse/2-*-chat.png`。

## 阶段三 · 视觉与响应式

- 已做。统一主界面颜色、层级、卡片、按钮、输入框和线性 SVG 图标，常规按钮过渡 150 ms，支持减少动效。保留原有三种主题和伙伴形象动画。主题选择在设置的形象组中。
- 已做。在 1440、820、390、320 像素宽度检查主界面、抽屉和输入区横向溢出，并检查悬浮球和输入框位置。新增高级入口、刷新恢复、标题提炼、测试对话筛选和产物编辑页恢复的测试。
- 部分完成。关键操作有禁用说明，未逐项覆盖所有扩展与角色控件。旧主题和形象专用样式继续使用原有数值，未把全部动画重设为同一时长。
- 主要文件为 `web/workspace.css`、`web/workspace.js`、`web/index.html`、`web/main.js` 和 `web/work.js`。
- 对照图在 `reports/muse/2-*-chat.png` 和 `reports/muse/3-*-chat.png`。`reports/muse/index.html` 汇总自测图，`3-mobile-menu.png` 单独展示手机导航。

## 执行结果

| 检查命令 | 结果与范围 |
| --- | --- |
| `.venv/bin/python -m pytest -q` | 72 通过。FastAPI 引用的 OpenTelemetry 模块有 1 条弃用警告 |
| `node tests/workspace.cjs` | 四档宽度通过，包括入口、刷新、滚动恢复、搜索、改名和测试对话筛选 |
| `node tests/browser.cjs` | 通过。离线操作、审批、任务、主题、产物编辑与导出、巡检、记忆、扩展 |
| `node tests/portrait.cjs` | 通过。伙伴状态、悬浮球拖动与恢复、减少动效 |
| `PYTHONPATH=. .venv/bin/python tests/images_browser.py reports/muse/images` | 通过。模拟图片生成、取消、恢复、重试、修改与应用 |
| `PYTHONPATH=. .venv/bin/python tests/feed_browser.py reports/muse/feed` | 通过。点子补位、单选、多选、范围、自由输入、收件箱、Mermaid 和批量归档 |
| `PYTHONPATH=. .venv/bin/python tests/acceptance_browser.py` | 通过。历史压缩标注、记忆审批与连接异常重试 |
| `PYTHONPATH=. .venv/bin/python tests/stream_browser.py` | 通过。断点续写、移动端悬浮球和周末提醒 |

测试脚本随入口变化调整。`tests/workspace.cjs` 为本轮新增，其他浏览器脚本沿用已有业务断言并调整交互路径。截图在已忽略的 `reports/` 下。未修改用户运行中的资料库，未提交 Git。未做验收方指定盲测。
