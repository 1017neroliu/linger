# Linger · v10 盲测问题复测

本轮只处理验收反馈。以下是开发侧按反馈路径进行的复测，最终结论由验收方决定。证据路径相对 `reports/v11/`，压缩包中直接使用这些子目录。

## 复现与结论

| 状态 | 操作路径 | 实测及证据 |
|---|---|---|
| 已做 | 设置 → 模型与密钥 → Cloudflare → 清除配置 → 取消，再确认 | 取消时配置写请求为 0，加密文件字节不变。确认后文件移除，账户输入清空，提示重新填写。见 `revision/confirm-1.png`、`revision/03-cleared.png` |
| 已做 | 模型与密钥 → 勾选删除已保存的密钥 → 保存 → 取消 → 刷新 → 再次确认 | 勾选后立即显示警告。取消无配置写请求，临时密钥指纹不变。确认后接口不再返回指纹。见 `revision/04-warning.png`、`revision/confirm-3.png`、`revision/checks.json` |
| 已做 | 关系 → 移除 → 取消 → 刷新 → 确认 | 取消无移除请求，刷新后仍存在，确认后记录消失。见 `revision/confirm-5.png`、`revision/confirm-6.png` |
| 已做 | 伙伴栏 → 回退上一版 → 取消或确认 → 刷新 → 历史版本 → 移除头像 | 回退框写明当前和目标版本。取消保留原图，确认后主图切换并可从历史恢复。移除历史图取消后数量不变。确认移除正在使用的素材包后切回默认，刷新确认包数从 3 降至 2。默认和用作背景的图片禁用移除并说明原因。见 `images/confirm-rollback.png`、`images/confirm-remove.png`、`images/10-removed.png` |
| 部分验证 | 记忆回滚、检索排除、服务移除、手动定位重置、机器人和 Google 授权断开、切换版本丢弃草稿 | 已接入同一 `confirmChange` 组件并核查调用位置。未逐个进行有实际数据的浏览器确认测试。确认约束在界面层，直接 API 调用不弹窗 |
| 已做 | 填入账户编号与 Token → 查看和隐藏 → 选择 FLUX.1 schnell → 保存 → 刷新 | 使用隔离资料库和合成值。真实输入值在密码框和明文框间切换。已保存 Token 留在后端，前端留空保留，不可回显。刷新后 `schnell` 保持。见 `demo/masked.png`、`demo/refreshed.png` |
| 部分验证 | 定制形象 → 从空白生成 → 两张候选 | 使用正式 WorkersAI 适配器，在 HTTP 发送边界截获请求并提供模拟响应。一次档案整理后两次绘图均为 `@cf/black-forest-labs/flux-1-schnell`，均为 `steps=4`。未向真实 Cloudflare 发包，未验证真实账户权限、费用和出图质量。参考图编辑、姿态仍使用 Klein，页面说明。见 `demo/model.png`、`demo/generated.png`、`demo/requests.json` |
| 已做 | 选择方案 2 → 上传素材包页签 → 回在线生图 → 继续修改两轮 → 应用 | 选中态和候选保留，继续修改传入正确参考图。三轮共六张候选和五张姿态使用夹具。另测清除配置后返回定制并刷新，无旧成功提示。见 `images/08-restored.png`、`images/08-edit2.png`、`demo/unconfigured-refresh.png` |
| 已做 | Chrome 选择图片 → 单图、六图 → 确认应用 → 滚动 → 收起重开 → 逐张预览 | 本地素材为 `web/linger-v11/01` 至 `07` 开头的 PNG。14 个检查点覆盖主图、五种状态、滚动、重开、回退、刷新与恢复。重开滚动位置为 0，六张预览逐张与缩略图匹配。当前姿态和预览选择分别标明。位图仅模拟浮动、倾斜，未实现独立眼球跟随或眨眼。见 `images/sync.json`、`images/04-mobile-preview.png`、`images/04-reopen.png` |
| 已做 | 打开设置、点子、产物 → 检查标题、导航选中态和图标 → 生图设置返回 | 1440、820、390、320 像素下共 12 组面板上沿相对标题栏下沿偏差 0 像素。选中态正确。两种手机宽度图标和文字横坐标分别为 28、60 像素，垂直中心偏差 0.5 像素。查看按钮底边与输入框偏差 0。定制进入时上下返回均回定制，其余入口返回来源页。见 `revision/10-*.png`、`revision/checks.json` |
| 已做 | 设置 → 操作记录，动态 → 任务中心 → 刷新 | 使用临时记录核对查询时间、搜索网页、云端模型、本机模型等标签。用户原文及模型正文保留，未对任意外部文本做翻译。见 `revision/04-audit-reload.png`、`revision/04-tasks-reload.png` |

## 运行版本与回归

本机 8765 旧服务未返回 `model`，使新前端下拉框为空。确认无运行任务和对话后重启用户级 `linger.service`。原账户编号及配置状态保持，当前模型 `klein`，数据库、调度器正常，中断任务为 0。对比实际提供的首页、workspace.js、workspace.css、portrait.js、chat-look.js 与工作区内容一致。真实配置未用于测试。

- `.venv/bin/python -m pytest -q` 通过 73 项，1 条 OpenTelemetry 弃用警告。
- `node tests/{browser,portrait,workspace}.cjs` 分别运行，均通过。
- `PYTHONPATH=. .venv/bin/python tests/<名称>_browser.py reports/v11/<名称>` 分别运行 images、revision、feed、acceptance、stream，均通过。覆盖描述框、深链刷新、批量归档禁用、任务恢复取消、收件箱重试及既有聊天功能。
- `node --check` 逐一检查 `web/*.js`，`git diff --check -- identity.py web tests` 通过。录屏 1360×900，39.36 秒。录屏展示上传、回退取消、配置、刷新、模拟返回的生成结果及清除配置，最终布局以本轮复测截图为准。

## 本轮涉及文件

- `identity.py` 处理当前头像移除、版本校验与背景保护。
- `web/index.html`、`web/workspace.js`、`web/workspace.css`、`web/main.js`、`web/chat-look.js` 处理确认、设置、导航、候选及文案。
- `web/portrait.js`、`web/companion.js`、`web/snow-portrait.js`、`web/costumes.js`、`web/legacy-portrait.js`、`web/face-rig.js` 处理头像来源、回退、姿态和手动定位。
- `web/studio.js`、`web/extensions.js`、`web/work.js`、`web/watch.js` 处理其他确认入口及中文标签。
- `tests/browser.cjs`、`tests/images_browser.py`、`tests/revision_browser.py`、`docs/verification/v11-ui.md`。已有未提交变更保留，本轮未提交 Git。
