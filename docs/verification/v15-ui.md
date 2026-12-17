# Linger v15 界面与交互检查

本轮在 v9–v14 已验收能力之上完成三项用户要求的界面改造，只改前端显示与交互入口、样式和测试导航路径，没有改接口、数据库结构、提示词、真实配置、服务选择、任务流程或授权条件。

## 一、本轮三项改动

### 1. 左侧导航「新对话」置顶

- `web/index.html` 将 `<button id="new">新对话</button>` 移到 `.brand` 之后、`.destinations` 主导航（动态 / 点子 / 产物 / 对话）之前，符合「品牌下方、主导航之前」的层级。
- 实测 1440px：`.brand` y=24 h=56，`#new` y=80 h=44 w=213，`.destinations` y=124 起，无溢出；三主题与 390/320px 布局均通过。
- 按钮保留原 ID、图标与主按钮语义，原点击逻辑不变。

### 2. 设置由平铺改为二级分类菜单

- 一级页 `#settingsIndex` 由三部分构成：
  - 顶部 `.themePicker`，保留 `#theme` 在一级页可见（兼容旧行为与测试）；
  - `.settingsGroups` 6 个 `button.settingsGroup[data-settings-group][data-icon]`，每个含 20px 线性图标（accent）、加粗标题和一行灰色说明、末尾 fold 图标；
  - 6 个 `<section class="settingsGroupPanel" data-panel="...">`，含 `<h3>`、`button.settingsBack`（返回「全部设置」）与原有设置按钮。
- 分类映射（`web/workspace.js` 的 `settingsGroups`）：

| 分类 `data-settings-group` | 标题 | 包含原设置页 |
|---|---|---|
| `appearance` | 外观与伙伴 | `settings/profile`、`settings/poses` |
| `models` | 模型与密钥 | `settings/models`、`settings/technical`、`settings/budget`、`settings/images` |
| `connections` | 扩展与连接 | `settings/extensions`、`settings/tools`、`settings/channels`、`settings/google` |
| `memory` | 记忆 | `settings/search`、`settings/memory`、`settings/organize` |
| `data` | 数据与安全 | `settings/history`、`settings/migration`、`settings/backup` |
| `automation` | 自动化与运行 | `settings/schedule`、`settings/watch`、`settings/review` |

- 原 15 个设置按钮 ID 全部保留；隐藏面板中的按钮仍可被程序化 `.click()`，既有功能和测试断言未删减。
- 交互细节：
  - 点击分类：就地切换（URL 仍为 `#settings` / `settings/*`，不新增路由），写入 `#settingsIndex.dataset.group`，隐藏 `.settingsGroups`、仅显示对应面板，`dialog.scrollTop = 0`；
  - 仅用户点击分类时聚焦（`showSettingsGroup(group, focus=true)` 聚焦 `.settingsBack` 或首个分类），`prepare` 调用不抢焦点；
  - 点击 `.settingsBack` 返回分类列表并聚焦上次分类；
  - `#up` 从子页返回设置时自动恢复对应分类（如从 `settings/models` 返回停在 `models`，从 extensions 返回到 `connections`）；
  - `showSettingsGroup` 已导出到 `workspace`，修复了调试中出现的 `PAGEERROR: showSettingsGroup is not defined`；`.settingsBack` 图标注入修复了空 `<span>` 追加 bug；返回按钮清除通用按钮边线与底色，实测透明背景、accent 文字、80×40 热区。

### 3. 点子页参考 muse.ai 重做为紧凑列表

- 抽屉宽度 `min(100vw, 600px)`；`.allIdeas` 为纵向列表，无卡片边框与圆角，项间细分隔线。
- 每项结构：「40×40 圆角图标容器（wash 底 + accent 线性图标）+ 灰色小标签（topic）+ 17px/600 加粗标题 + 14px 灰色简短说明」。
- 图标在 6 个 Lucide 风格线性符号（compass / calendar / book / route / mail / leaf）中按内容稳定哈希选择，同一内容刷新保持稳定；图标以绝对定位追加在 `.idea` 末尾，不改变既有 DOM 先序（`.idea > small:first-child` 等选择器保持有效）。
- 保留全部现有功能与按钮文案：开始、稍后再说、不感兴趣、换一批、为什么推荐（`details` 展开）；按钮 40px 热区、可换行、primary 使用 accent 实底。
- 保留 `.allIdeas .idea` 类名与原按钮文本，`tests/feed_browser.py` 无需改写断言。

## 二、视觉与审计证据

目录：`reports/v15/visual/`（临时资料库 + 合成数据，三主题 geek / ink / armor，1440×900 与 390×844，另 320×844 补充）。

- `audit.json`：28 组页面审计，**无小于 40×40 的受测按钮（0 项）**，文字对比度最低值 **≥ 4.5（0 项低于 4.5）**。
- `layout.json`：受测容器横向溢出 **0 项**。
- `1440-settings.png`、`390-settings.png`、`1440-ink-settings.png`、`1440-armor-settings.png`：一级设置分类页；`1440-settings-models.png`、`390-settings-models.png`：二级分类页。
- `ideas-1440.png`、`ideas-390.png`、`ideas-320.png`、`ideas-ink.png`、`ideas-armor.png`：点子紧凑列表；`ideas-layout.json` 记录抽屉、图标、标题、说明与按钮尺寸，三宽度 `drawerOverflow=0`、`docOverflow=0`，图标 40×40（移动端 38×38 在 52px 左边距内），图标名按内容哈希稳定映射至 compass/calendar/book/route/mail/leaf 之一（本轮种子抽样为三个不同图标）。
- `visual_browser.py` 已新增长期覆盖：点击 `[data-settings-group="models"]` 截图二级页并点 `.settingsBack` 返回，进入 `#ideas` 并对列表做截图与审计（小热区 / 对比度 / 溢出断言）。
- 改造前基线参考：v14 的 `reports/v14/visual/1440-settings.png`（旧 15 项平铺设置页）、`reports/v14/feed/08-inbox.png`（旧点子卡片样式）；对照说明见 `reports/v15/visual/compare.md`。
- `14-level1.png`、`14-level2.png`：设置一级分类页与「模型与密钥」二级页定点截图；`state-ideaStart-{hover,active,focus,disabled}.png`：点子「开始」按钮四态 3 倍渲染。

### 本轮发现并修复的样式覆盖问题

- 通用规则 `button:not(.primary, :disabled, #close, .entryTitle)` 会给设置页内按钮铺 `--subtle` 底色与边框，导致分类卡与返回按钮被二次上色；已从该选择器排除 `.settingsGroup, .settingsBack`，并删除后段重复的 `#settingsIndex button` 规则，改为 `:not(.settingsBack)` 限定，实测返回按钮背景 `rgba(0,0,0,0)`、文字 accent。
- 点子「开始」按钮在 `#today` / 伙伴栏等处的通用规则下宽度曾被压到 36px（`1440-rail` 审计报出 `primary 36.02×40`）；已对 `#inboxView` 上下文内的 `.ideaActions button` 统一 `min-width: var(--hit)`，重新审计 0 项小热区。

## 三、回归结果

项目根目录执行，均使用独立临时资料库与合成配置，未触碰真实用户资料与 8765 真实服务：

```bash
.venv/bin/python -m pytest -q                       # 75 passed, 1 warning（既有 OpenTelemetry 弃用警告）
node tests/workspace.cjs                             # 1440 OK / 820 OK / 390 OK / 320 OK
node tests/browser.cjs                               # browser OK
PYTHONPATH=. .venv/bin/python tests/acceptance_browser.py   # acceptance browser OK
PYTHONPATH=. .venv/bin/python tests/visual_browser.py reports/v15/visual   # exit 0
PYTHONPATH=. .venv/bin/python tests/feed_browser.py reports/v15/feed       # exit 0
PYTHONPATH=. .venv/bin/python tests/revision_browser.py reports/v15/revision  # revision browser OK
```

测试适配说明：设置二级菜单使子页面按钮默认隐藏，`tests/workspace.cjs`、`tests/browser.cjs`、`tests/acceptance_browser.py` 在点击子项前先点击对应 `[data-settings-group]`；功能断言全部保留，并新增 6 个分类数量、`#up` 返回分类恢复、`.settingsBack` 返回、320px 滚动恢复（临时缩小视口至 320×420 验证）等断言。

## 四、边界说明

- 当前环境无法直接读取图片像素画面，Muse 参考图仅通过 OCR 获取文字与布局线索；精确颜色、圆角、间距为保守判断，可能与该站存在细节差异。
- 未在实体 iPhone 或 Mac Safari 验证，仅在 Chrome 桌面 1440/820、手机 390/320 视口验证。
- 视觉审计覆盖受测页面与控件，不覆盖全部业务状态、渐变每一像素、图像内文字与系统原生弹出菜单，不构成全站 WCAG 认证。
- 未触碰 Muse / Cloudflare / 模型密钥等真实配置，未发送任何真实计费请求；Muse 免费网页权益与 API 授权仍为两件事，是否实现手动网页辅助工作流或申请 API Key 待用户确认。
- 未提交 Git；`web/workspace.js`、`web/workspace.css`、`web/feed.js` 此前即为未跟踪文件，本轮保留其状态。

## 五、本轮改动文件

| 文件 | 改动 |
|---|---|
| `web/index.html` | `#new` 移到品牌与主导航之间；`#settingsIndex` 改为主题选择 + 6 分类菜单 + 6 隐藏面板结构，保留全部原按钮 ID |
| `web/workspace.js` | 设置分类映射、`showSettingsGroup`（已导出）、`prepare`/`#up` 分类恢复、图标注入修复、新增 back/appearance/models/connections/memory/data/automation/compass/calendar/book/route/mail/leaf 图标 |
| `web/workspace.css` | 设置二级菜单样式；清理与通用按钮规则的冲突；点子页紧凑列表 Muse 风格与移动端适配；`.ideaActions` 按钮最小 40px 宽 |
| `web/feed.js` | `ideaGlyphFor` 稳定选图标；`.allIdeas` 下追加 `.ideaGlyph` 图标容器 |
| `tests/workspace.cjs` | 适配分类点击、`#up` 恢复、`.settingsBack`、320px 滚动恢复断言 |
| `tests/browser.cjs`、`tests/acceptance_browser.py` | 子设置页点击前先进入对应分类 |
| `tests/visual_browser.py` | 新增二级设置页与点子页截图及审计断言，种子数据补充合成点子 |
| `reports/v15/` | 截图、审计 JSON、feed/revision 证据 |
