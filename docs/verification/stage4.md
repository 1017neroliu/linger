# 第四阶段验收记录

2026-12-15，Linux、Python 3.10、Chrome。启动、授权和迁移命令见 [README](../../README.md)。本次没有发送真实外部消息，没有调用收费模型。真实账号联调仍待所有者验收。

| 方案书验收项 | 状态与证据 | 本人复测方式 |
|---|---|---|
| 1. 两渠道共享会话及配对 | 部分。模拟 Telegram 和 Slack HTTP 返回及模型响应，验证两边使用同一条记忆、前一问答进入下一次上下文，未配对内容丢弃，重复同步去重，收发代码路径通过。真实服务待验。 | 用两个本人账号分别配对，在第一处问偏好并同步拟稿，再在第二处追问上句。用其他账号发送普通消息，查看本地拦截计数。 |
| 2. 多步任务沉淀技能 | 本地通过。Chrome 实测多步回答提取、确认入口、触发和停用。后端验证修订冲突、编辑和停用。真实模型套用质量待验。 | 在列出多步方法的回答下点击保存步骤，编辑后确认，再发含触发词的消息。停用后复测。 |
| 3. 邮件检索及发送确认 | 部分。模拟 OAuth、Gmail、日历及云盘返回。验证回调状态与重复使用、只读权限、拒绝、重复确认、重连后失效及正文绑定。未实际登录或发送。 | 使用桌面应用客户端先只授权检索，查看结果。另行授权发送，预览后先取消。仅在本人明确同意时向自有地址发送并核对。 |
| 4. 安全审计 | 通过预置样例。权限过宽、明文凭据及非 HTTPS 配置有修复提示，输出不含样例凭据。正式目录检查未发现已知风险。 | 执行 `.venv/bin/python maintenance.py audit`。仅检查本项目数据目录、指定配置和常见凭据格式，普通文本读取前 1 MiB，不覆盖所有敏感内容。 |
| 5. 加密备份恢复 | 临时目录通过。包含和排除托管密钥两种模式均验证记忆、工作区、会话、消息和任务。拒绝错误口令、损坏数据和已有目录。另以 CLI 跑通迁移、导出、导入、审计。 | 按 README 操作，使用新目录检查恢复数据、密钥选项和任务计划。 |

## 回归及安全专项

- `.venv/bin/python -m pytest -q --tb=short` 共 37 项通过，含前三阶段 31 项。仅有 FastAPI 间接依赖 `opentelemetry._logs` 弃用警告。`ruff check *.py tests/*.py` 与 `.venv/bin/pip check` 通过。
- `node tests/browser.cjs` 返回 `browser OK`。修正保存预算时旧请求覆盖新页签的竞态后重新通过。含窄屏技能、私聊配对码、本地检查和 Google 权限默认未选。正式服务只读确认四个页签及安全检查。
- `PYTHONPATH=. .venv/bin/python tests/clock.py` 在本阶段开发期间通过。一次提醒在 120.67 秒送达，分钟计划触发两次，随后取消。
- `tests/test_stage4.py` 覆盖技能提示注入后模型尝试工具调用被拒绝、私聊指令禁止写入、授权信息不出现在状态及操作记录、发送确认不可重放。私聊拟稿和匹配技能的模型轮次不开放工具。邮件检索结果只作文本展示。

## 升级与回滚

停止服务并确认没有运行中任务后执行 `maintenance.py migrate`。正式库备份为 `data/before-stage4.sqlite`，SQLite 完整性检查通过，升级前 21 张表逐行相同，新增 `skills`、`integrations`、`peers`、`inbox`、`cursors`。未改主密钥或记忆文件。回滚时停服，先另存当前完整数据目录及程序。使用升级前的程序副本，在独立回滚目录放入原 `vault.key`、`memory/`、`workspace/` 及更名为 `linger.sqlite` 的升级前数据库副本，通过 `LINGER_DATA` 指向此目录启动。旧库不包含升级后新增记录。未在正式库执行回滚。

## 范围与文件

- 新增 `stage4.py`、`integrations.py`、`skills.py`、`maintenance.py`、`web/extensions.js`、`tests/test_stage4.py` 及本文。
- 修改 `app.py`、`storage.py`、`agent.py`、`web/index.html`、`web/markdown.js`、`web/studio.js`、`web/style.css`、`tests/browser.cjs`、`.gitignore`、`README.md`、`TODO.md`。不增加依赖。
- 仅本人私聊手动同步，未配对者不会收到自动消息。无持续监听、第三方技能脚本、公开市场或设备接入。日历和网盘仅检索。权限、数据量及已知限制见 README 和 TODO。

## 技能长回复超时修复

会话记录显示命中技能后整 180 秒触发前台时限。调整 `agent.py`、`jobs.py` 和 `stage4.py` 共用 900 秒模型总时限，保留 75 秒模型读取超时和 60 秒工具授权期限。`web/main.js`、`web/style.css` 显示等待时间、正文进度、未完成标记和原问题回填。旧超时记录未保存的正文无法补回。

`.venv/bin/python -m pytest -q --tb=short` 38 项通过。`tests/test_stage4.py` 用短时限模拟技能流式响应中断，核对历史保存及上下文隔离。`node tests/browser.cjs` 通过，模拟中断验证回填无自动发送。`ruff check *.py tests/*.py` 通过。正式服务重启后以 375 px Chrome 在旧会话验证回填，未发 POST，未重跑真实模型。
