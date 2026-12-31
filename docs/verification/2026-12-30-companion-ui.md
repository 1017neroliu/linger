# 灵儿伙伴布局验证记录

本轮基线为上一轮精简之后、实施方案 C 之前的工作区。保留主题设置、原有伙伴素材、持久化会话和数据接口。对话标题使用现有会话标签，完整名称可由标题提示查看。默认日程布局调整输入顺序、伙伴栏、消息工具、动态和设置。旧布局与机甲、水墨的专属首页结构保留。

## Chrome 回归

使用隔离服务写入同一段徒步计划测试对话，刷新恢复会话后对比已有对话、新对话、动态、点子和设置。1440 × 900、1280 × 720、1024 × 768、768 × 900、390 × 844 各五组，修改前后共 50 张。当前会话不支持直接查看位图，采用 DOM 几何、可见文字计算对比度、控件命中与部分 OCR 核对，未完成人眼验收。未测试其他浏览器或真实手机键盘。

1280 × 720 历史列表可用高度从 86 增至 195 px，默认展开的形象宽度从 187 增至 230 px。示例回复工具从 84 降至 40 px，390 宽从 128 降至 40 px。首页输入框顶边从 385 移至 225 px。对照包 measurements.json 每条为名称、左边、顶边、宽、高和水平滚动宽差，含收起的伙伴栏。

通过 `PYTHONPATH=.:tests .venv313/bin/python tests/<name>_browser.py`，需要截图目录的脚本另传临时目录。共 11 个脚本，包括 features、chat_layout、portrait_mobile、ui_audit、ui_v2、feed、quick_actions、revision、theme_collection、phase5、markdown_copy。新增断言核对刷新恢复、快捷操作与日程的顺序、伙伴栏日程及焦点、五档视口中的工具和发送按钮。`node --check`、`ruff check tests/ui_audit_browser.py` 及 `git diff --check -- web` 通过。沿用临时目录的锁定依赖与同一份 frontend/today.ts，`npm run check:ui` 和 `npm run build` 通过。静态资源逐文件核对 127.0.0.1:8765 返回内容。未重启服务、部署或运行全量 Python 套件。
