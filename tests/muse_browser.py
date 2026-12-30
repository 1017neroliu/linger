"""真实 Chrome 和本地任务链，Meta HTTP 响应使用测试素材。"""

import asyncio
import base64
import json
import tempfile
import sys
from pathlib import Path
from unittest.mock import patch
import httpx
import uvicorn
from playwright.async_api import async_playwright
from app import create_app


async def check(root, out):
    out.mkdir(exist_ok=True, parents=True)
    key = "LLM|temporary-only-test"
    files = sorted(Path("web/linger-v11").glob("0[1-9]*.png"))
    calls = []

    async def intercept(self, request, **kwargs):
        assert (
            request.url.host == "api.meta.ai"
            and request.headers["Authorization"] == "Bearer " + key
        )
        body = await request.aread()
        assert b"muse-image-1.0" in body
        path = request.url.path
        if path == "/v1/images/generations":
            assert json.loads(body)["n"] == 1 and "紫发" in json.loads(body)["prompt"]
        else:
            assert (
                path == "/v1/images/edits"
                and b'name="image"' in body
                and b"\x89PNG" in body
            )
        picture = base64.b64encode(files[len(calls)].read_bytes()).decode()
        calls.append(path)
        return httpx.Response(200, json={"data": [{"b64_json": picture}]})

    server = uvicorn.Server(
        uvicorn.Config(create_app(root), host="127.0.0.1", port=0, log_level="error")
    )
    guard = patch.object(httpx.AsyncClient, "send", intercept)
    guard.start()
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        url = "http://127.0.0.1:" + str(server.servers[0].sockets[0].getsockname()[1])
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome")
            p = await browser.new_page(viewport=dict(width=1360, height=900))
            p.set_default_timeout(15000)
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))

            async def click(name):
                await p.get_by_text(name, exact=True).first.click()

            async def shot(name):
                await p.wait_for_timeout(250)
                await p.screenshot(path=out / (name + ".png"))
                assert await p.evaluate(
                    """()=>[...document.querySelectorAll('html,body,dialog[open],.imageSettings,#dresser')].every(e=>e.scrollWidth<=e.clientWidth+1)"""
                )
                print(name, flush=True)

            await p.goto(url)
            await click("挑选伙伴形象")
            await click("先用默认形象")
            await p.click(".avatarMenu summary")
            await p.click("#dress")
            await click("切换到 Muse")
            await p.wait_for_selector("#museKey")
            assert await p.input_value("[name=imageService]") == "muse"
            await p.fill("#museKey", key)
            assert (
                not await p.is_visible("#cfAccount")
                and await p.get_attribute("#museKey", "type") == "password"
            )
            await shot("01-settings")
            await click("保存生图设置")
            await p.get_by_text("已保存，尚未验证权限。当前使用 Meta Muse。").wait_for()
            assert not calls and not (Path(root) / "workers.enc").exists()
            await p.reload()
            await p.wait_for_selector("#museKey")
            assert await p.input_value("[name=imageService]") == "muse"
            await p.set_viewport_size(dict(width=390, height=844))
            await shot("02-mobile")
            before = (Path(root) / "muse.enc").read_bytes()
            await click("清除配置")
            await p.click("#dangerCancel")
            assert (Path(root) / "muse.enc").read_bytes() == before
            await p.set_viewport_size(dict(width=1360, height=900))
            await p.click("#close")
            await p.click(".avatarMenu summary")
            await p.click("#dress")
            await p.fill("#lookText", "紫发星星发夹薄荷绿卫衣")
            await p.get_by_text("在线生图 · Muse Image", exact=True).wait_for()
            await shot("03-price")
            await click("生成两张候选")
            await click("方案 2")
            await click("上传素材包")
            await click("在线生图 · Muse Image")
            assert await p.inner_text('.imageTiles [aria-pressed=true]') == '方案 2'
            await shot("04-candidates")
            await click("继续修改选中的候选")
            await p.fill("#lookText", "微笑，保留原来的服装")
            await click("生成两张候选")
            await click("方案 1")
            await shot("05-edit")
            await click("确认应用")
            await p.get_by_text("五张状态姿态已就绪", exact=False).first.wait_for(
                timeout=60000
            )
            await p.wait_for_timeout(700)
            assert await p.evaluate(
                "Object.keys(portrait.info().active_pack.frames).length===6"
            )
            await p.click("#previewPoses")
            await shot("06-poses")
            assert not errors, errors
            assert calls == ["/v1/images/generations"] * 2 + ["/v1/images/edits"] * 7
            (out / "calls.json").write_text(
                json.dumps({"mock_response": True, "requests": calls}, indent=2)
            )
            await browser.close()
    finally:
        guard.stop()
        server.should_exit = True
        await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(check(root, Path(sys.argv[1])))
