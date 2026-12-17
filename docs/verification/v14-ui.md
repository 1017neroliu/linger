# Linger v14 视觉与交互检查

本轮仅改前端显示与验证脚本。没有改接口、数据库、用户设置、提示词、服务选择、任务流程或授权条件。通过只读 GET 核对本机 8765 的 10 份前端文件与工作区逐字节相同。未重启服务。

## 设计 token

|用途|极客简约|中式清雅|暗黑机甲|
|---|---|---|---|
|背景 `--paper`|`#171819`|`#fcfbf7`|`#080e17`|
|面板 `--panel`|`#202223`|`#ffffff`|`#101a28`|
|正文 `--ink`|`#eff1ef`|`#203d36`|`#e5f0fc`|
|次要 `--muted`|`#abb2b0`|`#485f57`|`#b2c5da`|
|强调 `--accent`|`#a9ddbe`|`#236153`|`#64deff`|
|危险 `--danger`|`#f59b94`|`#9b3029`|`#f59b94`|
|边线 `--edge`|`#353839`|`#d7e1db`|`#293b50`|

|用途|共享值|
|---|---|
|`--s1` 至 `--s6`|4、8、12、16、20、24px|
|`--compact`、`--round`、`--card-radius`、`--pill`|8、12、16、999px|
|`--label`、`--body`、`--heading`|13、15、20px，消息输入 16px|
|`--regular`、`--medium`、`--strong`|400、500、600|
|`--icon-sm`、`--icon-md`、`--icon-lg`|16、18、20px，24 单位画布，1.75 线宽，currentColor，圆端点与圆连接|
|`--hit`、`--speed`|40px，150ms，系统减少动态效果及应用静止模式关闭过渡和动画|
|`--elevation`|0 8px 28px，黑色 14%|

以上是共享基础值。保留主题的品牌图、人物、专属背景和历史形象素材，部分局部样式有独立尺寸及颜色。自绘控件保留原生表单语义，下拉展开后的选项面板由浏览器提供。

## 界面与测量

- 对话区调整消息间距、气泡、头像间距、回复操作、输入区焦点和圆形发送按钮。390px 下输入框外高从 134px 降至 125px，发送从 36px 增至 40px，三个辅助按钮从 32px 增至 40px。补测 320px 时发现旧卡片样式导致发送换行，移除冲突后可用宽度为 278px，四个按钮同排。
- 伙伴栏保留主图与今日内容同滚、重开归顶、姿态和悬浮球拖动。390px 滚动 112px 后主图下沿 234.41px，日期上沿 351.84px，提醒下沿 456.47px。
- 设置分组使用连续圆角列表。动态区强化未读层级，保留通知节奏和任务入口。统一导航、会话操作、确认弹窗、复选框、单选框、滑杆、选择框、空状态和滚动条。加载使用呼吸点和脉冲描边。
- `before/` 与 `visual/` 使用同一临时对话和通知数据。`comparison/` 按左前右后拼接。桌面为 1440×900，手机为 Chrome 390×844 视口。
- 三个主题共 24 组页面，`visual/layout.json` 受测容器无横向溢出，`visual/audit.json` 未检出小于 40×40 的受测按钮。976 条文字测量记录含跨页重复项，按浏览器计算文字色和祖先背景色合成计算，最低 6.027∶1。未覆盖所有业务状态、渐变每一像素、用户提供的背景、图像内文字及系统弹出菜单，不能代替全站 WCAG 认证。
- `visual/samples.json` 使用固定种子 141017 随机选取 10 种图标按钮，另补发送、播放、停止，Chrome 5 倍渲染。`visual/centers.json` 用图标区域内各像素相对底色的 RGB 差值绝对值之和作权重，计算相对 SVG 中心的横纵偏差，单位 CSS px，右、下为正。发送 (0, −0.19)，停止 (0, −0.21)，播放 (+0.08, 0)。像素重心仅辅助判断光学居中。拼图截取长按钮左侧，完整按钮见 `visual/icon-*.png`。
- 发送、定制形象、快捷指令、点子、产物四态共 20 张，前三态通过 Chrome DevTools 强制 hover、active、focus-visible，禁用态在临时页面设置 disabled。停止生成截图调用页面的 busy 显示函数。减少动态效果检查未发现受测控件仍有动画或非零过渡。开发抽样与正式盲测分开。

## 回归

在项目根目录运行下列命令。测试均通过，Python 75 项通过，仅有既有 OpenTelemetry 弃用警告。使用独立临时资料库与合成配置，未对真实配置执行任何操作。

```bash
.venv/bin/python -m pytest -q
node tests/browser.cjs
node tests/workspace.cjs
node tests/portrait.cjs
for suite in visual portrait_mobile images revision muse feed; do
  PYTHONPATH=. .venv/bin/python tests/${suite}_browser.py reports/v14/${suite}
done
```

- `images/` 真实本地 PNG 单图和六图上传，14 个同步节点通过。模拟 Cloudflare 11 次绘图，含候选、两轮参考修改及五张姿态，核对重试、页签往返保留选中候选、应用与预览。
- `muse/calls.json` 模拟 Meta 两次文生图、七次编辑，包含一轮参考修改和五张姿态。未验证真实服务资格、图像质量和费用。
- `revision/checks.json` 清除配置取消写请求 0，合成密钥取消指纹不变，确认后删除。关系移除、设置持久化、导航与危险确认在隔离环境验证。`portrait_mobile/` 10 处受测容器无横向溢出。
- `feed/` 验证动态、点子、任务、归档和手机界面。未在实体 iPhone 或 Mac Safari 验证。正式盲测由验收方指定。

## 本轮文件

|文件|改动|
|---|---|
|`web/workspace.css`|token、主题、控件、布局、焦点和动效|
|`web/index.html`、`web/workspace.js`|移除旧字符图标占位、统一线性路径和图标文字渲染|
|`web/main.js`、`web/feed.js`|空状态与加载标记|
|`web/markdown.js`、`web/companion.js`、`web/local-voice.js`|回复操作及语音状态变化时同步图标和文字，原播放与录音逻辑保持不变|
|`web/portrait.js`、`web/chat-look.js`|伙伴状态 SVG 使用共享描边，生图提交按钮增加稳定宽度样式类|
|`tests/visual_browser.py`、`docs/verification/v14-ui.md`|隔离截图、尺寸、对比度与四态检查及报告|
