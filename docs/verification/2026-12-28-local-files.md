# 可信目录与本机文件操作验证

- `.venv/bin/python -m pytest -q` 通过 325 项，用时 167.22 秒，有一条 OpenTelemetry 弃用警告。之后细化口语解析、无效编号和跨目录复核，重跑 `.venv/bin/python -m pytest -q tests/test_{local_files,downloads_preview,phase0,core_repair,server_paths,conversation}.py --tb=short` 通过 91 项。
- `PYTHONPATH=. .venv/bin/python tests/local_files_browser.py` 输出 `Local files UI OK`。在临时目录和隔离 Uvicorn 服务上用 Chrome 验证新增和撤销授权、刷新恢复、打开目录、勾选两份文件、对比、继续分析、按正文查找、窄屏显示，撤销后恢复读取审批。
- `node tests/workspace.cjs` 在 1440、820、390、320 像素下通过。`node --check` 检查 `web/main.js`、`web/workspace.js`、`web/local-files.js`，`git diff --check` 通过。
- 文件检索和离线对比均以合成数据实测。模型部分采用模拟响应，验证只分享所选资料、无工具权限、审批拒绝、授权撤销及文件变化后不发送。未将真实下载目录设为可信目录，未发送用户文件给外部服务。
