# 第五阶段验收记录

2026-12-15 · Linux、Python 3.10、Chrome。操作命令见 [README](../../README.md)。

## 验收结果

| 范围 | 验证及复测方式 | 结论和限制 |
|---|---|---|
| 长文恢复 | `PYTHONPATH=. .venv/bin/python tests/stream_browser.py` 使用模拟模型和真实 Chrome。375 px 视口收到首段后刷新，打开头像面板选择断点，确认续写，检查原问题和拼接后的正文各仅一条。`tests/test_stage5.py` 另测前后台跨服务重启、持续流超过缩短的空闲期限、重复续写拒绝。 | 通过。续写是新请求，无法重建模型内部状态，可能重复或不连贯。无真实模型费用。 |
| 服务与日志 | 独立临时目录、18769 端口的 systemd 测试进程异常终止后，PID 1528652 变为 1528689，重启计数 1，健康接口的数据库与调度器均正常，测试服务已停。临时目录降低日志阈值验证轮转。 | 通过单次异常恢复。未部署开机自启，无多日运行数据。健康页检查本机组件，不代表上游模型可用。 |
| 个性化及动画 | `node tests/browser.cjs` 检查真实对话事件和模拟中断事件触发启动、思考、工作、确认、提醒、出错、完成及回到空闲。修改名字、上传头像、关闭动画、刷新检查持久化。原有记忆和聊天继续可读。 | 核心状态通过。复测休息状态时静置两分钟。采用已有流式接口和浏览器事件，未新增 WebSocket。上传与手动切换已做，未接图像生成或节日自动切换。 |
| 语音及移动端 | 在输入框点语音输入，允许后检查文字并手动发送。回复下方点朗读、停止朗读。快捷指令已用 Chrome 验证只填入。正式页面 375 和 1280 px 的形象与健康面板无水平溢出。 | Web Speech API 已接入。未使用真实麦克风或扬声器，实际识别及合成质量待验。 |
| 发布评估 | `./release.sh` 输出 `reports/20261215-154726.log` 和同名 JUnit XML。42 项 pytest、pip check、Ruff、两组 Chrome 测试通过。仅 FastAPI 间接依赖的弃用警告。另跑 `PYTHONPATH=. .venv/bin/python tests/clock.py`，120.69 秒送达一次，分钟任务触发两次并取消。 | `./release.sh --start` 在检查通过后启动。手动 `./run.sh` 仍可直接运行，未设置远端 CI。 |

安全回归覆盖不可信外部内容、流式凭据脱敏、越权工具和确认失效。续写限定当前会话最新的未完成对话，检查编号与字符数，禁用工具；一次性后台任务沿用原来的目标配置和产物版本检查。正文落盘有约半秒的节流窗口。当前服务重启不自动重发中断的请求。

## 迁移和回滚

正式迁移前确认无运行中任务，停止旧服务并运行 `.venv/bin/python maintenance.py migrate`。备份 `data/before-stage5.sqlite`，原 26 张表逐行一致，仅增加 `job_parts`。SQLite 完整性检查通过。`./service.sh` 已启动当前用户的 `linger.service`，配置 `Restart=on-failure`。正式健康检查通过，无历史部分正文，未向正式应用发起写入请求。旧记录中未落盘的回复无法恢复。

回滚时执行 `systemctl --user stop linger.service`，先保存现有程序和整个数据目录。在独立目录用原主密钥、原记忆和工作区副本配合升级前的数据库备份（副本改名为 `linger.sqlite`），以第四阶段程序通过 `LINGER_DATA` 指向该目录启动。旧库不含升级后录入的数据。未在正式环境执行回滚。

## 变更文件

- 断点与服务端：`continuity.py`、`runtime.py`、`identity.py`、`agent.py`、`storage.py`、`app.py`、`stage2.py`、`stage4.py`、`jobs.py`、`maintenance.py`。
- 页面：`web/index.html`、`web/main.js`、`web/companion.js`、`web/work.js`、`web/markdown.js`、`web/style.css`。
- 验证与运维：`service.sh`、`release.sh`、`tests/test_stage5.py`、`tests/stream_browser.py`、`tests/browser.cjs`、`.gitignore`、`README.md`、`TODO.md` 及本文。

## 深色机甲界面

`web/index.html`、`web/style.css`、`web/main.js`、`web/companion.js` 改为深色机甲主题。`web/mark.svg`、`web/scope.svg`、`web/unit.svg` 为本地原创矢量图。默认机甲显示在首页及助手标识，现有自定义头像优先，选择「默认机甲」并保存即可切换。保留关闭动画、系统减弱动效与个性化称呼。

Chrome 使用示例会话检查 1440×900、1280×720、1024×768、390×844、375×667、320×568 的首页，正文区无横向溢出。正式服务只读打开工作台、产物、形象、扩展、任务、工具、检索、记忆、审计和设置，确认十个面板的深色背景、宽度以及本地图标和头像加载，无页面脚本错误，未发 POST。截图仅使用临时数据。

## 对话称呼及问候

`identity.py` 明确助手名字、用户称呼和语气的含义，默认简体中文。设置称呼后，常见独立问候由本机响应，日常招呼避免重复最近两条，正式语气使用简洁问候。未设置称呼的在线对话、带任务的招呼和明确语言要求仍由模型处理。`agent.py` 保留断点续写与离线指令优先。`tests/test_stage5.py` 验证称呼、修改后立即生效、正式语气及问题分流。用正式人格文件仅在本地调用问候函数，未写入聊天或发送模型请求。

## 自然交流与跨会话跟进（替代上一节问候规则）

`identity.py` 和 `agent.py` 取消在线固定选句，称呼按语境可省略，独立问候禁用工具。`followup.py` 本地选择带时间和进展线索的兴趣话题，尊重检索排除和话题冷却。`weekend.py`、`stage3.py`、`studio.py` 增加单次查询及用户授权的周末巡检。`web/companion.js`、`web/main.js`、`web/studio.js`、`web/watch.js` 增加开关、查询和订阅入口。

`./release.sh` 报告 `reports/20261215-161259.log`。48 项 pytest、依赖检查、Ruff、`browser OK`、`stream resume OK` 均通过。`tests/test_stage5.py`、`tests/test_followup.py`、`tests/stream_browser.py` 使用临时数据、模拟模型和模拟天气及活动验证问候上下文、取消和排除、日期过滤、重复提醒抑制、单次查询和订阅。正式服务重启后只读验证开关、城市及默认时间，未在正式环境开启订阅、请求模型或查询天气活动。未验证真实模型自然度及外部服务实时可用性。

## 三套界面主题

`web/themes.js` 在样式加载前恢复浏览器本地偏好，`web/style.css` 共享布局，`web/armor.css` 保留机甲样式，`web/themes.css` 提供极客简约和中式清雅。新增 `terminal.svg`、`pixel.svg`、`landscape.svg` 和 `seal.svg`。`web/index.html` 顶部选择器即时切换，`web/companion.js` 保留自定义头像。

`reports/20261215-161933.log` 记录 48 项 pytest、依赖检查、Ruff、Chrome 和断点续写通过。扩充 `tests/browser.cjs` 后重新运行通过，覆盖默认主题、切换时保留草稿、刷新、320 px 宽度与头像。临时 Chrome 另测三套主题的 1440、1280、1024、390、375、320 px 首页布局。正式服务只读打开三套主题工作台，未发送 POST。预览截图来自临时示例数据。

## 本地形象组装与动态伙伴栏（2026-12-15）

`./release.sh` 生成 `reports/20261215-164414.log` 和同名 XML。50 项 pytest、`pip check`、Ruff、`browser OK`、`portrait OK`、`stream resume OK`，退出码 0。FastAPI 间接依赖仍有一项 `opentelemetry._logs` 弃用警告。新增 Chrome 脚本使用临时 `LINGER_DATA` 和端口 18777，启动脚本与其他测试一样仅监听回环地址。

| 检查项 | 操作及结果 |
| --- | --- |
| 引导与跳过 | 临时空目录首次进入出现三种预设及自由描述，跳过后刷新不再显示。从顶部头像点「用描述定制形象」可再次进入。已设置头像的正式实例不自动弹出。 |
| 预览与确认 | 选择 Q 版仙侠，输入「大眼睛、白皮肤、仙气斗篷、粉蓝发饰」。预览前后服务端头像未变。确认后检查部件、消息头像和球的 PNG。输入「眼睛再大一点」「换冬日斗篷」，确认并回退，原会话回复数量不变。 |
| 实时状态 | 临时服务执行 `/时间`，校验 WebSocket 事件顺序和内容仅含状态及类别。`/记住 偏好：测试用` 的审批在两个页面同步，拒绝跨源连接。后台提醒真实调度送达后显示角标，点击展开可见提醒。假模型流式回复期间球进入 typing，原断点续写通过。 |
| 动作 | 真实 Chrome 检查呼吸、眨眼、视线、伸懒腰、飘动和落雪的 CSS 动画。逐状态注入测试检查手臂、耳机、键盘、汗滴、探头、比心的透明度或变换。语音输入以模拟识别器触发，未接真实麦克风。演示视频是临时角色按状态依次触发的浏览器录屏，不能作为外部模型或语音服务验证。 |
| 收起与偏好 | 右栏收起，拖球到左侧松手，刷新位置保留。320、390 px 检查球在输入框上方。模拟系统减弱动效、应用内减弱动效和总开关关闭时动画数量为零，静态操作仍可用。测试背景色、上传背景和关闭粒子。 |
| 导出与迁移 | Chrome 下载 PNG 和部件 JSON，按内容比对。临时加密备份导入新目录，校验部件、头像、上一版、减动效和背景引用。旧页面过期头像操作返回 409。 |

正式服务升级前两次确认无活跃会话与任务，使用 SQLite backup 及文件副本保存在 `data/before-portrait-20261215/`。目录包括数据库、记忆与形象文件，不含主密钥。无表结构改动。重启用户级 `linger.service` 后本机健康检查正常。Chrome 只读验证展开收起、现有形象和定制入口，收到 WebSocket 帧，0 次 POST、0 个页面异常。27 张业务表逐行比对一致，已有记忆与头像文件逐字节一致。回滚应用时可恢复此次变更前的程序文件并重启，无须替换数据库。避免直接覆盖升级后产生的用户数据。

变更范围包括 `identity.py`、`presence.py`、`app.py`、`agent.py`、`jobs.py`、`stage4.py`、`requirements.txt`、`web/index.html`、`web/main.js`、`web/companion.js`、`web/themes.js`、`web/work.js`、`web/costumes.js`、`web/portrait.js`、`web/portrait.css`、`tests/test_portrait.py`、`tests/portrait.cjs`、`tests/stream_browser.py`、`release.sh`、`README.md`、`TODO.md` 及本记录。

## 实时互动、五官绑定和语音口型（2026-12-15）

`./release.sh` 对应 `reports/20261215-165741.log` 和 XML。52 项 pytest 通过，保留一项 FastAPI 间接依赖弃用警告。依赖、Ruff、原有 Chrome、动态伙伴 Chrome、断点续写均通过，`exit=0`。

| 步骤 | 验证情况 |
| --- | --- |
| 展开伙伴栏、移动指针、在聊天框打字、点击角色 | 浏览器验证视线偏移方向、发丝角度变化、靠近、点击表情、随机空闲动作与眨眼，折叠或模拟系统减动效后实时旋转清除。 |
| 发送「今天工作很累」「项目成功了」「谢谢你」「怎么了？」 | 在临时离线会话逐一检查 care、joy、shy、curious。使用关键词，不能推断复杂真实心理状态。 |
| 点击回复下方「本机朗读」再停止 | 本机 eSpeak NG 生成实际 PCM 波形。Chrome 在约一秒内采样 26 次，验证口型曲线随实际播放音量变化。系统朗读仅按语音事件近似。未测试实体音箱、麦克风或付费模型。 |
| 上传图片并校准 | Chrome 使用示例角色 PNG 验证三点标记、局部 Canvas 像素变化、刷新、回退。后端校验当前图片、范围、标记顺序、清除与删除。独立临时实例使用公开 scikit-image astronaut 样图，三套主题下均成功自动定位并响应鼠标，设置关闭后刷新有效。 |

本次无数据库迁移。正式重启前确认无运行中会话和任务，备份到 `data/before-live-20261215/`，包括 SQLite、记忆和头像目录，不含主密钥。`systemctl --user restart linger.service` 后健康，Chrome 只读检查指针、点击、收起和设置，0 次 POST，0 个页面异常，收到 WebSocket 状态。27 张业务表、记忆和头像文件逐项比对一致。

变更包括 `app.py`、`identity.py`、`live.py`、`local_voice.py`、`requirements-avatar.txt`、`assets/yunet/`、`web/index.html`、`web/live.js`、`web/face-rig.js`、`web/local-voice.js`、`web/costumes.js`、`web/portrait.js`、`web/portrait.css`、`web/companion.js`、`web/main.js`、`web/markdown.js`、`tests/test_live.py`、`tests/portrait.cjs`、`README.md`、`TODO.md` 和本记录。

## 冬日灵儿 · 分层 SVG 验收（2026-12-15）

本轮替代旧版头像显示、位图五官绑定及按主题选择默认角色的说明。角色由 `web/costumes.js` 手写 SVG 路径组成。旧上传图保留给用户导出。角色从部件参数重绘，无参数时显示默认冬日角色。参考图和可选插件只提取配色。头像缩略图由同一头部矢量图生成。背景图仍由用户自行选择。

### 录制说明

`runtime.mp4` 是隔离实例 Chrome 伙伴栏的连续录制，652 × 1108，约 50.5 秒，无音轨。按浏览器采集时间合成，426 个采集画面转成 24 fps 容器，重复帧不会提高原始采样率。演示文件不参与应用渲染。时间为状态截图附近的秒数。录制没有调用 `setMood`，使用离线业务、流式测试模型和模拟麦克风。按状态注入的几何检查另附 `geometry.txt`，数组分别是中心横坐标、纵坐标和最小边距，单位为舞台 CSS 像素，仅代表采样时刻。

| 时间 | 状态 | 操作、证据和边界 |
| --- | --- | --- |
| 0–21 | idle | 打开空白会话后不操作，查看眨眼、视线、呼吸、发丝、斗篷和第一次伸展。第一次随机在约 17–21 秒，后续伸展或歪头。 |
| 22.91 | warming | 发送问题，测试端延迟转发本轮请求 1.5 秒，以便观察双臂伸展和渐亮。进入真实思考后直接切到思考，初始化完成且无任务时回空闲。 |
| 24.50 | thinking | 本机假模型等待首个正文片段，左手托脸、视线上移、气泡浮动。 |
| 27.03 | typing | 模拟模型逐字输出，中段停约 1.1 秒。手部仅由正文驱动。另有断点测试核对四个片段对应左右交替四次按键，停流后检查两手及两袖没有持续动画。 |
| 32.54 | done | 回复完成时合手、心形及彩屑，约两秒后恢复。关闭粒子后不撒花。 |
| 34.72 | working | `/读取 sample.md` 读取临时工作区样本，测试包装器加入 2.8 秒延迟。翻书、放大镜。网页与写文件图标由工具类别选择。 |
| 39.57 | listening | 点击语音输入，模拟识别开始和结束回调。Chrome 虚拟麦克风通过 Web Audio 实际采样，音量影响点头幅度和波形。未验证实体设备。 |
| 42.78 | waiting | `/记住 偏好：周末阅读` 触发真实审批，探头、右手挥动、角标跳动。 |
| 45.09 | error | 拒绝审批后收到错误事件，扶额、汗滴、灰度。未执行记忆写入。 |
| 48.09 | notifying | 实际创建临时即时提醒，调度器送达后探头，三秒后回空闲。随后收起栏，`orb.png` 中保留未读铃铛。 |

### 操作复现

- 新数据目录可用 `LINGER_DATA="$(mktemp -d)" PORT=18780 ./run.sh`。打开 `http://127.0.0.1:18780/` 查看首次引导。跳过再刷新不重复。已有角色直接从右栏定制。
- 选择 Q 版仙侠，输入「大眼睛、白皮肤、仙气斗篷、粉蓝发饰」，确认，依次输入「眼睛再大一点」「换冬日斗篷」并确认。看舞台、消息和球，再点回退上一版。预览不写入对话历史。
- 收起后拖至左侧，刷新保留停靠边与高度比例。点击展开。分别检查减弱动效、关闭动画、关闭落雪和修改背景。关闭动画时仍显示状态姿势。

### 视觉自检与差距

- 检查 SVG 图层、无嵌入位图与文字节点、左右手位置、五官运动、阶段截图和边距。当前检查环境不支持直接肉眼审图，无法保证每一帧均达到参考作品的精修程度。
- 手部为圆润简化手型，袖口和手掌分层，没有逐根手指或精确琴键接触。发丝按束摆动，衣角和发饰没有布料碰撞。翻书采用平面折页，脸部转向为二维插值。小头像为头部特写加呼吸和状态角标，不重复完整舞台动画。
- 参考图仅提供配色，不支持把任意图片自动拆成完整可动角色。角色模块运行不依赖模型或外部资源。实际模型、设备麦克风和长时间移动端帧率未在本轮实测。

### 代码及测试

`./release.sh` 报告 `reports/20261215-171305.log` 和同名 XML。52 项 pytest 通过，有一项 FastAPI 间接依赖弃用警告。依赖、Ruff、browser OK、portrait OK、stream resume OK，退出码 0。

本次变更涉及 `web/costumes.js`、`web/live.js`、`web/portrait.js`、`web/portrait.css`、`web/companion.js`、`web/index.html`、`presence.py`、`tests/portrait.cjs`、`tests/browser.cjs`、`tests/stream_browser.py`、`README.md`、`TODO.md` 和 `docs/verification/stage5.md`。原始图片不加载到 SVG 内。旧版 `face-rig.js` 不再由页面加载，历史文件及原五官接口未删除。

正式部署等到进行中的对话结束，确认 `active=0`、`jobs=0`、`partial=0`。备份 `data/before-fairy-20261215/` 后重启 `linger.service`。正式 Chrome 验证三套主题下舞台均无图片或文字节点，顶部与悬浮球使用同一 SVG，视线移动及栏展开收起通过。0 次 POST、0 个脚本异常。部署前后 27 张业务表逐行一致，已有记忆和头像文件逐字节一致。
