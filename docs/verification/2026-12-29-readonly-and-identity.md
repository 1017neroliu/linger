# 2026-12-29 本机确认、称呼和界面回归

## 运行条件

Chrome 访问临时 Uvicorn 进程，独立临时 SQLite、资料目录和合成文件。现有资料库、凭据、模型设置、授权配置没有写入。验证脚本 `tests/verification_browser.py` 在测试进程内将 Ollama HTTP 传输接到 llama-cpp-python 0.3.2，使用 Qwen2.5-0.5B-Instruct Q4_K_M 的 CPU 推理，温度为 0。没有预置回答，未验证用户日常使用的云端供应商。复现需在独立环境提供 `llama_cpp`、Chrome 与 GGUF，执行 `PYTHONPATH=. python tests/verification_browser.py /path/to/model.gguf /tmp/linger-proof`。

## 路径改述矩阵

下表的 `$T` 为临时目录 `/tmp/linger-check-64rzh1p1`。实际问题和返回全文见交付包 `paths.json`。批准的等待时限为 60 秒，范围限本次所列目标和操作。文件列表只保留定位信息，继续读取需再次批准。

| 输入 | 确认 | 实际结果摘要 |
|---|---|---|
| 能替我核实一下「$T/indigo-87」还在不在吗？ | 弹卡，批准 | 不存在 |
| 「$T/harbor/unopened.txt」这边有眉目么？ | 弹卡，批准 | 不存在 |
| 把「$T/harbor」这一层的文件列出来。 | 弹卡，批准 | 目录存在，列出 lantern.md |
| 劳驾读一读「$T/harbor/lantern.md」的正文。 | 再次弹卡，批准 | 文件存在，读出“中庭灯已点亮” |
| 按 Unix 的惯例，/var/log 用来存放哪类资料？ | 不弹 | 无工具模型解释系统日志 |
| 讲讲 /usr/bin 在 Linux 层次结构中的用途。 | 不弹 | 无工具模型解释可执行程序目录 |
| 「$T/harbor/lantern.md」这事你有什么想法？ | 弹卡，拒绝 | 未读目标，仅保留通用扩展名，模型解释 Markdown |

`tests/test_file_access.py` 监测合成目标的 `Path.stat`，检查可信目录、切换快速只读、重复请求、相对文件、工作根命令和拒绝回退。知识问题没有文件工具调用。`tests/phase0_browser.py` 的另 28 条只读改述见 `matrix.tsv`。自然语言分流根据目标之外的通用语义、操作要求和本机事实信号判断，仍可能误判。确认入口本身不依据措辞放行。离线模式无模型可回答知识问题。

## 称呼与能力

聊天确认修改为“青禾”。`model.json` 包含 UI 输入、会话号、实际 system 字段、发送给模型的规范化问题、原始输出及页面答案。称呼只通过 `UserProfile.address` 字段提供，规范化提问不包含答案。三次原始返回均为带引号的 `"青禾"`，界面显示青禾。首轮开发测试曾出现小模型混淆人称，调整为独立字段提取后复测通过。程序会对不匹配回答使用当前档案兜底并标记本机来源。损坏档案的测试确认显式报错且无模型调用。

| 操作 | 会话号 | 设置值 | 模型答出 | 截图 |
|---|---|---|---|---|
| 新建对话 | 2 | 青禾 | 青禾 | `address-new.png` |
| 刷新页面 | 2 | 青禾 | 青禾 | `address-reload.png` |
| 切回原对话 | 1 | 青禾 | 青禾 | `address-switch.png` |

能力清单在 `docs/file-access.md` 和 `core/file_access.py`。测试问题“你能列目录吗？”触发无工具请求，`model.json` 最后一条的 `raw` 和 `answer` 均与运行时清单完全一致。`capabilities.png` 展示结果。上级目录越界走明确拒绝。小模型的知识性正文出现过度概括，例如 `/usr/bin` 并不包含系统所有可执行程序，Markdown 也不要求用引号开头。本次知识题核验对象为路由、确认和是否调用本机工具。

## 界面与回归

- `approval.png` 展示只读目标、范围和时效。`rejected-empty.png` 对私有路径静态拒绝，发送后和失败后均断言输入为空。
- `before-close.png` 和 `closed.png` 对应文件解码错误、关闭和刷新。断言历史仅显示关闭痕迹，内部没有按钮。关闭状态保存在当前浏览器本地。`expired.png` 验证旧卡复制、查询等动作过期。
- `portrait-default.png`、`portrait-changed.png` 和 `avatars.json` 记录默认与切换后两轮比对。以顶栏图片为基准，核对伙伴栏主图、消息伪元素、悬浮球、侧栏、设置头像和当前缩略图。图片已解码。运行中姿态仍按状态变化。
- `health.png`、`meter.png` 记录索引暂停提示、预算明细。`tests/test_stage1.py` 使用合成密钥回归设置、历史、审计、流式掩码。`test_core_repair.py` 和 `test_phase1.py` 验证称呼同步、撤销、偏好版本和来源失效。
- 全量 `.venv/bin/python -m pytest -q --tb=short` 通过 394 项。之后调整知识与拒绝回退提示，专项两轮分别通过 85 项和 7 项，后者覆盖最后的回退调整。三次结果有重叠，见 `suite.log`、`final-suite.log` 和 `last-tests.log`。FastAPI 的 OpenTelemetry 弃用警告仍存在。
- Chrome 运行 `tests/verification_browser.py`、`tests/phase0_browser.py`、`tests/local_files_browser.py` 和 `tests/execution_browser.py`。涉及的六个 JS 文件通过 `node --check`。截图由 Playwright 保存，状态依据 DOM、图像来源和请求日志核验。
