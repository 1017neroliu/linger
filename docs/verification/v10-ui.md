# Linger v10 修复与自测记录

本轮在独立临时资料库运行 Chrome，使用项目已有 PNG 文件和合成配置。未使用实际账户、未发起计费请求、未更改正在运行的资料库。未执行验收方临时指定的盲测。

## 逐项结果

| 项目 | 实现和实测 | 证据 |
|---|---|---|
| 清除配置 | 浏览器原生确认框说明删除账户、密钥和模型选择的后果。取消时配置写请求 0 次，加密文件字节不变。确认后文件移除、清空字段、显示重新填写引导 | `revision/checks.json`、`02-masked`、`03-cleared` |
| 其他危险操作 | 模型密钥删除、历史头像移除、关系移除、服务移除、记忆回滚、检索排除、形象回退和旧版手动定位重置均有确认。保留渠道与 Google 断开的确认 | 浏览器实测模型密钥取消、历史头像取消、关系取消及确认、形象回退取消及确认。其余为代码核查。前端确认不改变后端 API 的直接调用语义 |
| 生图设置 | Account ID 默认遮挡，可切换查看。密钥留空保持原值。加密文件兼容两行旧格式，模型选择在重新加载 Store 后生效 | `tests/test_workers_images.py` 校验 Schnell 直发、参考图用 Klein、切回 Klein 的 HTTP 路径、参数、用量统计及非法模型拒绝。HTTP 响应为模拟，未验证真实云端出图 |
| 模型边界 | 从空白生成使用所选模型。FLUX.1 schnell 只接文生图，编辑和姿态继续由 FLUX.2 klein 4B 处理，提交前显示模型及额度估算。无参考图时保留 Klein 临时不可用时的降级 | 两种模型均复用既有适配器 |
| 形象同步 | 使用同一张主图更新顶部、左下角、对话头像和悬浮球。伙伴栏仅在对应状态显示单张姿态图，缺失时使用主图。滚动区域移到形象下方 | `images/sync.json` 含单图、六图、桌面和手机滚动、五种姿态、历史恢复、刷新、两次回退，共 13 个检查点 |
| 上传与居中 | Chrome 读取 `web/linger-v11/01-idle.png`，再上传 `02` 至 `07` 作为六图包。两套主图不同，回退后与首次主图逐字节匹配 | 768 × 768 画布，统计透明度大于 16 的像素，包围盒最长边除以 768。单图 79.95%，中心偏差 1 px。六图 79.95% 至 80.21%，各轴最大偏差 0.5 px。见 `images/bounds-1.json`、`bounds-6.json` |
| 姿态与动效 | 伙伴栏及形象设置提供逐张预览。实际检查 6 个缩略图与大图对应。位图采用浮动和指针倾斜模拟，无独立眨眼和眼球跟随 | `images/04-preview`、`04-mobile-preview`、`09-generated-preview`、`pointer.json` |
| 小瑕疵 | 产物导航去除旧图标与额外外边距。描述草稿按对话分开，不再同步普通聊天输入。生成终态移除等待秒数，生成中按钮禁用并显示进度。未选归档禁用、勾选后旧提示消失。文件选择中文化，历史名称不显示哈希，档案字段使用中文 | 320 与 390 宽下四项图标起点均为 28 px，文字起点均为 60 px，垂直中心偏差约 0.55 px。见 `revision/checks.json` |
| 深链 | 直接打开并刷新生图设置、模型设置、关系、产物、巡检和点子。修复快速关闭上一抽屉时旧事件覆盖下一地址的问题 | `revision` 下 `before` 与 `reload` 配对截图，录屏中展示生图设置、巡检、产物 |

## v9 回归与命令

- `.venv/bin/python -m pytest -q` 通过 73 项，FastAPI 引用的 OpenTelemetry 模块有 1 条弃用警告。
- `node tests/workspace.cjs` 在 1440、820、390、320 四档宽度通过主导航、设置分组、侧栏底部、刷新恢复、归档与产物编辑检查。
- `node tests/browser.cjs` 和 `node tests/portrait.cjs` 通过，覆盖产物、主题、审批、扩展、悬浮球和形象。未恢复本地 SVG 生成入口，保留旧版历史形象读取。
- `PYTHONPATH=. .venv/bin/python tests/images_browser.py reports/v10/images` 通过。真实浏览器上传和解码，在线部分为模拟服务。覆盖刷新找回任务、取消、额度提示、收件箱重试、两轮候选迭代及五张姿态。成功路径共 11 次图片调用，含三轮各两张候选和五张姿态。
- `PYTHONPATH=. .venv/bin/python tests/revision_browser.py reports/v10/revision` 通过。覆盖确认、掩码、模型选择、归档状态、手机导航及深链刷新。
- `PYTHONPATH=. .venv/bin/python tests/feed_browser.py reports/v10/feed` 通过。覆盖今日摘要、点子补位、卡片、收件箱、Mermaid 和批量归档。
- `PYTHONPATH=. .venv/bin/python tests/acceptance_browser.py`、`PYTHONPATH=. .venv/bin/python tests/stream_browser.py` 均通过。覆盖压缩提示、记忆审批、断点续写。

## 文件范围

配置和调用涉及 `character.py`、`storage.py`、`workers_images.py`。界面涉及 `web/` 下的 `chat-look.js`、`companion.js`、`portrait.js`、`snow-portrait.js`、`legacy-portrait.js`、`face-rig.js`、`main.js`、`studio.js`、`work.js`、`feed.js`、`workspace.js`、`index.html`、`portrait.css`、`workspace.css`。测试涉及 `tests/images_browser.py`、`tests/revision_browser.py`、`tests/test_workers_images.py`。
