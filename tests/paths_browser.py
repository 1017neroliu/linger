"""真实 Pi 进程、Chrome 和本机模拟模型验证未配置路径。"""

import asyncio
from pathlib import Path
import tempfile
import sys
import pytest
import uvicorn
from playwright.async_api import async_playwright
from test_pi_bridge import local_model
from app import create_app


async def check(tmp, out, patch):
    root = tmp / "其他 项目"
    root.mkdir()
    source = root / "main.py"
    source.write_text("print(1)\n")
    (root / "sibling.py").write_text("never_share_this")
    fixture = local_model.__wrapped__(tmp, patch)
    calls = next(fixture)
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(tmp / "private"), host="127.0.0.1", port=0, log_level="error"
        )
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome")
            p = await browser.new_page(viewport=dict(width=1320, height=900))
            p.set_default_timeout(10000)
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            await p.goto(f"http://127.0.0.1:{port}")
            await p.get_by_text("先用默认形象", exact=True).click()

            async def send(text):
                await p.fill("#chat textarea", text)
                await p.click("#send")

            await send(f"请分析 `{source}` 并把输出改为 2")
            await p.locator("#approval", has_text=str(source)).wait_for()
            assert not calls
            await p.screenshot(path=out / "file.png")
            await p.click("#approval .primary")
            await p.locator("#approval", has_text="+print(2)").wait_for()
            assert source.read_text() == "print(1)\n"
            await p.click("#approval .primary")
            await p.wait_for_selector("#new:enabled")
            assert source.read_text() == "print(2)\n"
            assert "print(1)" in str(
                calls[2]["messages"][-1]
            ) and "never_share_this" not in str(calls)
            assert "project_bash" not in [
                t["function"]["name"] for t in calls[0]["tools"]
            ]
            await p.reload()
            await p.locator("#log .assistant").first.wait_for()
            assert not await p.locator("#piProject").count()
            original_sid = await p.evaluate("sid")
            await send("今天有什么安排？")
            await p.locator("#log .assistant", has_text="本机待提醒事项").wait_for()
            await p.wait_for_selector("#new:enabled")
            assert await p.evaluate("sid") == original_sid
            await send("继续核对")
            await p.locator("#approval", has_text=str(source)).wait_for()
            await p.click("#approval .primary")
            await p.wait_for_selector("#new:enabled")
            await send(f"看看「{root}」里的代码")
            await p.locator("#approval", has_text="目录内").wait_for()
            await p.screenshot(path=out / "directory.png")
            before = len(calls)
            await p.click("#approval button:first-of-type")
            await p.wait_for_selector("#new:enabled")
            assert len(calls) == before
            calls.clear()
            await send(f"看看「{root}」里的代码")
            await p.locator("#approval", has_text="目录内").wait_for()
            await p.click("#approval .primary")
            await p.wait_for_selector("#new:enabled")
            assert "print(2)" in str(calls[2]["messages"][-1])
            assert "服务器副本已就绪 · 2 个文件" in await p.inner_text("#log")
            assert await p.evaluate("sid") == original_sid
            assert (
                await p.evaluate('(async()=> (await api("home")).sessions.length)()')
                == 1
            )
            assert "本机待提醒事项" in await p.inner_text("#log")
            await p.screenshot(path=out / "one-chat.png")
            count = len(calls)
            await send("每周五下午三点提醒我写周报")
            await p.locator("#approval", has_text="每周五 15:00").wait_for()
            await p.screenshot(path=out / "reminder.png")
            await p.click("#approval .primary")
            await p.wait_for_selector("#new:enabled")
            await send("以后技术分析先给结论")
            await p.locator("#approval", has_text="先给结论").wait_for()
            await p.click("#approval .primary")
            await p.wait_for_selector("#new:enabled")
            await send("我的偏好有哪些？")
            await p.locator("#log .assistant", has_text="已启用的偏好").wait_for()
            await p.wait_for_selector("#new:enabled")
            await send("解除当前项目关联")
            await p.locator("#approval", has_text="解除当前项目关联").wait_for()
            await p.click("#approval .primary")
            await p.wait_for_selector("#new:enabled")
            assert len(calls) == count and await p.evaluate("sid") == original_sid
            assert not await p.evaluate("currentProject()")
            await p.click("#new")
            assert not await p.locator("#piProject").count()
            assert not errors, errors
            await browser.close()
    finally:
        server.should_exit = True
        await task
        fixture.close()


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as root, pytest.MonkeyPatch.context() as patch:
        asyncio.run(check(Path(root), out, patch))
