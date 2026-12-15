# 灵儿阶段一验收记录 · 2026-12-15

开发自测完成，真实模型联调和所有者验收待完成。按 [README](../../README.md) 启动并复现。

| 方案书验收项 | 状态 | 验证结果与复现 |
|---|---|---|
| 1 跨会话偏好 | 部分 | Chrome 中 `/记住 推荐餐厅先报价格` 批准后，新对话 `/记忆` 包含偏好。真实模型主动引用待验。 |
| 2 工作区文件 | 已做 | Chrome 创建、覆盖 `demo.md`，拒绝第三次、停止第四次后仍为第二版。工具过程和审计可见。 |
| 3 命令限制 | 已做 | 非白名单指令被拒。测试覆盖路径越界、链接、审批超时、错误令牌和等待期间文件变化。 |
| 4 密钥保护 | 已做，限配置密钥 | 合成密钥在配置响应仅显示指纹，输入框重开为空。检查 SQLite 及审计、模型正文、分片输出，聊天提交已保存密钥被拒绝。 |
| 5 压缩后追问 | 部分 | pytest 写入早期决定和 16000 字符历史，检查压缩事件与 `/摘要` 保留决定和待办。真实模型问答待验。 |
| 6 服务断开与恢复 | 部分 | 本机 Ollama 未启动时实测提示连接失败。两个服务均用 MockTransport 验证 503 重试、错误展示、恢复、SSE 工具参数拼接及结果回传。未连接真实模型成功生成。 |
| 7 重启持久化 | 已做 | 临时目录以 `PORT=18766` 启动，保存 USER.md、发送 `/时间`，结束进程并以同一目录重启，核对 `/api/home`、`/api/history/1` 内容均在。 |

## 执行证据

- `.venv/bin/python -m pytest -q` 通过 9 项，FastAPI 间接依赖 `opentelemetry._logs` 出现 1 条弃用警告。
- `node tests/browser.cjs` 输出 `browser OK`，覆盖桌面交互、刷新、手机宽度 375 px 菜单及横向溢出检查。未做人工视觉验收。
- `ruff check *.py tests/*.py` 通过。真实网络直接调用 `tools.webpage` 抓取 `https://example.com/` 成功，Bing 中文站检索 `python` 返回 5 条结果。未验证所有网站。
- 安全专项覆盖文件提示注入后再次调用工具被拒绝、密钥脱敏、路径与命令权限、伪造确认和超时。无法据此保证所有模型都会识别恶意文本。

## 文件清单

`app.py` 提供 HTTP 接口和流，`agent.py` 负责模型与运行循环，`storage.py` 管理 SQLite、保险库和记忆，`tools.py` 限制工具操作。`web/index.html`、`web/main.js`、`web/style.css` 提供界面。`run.sh`、`requirements.txt`、`.gitignore` 管理启动与本地环境。`tests/test_stage1.py`、`tests/browser.cjs` 为回归测试。`README.md`、`TODO.md` 与本文件记录交付。保留原方案书。

## 模型连接修复

原版本忽略系统代理，实测直连官方接口 ConnectTimeout，启用代理后无密钥请求得到 HTTP 401。修复后用临时库、虚构密钥执行 `Run.start`，得到 HTTP 401 和密钥与服务地址匹配提示。没有用真实密钥发送测试请求。`.venv/bin/python -m pytest -q` 通过 10 项，`node tests/browser.cjs` 和 `ruff check *.py tests/*.py` 通过。

启动时自动为旧库 `config` 表添加 `base_url` 列，默认沿用官方 `/v1`，不改已有模型或密钥。若需回退，在停服并备份私有数据目录后，先在新版设置中删除第三方密钥，确认没有第三方密钥留存，再用 SQLite 3.35+ 执行 `ALTER TABLE config DROP COLUMN base_url;` 并恢复旧版代码。旧版固定使用官方接口。
