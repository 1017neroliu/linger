# Linger 状态机审计与治理

## 结论

本轮目录收录 7 组跨模块生命周期，仅描述主要转换，不强制执行，也不覆盖所有子流程。大部分已经有持久化状态或事件，但前端和后端还同时使用布尔值、CSS class、中文阶段文案、数据库字符串和时间槽判断同一件事。最容易产生“界面看起来空闲、后台仍在运行”或“按钮看起来可用、请求实际被 409 拒绝”的问题。

本轮采用增量方案。保留所有历史状态值和已有 API 事件格式，新增只读状态机目录 `/api/state-machines`，并给 `agent.Run` 增加稳定的内部 `phase`、有限长度的转换历史和安全快照。

## 状态机清单

| 机器 | 当前表达 | 主要风险 | 决策 |
|---|---|---|---|
| 对话运行 | `Run.send("state")`、`controller`、`partial`、`pending`、`active_chats` | 同时存在运行阶段、回答类型和审批状态，容易互相覆盖 | 保留旧事件，新增标准化 `phase` 与快照 |
| 工作区 | hash、`dialog.open`、`#inboxView.hidden`、`subview` | URL、弹窗和抽屉可能短暂指向不同页面 | 继续由 `workspace` 统一导航，状态目录暴露当前运行态 |
| 任务 | jobs.status、due、cron、`Jobs.running` | 任务状态转换散落在恢复、取消、执行和提交结果路径 | 维持数据库值，下一步应集中 transition helper |
| 审批 | decision_events.state、Run.pending、UI approval | 超时、拒绝、取消和执行中状态有多套文字 | 保留既有事件，后续统一 decision contract |
| 记忆候选 | memory_candidates.state、summary state、facts、preferences | “候选”“待确认”“已保存”分布在多个表 | 保留存储边界，设置页只读展示统一语义 |
| 联网推荐 | progress.running、last_slot、last_status、卡片 status | 调度、手动刷新和卡片有效期相互独立 | 保留持久化字段，增加状态快照便于 Agent 诊断 |
| 目标与工作流 | goal_state.status、goal_steps.status、revision、job grants | revision 冲突与状态变更同时决定是否允许操作 | 继续以 revision 为并发真相，所有 UI 操作显示冲突原因 |

## 标准化语义

前端可以继续接收旧的中文状态事件。诊断和 Agent 使用稳定阶段名。

- `created`
- `thinking`
- `working`
- `waiting`
- `retrying`
- `done`
- `error`
- `cancelled`

`agent.Run` 内部保存最近 20 次阶段转换，包括标准阶段、已登记的文案和时间。未登记文案统一显示“处理中”。结束阶段取自实际运行结果，前端仍收到“空闲”。接口仅返回活跃运行，不保留已结束运行的快照。不会把这份历史写入聊天正文，也不会改变 NDJSON 事件结构。

## UX、DX、AX 决策

### UX

用户看到的文案继续使用中文业务语义。状态目录不会暴露给普通导航。已有按钮、审批、刷新和错误流程保持不变。后续 UI 应将“等待确认”“处理中”“需要重试”分别呈现为动作、进度和恢复入口。

### DX

`core/state_machines.py` 作为只读契约目录，集中记录机器、状态和主要转换。`/api/state-machines` 返回目录和运行快照，可用于浏览器诊断、回归测试和问题报告。后续新增状态时先更新目录，再改业务逻辑。

### AX

Agent 可以通过 `/api/state-machines` 判断当前是否有活跃对话、后台任务、新闻采集或推荐生成，避免根据单个 UI 文案猜测系统是否空闲。对话快照只返回 sid、trace、phase、工具、provider、审批等待和最近转换，不返回密钥、正文或私人记忆。

## 后续高价值改造顺序

1. 给 jobs 增加集中式状态转换函数，并拒绝非法转换。
2. 给 decision_events 统一 pending、approved、executing、completed、failed、expired 的结果映射。
3. 给前端增加单一 `workspace` 快照，减少 `hidden`、`dialog.open` 和 hash 的并行判断。
4. 给 goal、workflow 和 revision 冲突统一返回机器可读错误码，保留中文提示。
5. 为每台机器补充状态转换测试和恢复测试。

本轮没有迁移数据库状态值，没有更改已有 HTTP 响应结构，也没有批量替换业务代码中的历史中文状态。
