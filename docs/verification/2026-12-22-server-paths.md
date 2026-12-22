# 对话内指定服务端路径

- `pi_bridge/paths.py` 解析当前提交的路径，检查目标类型、范围、权限和链接。`app.py` 在首次任务重新解析目标并核对项目编号，`pi_paths` 单独保存会话目标。旧备份没有新表时可恢复。`web/main.js` 在提交路径任务后展示当前会话目标，切换普通对话会移除临时选项。
- `pi_bridge/workspace.py` 按选定范围复制副本，`pi_bridge/project.ts` 禁用临时路径命令与单文件范围外的工具访问。`pi_bridge/__init__.py` 在审批前后核对目标，写回前再次验证范围和原文。预配置项目保留原功能。
- 在临时库中用 Chrome、真实 Pi CLI 和模拟模型访问预配置以外、含空格的目录。验证首次确认前无模型调用、单文件读取和审批写回、同级文件不进入请求、刷新后原范围不变、目录拒绝后无模型调用、再次批准后复制目录中两份普通文件、返回新对话后临时路径不在快捷列表。截图为 `file.png` 与 `directory.png`。
- 仅支持服务账号可访问的符合条件的本机文本。路径解析依赖表达方式，不能可靠判断一切自然语言。临时会话不授予其他项目或后台任务访问权。真实云端模型未调用。现有服务为本机单用户应用，不应将端口直接暴露到公网。

```sh
.venv/bin/python -m pytest -q
for t in paths_browser memory_browser execution_browser chat_layout_browser; do
  PYTHONPATH=. .venv/bin/python "tests/$t.py" /mnt/data/linger-server-paths
done
node --check web/main.js
ruff check pi_bridge tests/test_server_paths.py tests/paths_browser.py
git diff --check
```

全量测试 167 项通过，耗时 115.90 秒，1 条 OpenTelemetry 弃用警告。以上四组浏览器脚本及静态检查通过。部署前两次核对空闲并保存 `data/before-server-paths-20261222-141645.sqlite`，快照通过快速校验。重启服务后数据库、调度器、混合检索均正常。用未预配置的临时目录、带空格的中文 Markdown 文件验证正式服务解析接口，确认禁止的系统路径被拒绝。未提交正式模型任务。
