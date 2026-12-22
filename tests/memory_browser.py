"""使用临时数据库、Pi 与本机模型夹具核验单次记忆交接。"""

import asyncio
import tempfile
import sys
from pathlib import Path

import pytest
import uvicorn
from playwright.async_api import async_playwright
from app import create_app
from storage import Store
from test_pi_bridge import local_model


async def check(root, out, patch):
    project = root / "demo"
    project.mkdir()
    (project / "main.py").write_text("print(1)\n")
    patch.setenv("LINGER_PI_PROJECTS", str(project))
    store = Store(root / "data")
    store.add(5, "user", "青山项目使用本机检索")
    store.add(5, "user", "仅供本地参考的另一条信息")
    store.db.close()
    fixture = local_model.__wrapped__(root, patch)
    calls = next(fixture)
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(root / "data"), host="127.0.0.1", port=0, log_level="error"
        )
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome")
            p = await browser.new_page(viewport=dict(width=1350, height=830))
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.set_default_timeout(9000)
            await p.goto(f"http://127.0.0.1:{port}")
            await p.get_by_text("先用默认形象", exact=True).click()
            await p.evaluate("document.querySelector('#lookup').click()")
            await p.fill("article form input", "青山")
            await p.click("article form .primary")
            await p.get_by_text("登记事实", exact=True).click()
            for name, value in [
                ("subject", "青山"),
                ("attribute", "检索"),
                ("scope", "项目"),
            ]:
                await p.fill(f'.factForm [name="{name}"]', value)
            await p.click(".factForm .primary")
            await p.locator(
                "article details strong", has_text="项目 · 青山 · 检索"
            ).wait_for()
            for width, height in [(1350, 830), (375, 810)]:
                await p.set_viewport_size(dict(width=width, height=height))
                await p.wait_for_timeout(250)
                await p.screenshot(path=out / f"memory-{width}.png")
                assert await p.evaluate(
                    "document.documentElement.scrollWidth<=innerWidth"
                )
            await p.click("#close")
            await p.fill("#chat textarea", "/项目 请核对青山项目")
            await p.click("#send")
            await p.locator(
                ".handoffEntry", has_text="青山项目使用本机检索"
            ).first.click()
            await p.get_by_text("继续到 Pi 审批", exact=True).click()
            for step in ["青山项目使用本机检索", "pwd", "+print(2)"]:
                await p.locator("#approval", has_text=step).wait_for()
                await p.click("#approval .primary")
            await p.wait_for_selector('#send[aria-label="发送"]')
            assert (project / "main.py").read_text() == "print(2)\n"
            assert "青山项目使用本机检索" in str(
                calls[0]
            ) and "仅供本地参考" not in str(calls)
            assert not list((root / "data/pi").glob("*.jsonl"))
            await p.click("#menu")
            await p.click("#new")
            await p.evaluate("() => document.querySelector('#lookup').click()")
            await p.fill("article form input", "青山")
            await p.click("article form .primary")
            await p.get_by_text("删除这条发言", exact=True).click()
            await p.click("#dangerCancel")
            await p.get_by_text("删除这条发言", exact=True).click()
            await p.click("#dangerAccept")
            await p.wait_for_selector("#dangerConfirm[open]", state="hidden")
            await p.wait_for_function(
                "async () => !(await api('recall',{query:'青山'})).length"
            )
            assert not errors, errors
            await browser.close()
    finally:
        server.should_exit = True
        await task
        fixture.close()


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as temp, pytest.MonkeyPatch.context() as patch:
        asyncio.run(check(Path(temp), out, patch))
