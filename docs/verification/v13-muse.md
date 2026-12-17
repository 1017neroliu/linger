# Linger · Meta Muse Image 接入验证

入口为「定制形象 → 切换到 Muse」，或「设置 → 模型与密钥 → 生图设置」。需要在 dev.meta.ai 申请独立的 Meta Model API Key。保存只验证格式。两套密钥分别加密，清除仅影响当前选项，不自动切换到其他服务。

依据 [Meta 开发指南](https://dev.meta.ai/resources/blog/build-with-muse-image) 实现 `muse-image-1.0` 调用。向 `https://api.meta.ai/v1/images/generations` 提交文字，向 `/v1/images/edits` 提交参考副本和指令。响应按 `data[0].b64_json` 解码。参考价格每张 $0.01，实际权限、计费及成图效果未在线验证。Muse 模式没有 Cloudflare 视觉自检，需手动核对候选。

- `.venv/bin/python -m pytest -q` 通过 75 项，1 条 OpenTelemetry 弃用警告。含临时密钥存储、分片脱敏、无跨服务重试、鉴权失败及独立清除。
- `PYTHONPATH=. .venv/bin/python tests/muse_browser.py reports/v13/muse` 通过。Chrome 在无 Cloudflare 配置的临时资料库中完成保存、刷新、390px 设置页、取消清除、两张候选、切换页签保留选中项、一次修改和五张姿态。HTTP 发送前由测试夹具返回本地图片。截获文生图两次、编辑七次，未向真实服务提交。
- 同样运行 `images_browser.py`、`revision_browser.py` 和 `portrait_mobile_browser.py` 均通过。`node --check web/chat-look.js` 和 `git diff --check` 通过。
- 本机服务在无活动对话和运行任务时重启，已核对前端资源及设置接口，保留原 Cloudflare 选择。未在实际资料库写入配置，未提交 Git。
