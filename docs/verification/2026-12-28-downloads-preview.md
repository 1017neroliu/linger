# 下载目录只读预览验证

服务账号对默认下载目录具备读取与进入权限。没有从近期历史中定位到用户原始失败输入，以下为独立复现。修复前，中文文件名紧跟“的内容”可能被合并成错误路径，目录加逗号可能被当作普通并列词，目录预览会跳过 Office 文件，大日志被源码副本的 512 KiB 上限阻止。一次性列目录后仅给文件名会退回工作区。

`pi_bridge/paths.py` 负责解析、明确路径审批和会话内最近列表。`pi_bridge/preview.py` 单独处理本机预览，保留真实路径、普通文件、链接、私有目录、文件名及内容检查。`storage.py` 在当前进程保存短期文件名集合，不新增数据库表。目录结果和预览仍作为路径会话记录保存。只读预览不会授权模型读取文件或允许回写。

- `.venv/bin/python -m pytest -q tests/test_downloads_preview.py tests/test_phase0.py tests/test_server_paths.py tests/test_core_repair.py` 通过 83 项，包括 HTTP 审批、拒绝、同会话文件选择、跨会话隔离、格式和大小限制，只有 OpenTelemetry 弃用警告。
- 隔离 Uvicorn 实例、Chrome 与临时资料库实测，按原问法列出服务账号的真实下载目录，再列出新建的临时子目录，按短文件名读取带空格中文 Markdown 样例，三步均通过。仅对测试文件读取正文，临时目录已自动清理。
