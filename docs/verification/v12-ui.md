# Linger v12 定向复测

本轮依据 v11 反馈进行开发侧回归。未使用真实 Cloudflare 配置提交生成或确认删除，未代替验收方盲测。下列路径相对 `reports/v12/`，也可在压缩包内找到。

## 1. 模型选择与符合度

- 全新临时资料库默认选择 FLUX.2 klein 4B，保留已有模型偏好。下拉选项逐项说明速度、细节遵循和参考图能力。手机另显示选中说明，见 `portrait_mobile/02-klein.png` 和 `03-schnell.png`。
- 按反馈输入“紫发星星发夹薄荷绿卫衣”，选 Schnell、保存、刷新、从空白生成。正式请求构造代码将人物、发型、服装、配饰、背景分段，保留原始要求。见 `demo/prompt.txt`、`demo/requests.json`。
- 两张绘图请求均为 `flux-1-schnell`，每次 4 步。空白生成完成后通过 Cloudflare 的 Gemma 视觉模型检查两张 480 像素参考副本和原描述，使用一次额外请求，另估 60 Neurons，提交前说明。自检结果按方案提示疑似偏差。未执行自动重画。参考图修改与姿态仍走 Klein，本地上传不触发自检。
- 演示中的绘图和自检响应由 HTTP 夹具给出。第一张模拟发色、配饰和服装不符，第二张模拟不确定。见 `demo/generated.png`。无法据此判断真实绘图或识别质量。自检结论只供参考。无效响应、检查超时或剩余时间不足时保留候选并提示人工核对。

## 2. 伙伴栏与预览

- 主图和日期、提醒放进同一个滚动区域，收起按钮留在顶部。390×844 实测滚动 81 px 后主图下沿为 270.89 px，日期上沿 386.33 px，提醒下沿 486.39 px。关闭重开滚动位置回到 0。见 `portrait_mobile/04-rail.png`、`06-scrolled.png`、`07-reopen.png`。
- 逐张选择 9 个默认姿态，检查主图源、选中态、标题下沿和图像边界。伸懒腰使用 contain，标题下沿 112 px，图片从 130 px 到 442.27 px。缩略图切换后大图回到可见区域，标题显示“正在预览”，原状态标记为“打开时的状态”。见 `portrait_mobile/05-stretch.png` 和 `measurements.json`。
- 手机专项包含 10 个截图检查点，未发现受测容器横向溢出。浏览器模拟手机视口，未做真机验证。

## 3. 从空白开始

原逻辑在没有可用素材包时禁用已勾选的控件。现在检查是否存在参考副本。没有可用参考图时隐藏控件，说明当前为文字生成及上传、选候选两种入口。有参考图时可勾选和取消，说明会发送的内容。见 `portrait_mobile/01-blank.png`、`10-mode.png`。

## 4. 上传演示与回退

录屏通过 Chrome 文件选择器载入 `web/linger-v11/01` 开头的单图和 `02` 至 `07` 开头的六张 PNG。文件选择器由 Playwright 操作，录屏只捕捉页面。实际执行裁切、提交、保存、切换预览、确认回退。手机也单独上传了六图。见 `demo/upload1.png`、`upload6.png`、`rolled-back.png` 和 `portrait_mobile/08-upload.png`、`09-applied.png`。

以透明度大于 16 的像素外接框最长边除以 768 计算主体占比。单图 79.95%，中心最大偏差 1 px。六图 79.95% 至 80.21%，中心最大偏差 0.5 px。独立浏览器用例检查 14 个同步节点，包括上传、五种状态、伙伴栏重开、回退、刷新及历史恢复。见 `images/bounds-1.json`、`bounds-6.json`、`sync.json`。

## 5. 验证范围

- `.venv/bin/python -m pytest -q` 通过 74 项。补充自检时限保护后，重跑 `tests/test_workers_images.py` 和 `tests/test_character.py` 通过 7 项，均有同一条 OpenTelemetry 弃用警告。
- `node tests/browser.cjs`、`node tests/portrait.cjs`、`node tests/workspace.cjs`。首次并行运行时本机时间工具等待超时，独立复跑通过。
- `PYTHONPATH=. .venv/bin/python tests/<名称>_browser.py reports/v12/<名称>`，名称包括 `images`、`revision`、`portrait_mobile`、`feed`、`acceptance`、`stream`。覆盖确认取消和临时配置确认效果、模型保存、导航、任务恢复、候选保留和两轮迭代等。
- 本机 8765 在无活动对话、无运行任务时重启，检查数据库、调度器、首页与三份更新的前端资源。未提交 Git。

## 本轮文件

`workers_images.py`、`character.py`、`web/chat-look.js`、`web/index.html`、`web/workspace.css`、`web/portrait.js`、`tests/test_workers_images.py`、`tests/images_browser.py`、`tests/portrait_mobile_browser.py`、`docs/verification/v12-ui.md`。
