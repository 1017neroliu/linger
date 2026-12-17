# Linger 位图定制切换与工程复验 · 2026-12-16

本机服务已更新。线上配置查询 `configured=false`。真实 Workers AI 调用 0 次，正式盲测样本 0，首次成功率、180 秒交付率、P50、P90、姿态一致性、角色辨识度与真实费用均未知。禁止把截图中的项目素材、协议回放或历史任务计作新模型出图。

## 已验证

| 项目 | 操作与结果 | 证据 |
|---|---|---|
| 旧入口清理 | 移除 `design.py`、`web/design.js`、旧模型专用生成与修订、参数试穿界面。线上 `/design.js` 返回 404，POST `/api/character/interpret` 返回 405。旧 `stage`、`character` 写入请求返回 422。读取到 5 个历史形象，警告 0 | `online.txt`、`tests/test_character.py`、`tests/test_portrait.py` |
| 上传 | 首次引导中选择上传，分别选择 1 和 6 张项目透明图片，分配状态并确认。主图、页首、欢迎页、聊天图标与悬浮球引用已检查。六张 768 方图的主体最长边占比 79.95%–80.21%，中心偏差最多 1 px。回退后恢复单图 | `02-pack*.png`、`03-actor*.png`、`04-orb.png`、`bounds.json` |
| 动作 | 等待状态映射到指定图片。空闲时从屏幕左移到右，整图角度从 −2.5° 到 +1.62°。首次指针断言在等待状态测量，等待自带 3° 倾角，改为单独测空闲指针，保留等待映射检查 | `05-wait.png`、`pointer.json` |
| 任务 | 临时库填写合成配置，发起后刷新，恢复任务，取消，再次提交模拟额度错误，重试成功。另用真实本机 TCP 监听验证取消时服务端读到 EOF，jobs 归零，通知一次。模拟超时入收件箱，重复取消无重复通知 | `06-recover.png`、`07-retry.png`、`worker.log` |
| 引用与姿态 | 第一次以已应用图片为参考。随后两轮每次选方案 2，继续修改，逐次对比两张新候选使用的参考字节。确认应用后，五次变体请求均使用最后选定的主图副本，成功后共六个状态。模拟共 11 次图片调用，含 3 轮各 2 张候选及 5 张姿态 | `08-*.png`、`09-poses.png`、`images.log` |
| 服务适配 | 模拟 HTTP 请求检查 multipart、`input_image_0`、有图不降级、无图 503 后降级、档案局部合并、超出估算停止、加密保存与跨分片脱敏 | `worker.log` |
| 既有能力 | 首次引导曾拦截普通 `/记住`，修复后通过综合浏览器、历史形象、流式续写、文件与审批验收、点子、收件箱、归档、Mermaid 专项。重启前后 6 个验收会话、42 条消息、前 75 条审计与验收文件哈希相同 | `release.log`、`acceptance.log`、`feed.log`、`protected.txt` |

## 复现

在 `linger/` 目录运行。图片专项使用隔离数据库、合成 Token、项目图片与模拟服务，不写真实档案。

```sh
./release.sh
.venv/bin/python -m pytest tests/test_workers_images.py -q
PYTHONPATH=. .venv/bin/python tests/images_browser.py reports/images-ui
PYTHONPATH=. .venv/bin/python tests/feed_browser.py reports/feed-ui
PYTHONPATH=. .venv/bin/python tests/acceptance_browser.py
```

发布检查 71 项通过，有 1 个 OpenTelemetry 弃用警告。其后新增本机 TCP 取消用例，Workers 专项单独跑 3 项通过，包含发布时已有的两项。旧生成协议测试已撤下，测试数量与上版不可直接比较。

## 部分完成与未验

- 自动裁切依据透明度或近纯色边角。复杂背景可能按整图居中。单图使用整体位移、旋转、缩放和状态标记，无法独立眨眼、转动眼球或驱动嘴型。当前环境未直接逐图目检，截图只作复核材料。
- 默认两张候选，五张姿态全部成功后一起替换，失败继续用主图。生成和编辑都依赖 Cloudflare，配置保存只检查格式。未用真实凭据验证模型响应、限流、参考图相似性、编辑保真或姿态自然度。等待时间是界面估计。图片处理要求本机 Chrome，历史图片累积可能触及 64 MiB 备份上限。
- 本机按 UTC 日估算 10,000 Neurons，失败请求也预记。额度和费用以 Cloudflare 为准。参考 [Klein 4B](https://developers.cloudflare.com/workers-ai/models/flux-2-klein-4b/)、[schnell](https://developers.cloudflare.com/workers-ai/models/flux-1-schnell/)、[价格](https://developers.cloudflare.com/workers-ai/platform/pricing/)。
- 在「模型设置 → Cloudflare 生图设置」本机填写 Account ID 与 Token。用验收方题目在空白模式首次提交，保留所有失败、超时及首次任务编号。`.venv/bin/python tests/blind_timings.py ID1 ID2 ID3 ID4 ID5` 只统计不同题目的首次新建任务，取消、手动重试、参考图编辑和姿态另计。人工核验结果质量后才判断正式交付。

## 本轮文件

- 后端 `workers_images.py`、`character.py`、`identity.py`、`legacy_portrait.py`、`storage.py`、`maintenance.py`、`agent.py`、`assistant_feed.py`。
- 页面 `web/` 下的 `index.html`、`chat-look.js`、`portrait-images.js`、`portrait.js`、`portrait.css`、`live.js`、`legacy-portrait.js`、`snow-portrait.js`、`costumes.js`、`companion.js`、`main.js`、`feed.js`、`work.js`。
- 测试 `tests/` 下的 `images_browser.py`、`test_workers_images.py`、`test_character.py`、`test_portrait.py`、`test_design_tasks.py`、`blind_timings.py`、`browser.cjs`、`portrait.cjs`、`stream_browser.py`。撤下旧生成专用 `geometry_fixture.py`、`design_browser.py`、`character_browser.py`。更新 `README.md`、`TODO.md` 与本记录。历史只读渲染仍使用 `character.json` 与旧 SVG 显示代码。
