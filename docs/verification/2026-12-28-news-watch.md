# 公开新闻持续采集与提醒验证

## 现场核对

2026-12-28 11:43 本机完成每日联网推荐，卡片 3/3。杭州事故发生于 13:17 左右。下午检查百度热榜时，前 50 条没有对应标题，澎湃时事和中新网滚动页均有报道。此前没有独立于每日任务的新闻采集器。

16:55 在原有上海常住城市、混合模式和已满的每日卡片额度下启用新闻监测、重要提醒和本机桌面通知。原有静默时段 22 点至 7 点、每日上限 3 次均未修改。首次采集 10 个栏目，获取 265 条报道，合并为 234 个事件，6 条候选完成网页标题核对。杭州事件的三篇报道来自两家媒体，规则分 100，16:55:16 写入动态，16:55:17 桌面通知命令返回成功。回执表示桌面接受请求，无法证明用户看到了横幅。单独运行的抓取测试也观察到部分网站偶尔返回代理错误，单个来源失败不会清空已有事件。

- [中新网报道](https://www.chinanews.com.cn/sh/2026/12-28/10756005.shtml)
- [澎湃新闻转交警通报](https://www.thepaper.cn/newsDetail_forward_34802439)
- [澎湃新闻转潮新闻现场报道](https://www.thepaper.cn/newsDetail_forward_34802088)

## 自动验证

- `.venv/bin/python -m pytest -q` 通过 339 项，用时 200.79 秒。随后补充两项调度与限频测试，`.venv/bin/python -m pytest -q tests/test_news_watch.py` 最新 16 项全部通过。仅有 FastAPI 引用 OpenTelemetry 旧接口的弃用警告。
- `PYTHONPATH=. .venv/bin/python tests/news_watch_browser.py` 输出 `news UI OK`。临时库中检验多来源展开、关注、忽略、恢复、城市保存、刷新页面、窄屏和通知跳转。
- `node tests/workspace.cjs` 在 1440、820、390、320 像素通过。`git diff --check` 与新增及修改脚本的 `node --check` 通过。
- 轮询使用固定来源和同域链接，不依赖付费搜索。通知门槛 85 分，还必须有高影响和通报或多来源依据。分数是内部优先级，不能用作事实置信度。网站发布时间与事发时间不同。标题匹配不能证明独立采访，可能出现同一稿件多家转载、近似事件误合并、标题不同漏聚合等情况。

## 多平台热榜扩展

12 月 28 日 17:53 在本机执行公开源刷新，19 个入口均有返回。微博公开快照 50 条（15:46 更新），B站归档 50 条（12 月 27 日），今日头条 50 条、抖音 50 条、知乎 49 条、腾讯新闻 48 条、网易新闻 10 条、百度 50 条。财联社电报 17 条、36氪快讯 20 条按发布时间进入新闻池。微博、B站直连接口分别遇到 HTTP 403、412，使用带日期的公开备选来源，不能保证实时同步。杭州事故关联微博快照第 6 位和知乎第 2 位，已通知事件没有重复投递。

`.venv/bin/python -m pytest -q tests/test_{hot_lists,news_watch,news_agent,discovery,notification_policy,proactive}.py --tb=short` 通过 66 项。`PYTHONPATH=. .venv/bin/python tests/news_watch_browser.py` 输出 `news UI OK`。真实 Chrome 核对平台切换与时间标识，375 像素宽度无横向溢出。`node --check web/news.js`、`git diff --check` 通过。

## 论坛热帖

18:06 在运行实例核对到 22 个来源、11 个榜单。LINUX DO 直连返回 403，公开日榜 RSS 转载获取 10 条；V2EX 官方接口 10 条；NodeSeek 公开热帖频道 20 条，按回复数排序。Chrome 分别打开三个榜单，375 像素下无横向溢出。原通知数仍为 2。

`.venv/bin/python -m pytest -q tests/test_{forum_boards,hot_lists,news_watch,news_agent,discovery,notification_policy,proactive}.py --tb=short` 通过 70 项，包含来源过滤、过期、去重、排名变化及热度不作为证据。`PYTHONPATH=. .venv/bin/python tests/news_watch_browser.py`、`node --check web/news.js` 和 `git diff --check` 通过。
