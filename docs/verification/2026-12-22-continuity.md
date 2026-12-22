# 智能规划、知识图谱、项目记忆和主动接续

2026-12-22 · Linux / SQLite / Python 3.10 / Chrome。测试使用独立合成数据，不将用户资料发送给真实模型。

## 设计与验证边界

| 能力 | 实现 | 限制 |
|---|---|---|
| 智能规划 | `core/plan_review.py` 与 `core/execution.py` 校验模型、目标、权限集合、前置依赖和顺序。`agent.py` 在草稿执行前用无工具模式复核，允许两次顺序纠正或草稿补正，实际执行仍需既有审批 | 最多四类操作。未开放任意工具组合，规划与复核模型可能产生相同错误。生成费用单独记录，执行和复核共享执行预算 |
| 知识图谱 | `memory/graph.py` 和 `memory/index.py` 从有来源的明确关系、事实、目标和项目事件构建交互图谱。手动关系支持删除、唯一段落移动、来源失效过滤。项目数据按授权和归档过滤 | 关系建议是有限本地规则，手动关系的文字匹配不是任意多跳推理。查看旧备份或已外发的内容不受当前排除记录追溯控制 |
| 项目长期记忆 | `core/continuity.py`、`pi_bridge/history.py` 与 `pi_bridge/__init__.py` 按每轮用户消息 ID 关联回答、检查计数、写入和用户确认的决定、下一步。分享会重查当前版本 | 模型建议只从回答前 450 字中提取，历史记录无法重建缺失的命令事件。普通 Pi 执行只记录命令类型及可识别的测试计数，不保存原始终端输出到项目检查表 |
| 主动陪伴 | `assistant_feed.py` 从待核研究、未完成执行和已等待至少 15 分钟的项目进展中最多选一条。服从静默、冷却、上限、归档和用户反馈。连续忽略会降低同类首页提示频率 | 本地首页建议不调用外部服务，不自动执行操作，不推断健康状况。已有收件箱、计划任务和明确提醒保持独立 |

`web/continuity.js`、`web/journey.js`、`web/work.js`、`web/feed.js`、`web/main.js` 与页面样式提供各入口。`storage.py` 初始化新增表，`maintenance.py` 兼容旧逻辑备份。`stage2.py` 把中断的 Pi 轮次标为待核，不自动重新执行。

## 复现

```sh
.venv/bin/python -m pytest -q
for test in continuity_browser execution_browser journey_browser memory_browser; do
  PYTHONPATH=. .venv/bin/python "tests/$test.py" /mnt/data/linger-four
done
ruff check core memory pi_bridge agent.py tests/test_continuity_features.py tests/continuity_browser.py
for file in web/{continuity,main,journey,work,feed}.js; do node --check "$file"; done
git diff --check
```

`tests/test_continuity_features.py` 覆盖只给目标的规划、未授权步骤、重排、目标变化、复核失败补正、草稿批准前不落地、图谱来源排除、关联的云端授权、项目隔离、记录修改冲突、分享失效和主动降频。浏览器脚本检查了首页接续、更新项目记录、项目图谱、静默、个人知识关联、邻居切换、计划展示、复核和产物审批。使用真实 Chrome、本地模型夹具；Pi 交接使用真实 Pi 进程与模拟提供商。未用付费模型评估准确率，未自动提交或推送代码。长期试验为此前启动的合成任务检查，不能证明本次新增能力已长期稳定。

## 最终部署复核

- 全量测试 **152 项通过**，耗时 101.73 秒，1 条 OpenTelemetry 弃用警告。静态代码、JavaScript 语法和 `git diff --check` 通过。新增 `continuity_browser.py` 验证首页接续、项目时间线、项目图谱、个人关联、手机布局、模型规划与草稿复核。
- 服务空闲后保存 `data/before-continuity-20261222-115850.sqlite`，快速检查通过并重启。重启后的 `/api/health` database、scheduler 正常，混合检索 `pending=0`，研究、经验、恢复、执行记录、注意力、知识图谱、suggestions、today 均返回 200。项目 timeline 和 `continuity.js` 返回 200。
- Pi soak 仍在运行，已观察到首轮和 60 轮合成并发提醒，队列为 0。72 小时与 7 天未结束，不能标记长期稳定性完成。正式服务未请求付费模型。
