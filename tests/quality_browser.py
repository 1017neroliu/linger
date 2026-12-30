"""临时库与本机浏览器验证质量设置、每周选择和技能停用。"""

import asyncio
from pathlib import Path
import tempfile
import uvicorn
from playwright.async_api import async_playwright
from app import create_app


async def check(root):
    app = create_app(root)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            if task.done():
                await task
            await asyncio.sleep(0.05)
        store = app.state.discovery.store
        for n in range(3):
            store.audit(None, f"请求 {n:012x} · 接口", "HTTP 503")
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome")
            page = await browser.new_page(viewport={"width": 1100, "height": 820})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(5000)
            port = server.servers[0].sockets[0].getsockname()[1]
            await page.route(
                "**/*",
                lambda route: route.continue_()
                if route.request.url.startswith(f"http://127.0.0.1:{port}/")
                else route.abort(),
            )
            await page.goto(f"http://127.0.0.1:{port}/")
            await page.get_by_text("先用默认形象", exact=True).click()
            await page.evaluate("recoveryDesk()")

            async def click(label):
                await (
                    page.locator("article")
                    .get_by_role("button", name=label, exact=True)
                    .click()
                )

            await click("选为本周问题")
            await page.get_by_text("本周 · 接口异常 · 3 次", exact=True).wait_for()
            await page.screenshot(path="docs/verification/2026-12-29-quality.png")
            await click("关闭质量记录")
            await click("启用质量记录")
            await click("管理技能")
            for name, text in [
                ("name", "例子"),
                ("phrase", "写摘要"),
                ("body", "保留标题"),
            ]:
                await page.fill(f"article [name={name}]", text)
            await click("确认保存并启用")
            await click("我已验证此版本")
            await page.get_by_text("维护人 本人 · 最后验证 v1", exact=True).wait_for()
            await click("停用")
            await page.get_by_text("已停用 · 写摘要", exact=True).wait_for()
            assert not errors, errors
            await browser.close()
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(check(Path(root)))
