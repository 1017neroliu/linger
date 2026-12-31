# 四款主题与刷新回归

新增日照书房、雾松夜航、藤花来信和鎏金剧院。在设置页直接点色板或使用原选择框，保留 `linger.theme` 和既有主题。新素材全部为本地 SVG。撤回时同步恢复 `web/index.html`、`web/themes.js` 和 `web/studio-layout.js`、`web/studio-layout.css`，未识别的保存值会回到晴空白。无数据库修改。

在项目根目录使用 `PYTHONPATH=. .venv313/bin/python tests/<脚本>`，均为临时资料库和本机 Chrome。

- `brand_refresh_browser.py` 在脚本延迟时检查八款图标。旧版本未识别 folio，显示 bloom，接入后全部通过。
- `theme_collection_browser.py` 检查四款色板与下拉框同步、原有草稿、资源引用及可见按钮。1360、768、390、320 像素宽均通过。附目录参数时输出桌面及手机截图。校验期间修正首页插画继承旧的垂直位移而裁掉上半部的问题。
- `quick_actions_browser.py` 八主题和四宽度下的原位开合、键盘和弹层动作通过。
- `ui_v2_browser.py` 最初选错审批详情，按标题定位后，八主题的首次和返回首页、审批拒绝、草稿恢复、导航固定、断网恢复及旧布局回退通过。
- 两个 JS 文件的 `node --check`、四个测试文件的 Ruff、SVG 解析与 `git diff --check` 通过。已核对运行中服务提供新版静态资源。未做人工逐图审阅和真机测试。
