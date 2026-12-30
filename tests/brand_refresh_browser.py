"""在延迟脚本尚未执行时检查刷新首屏和最终主题图标。"""

import asyncio
import tempfile
from pathlib import Path

from playwright.async_api import async_playwright
from personal_memory_e2e import service


async def check(url):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="chrome")
        page = await browser.new_page(viewport={"width": 1360, "height": 844})
        page.set_default_timeout(5000)
        requests = []
        page.on("request", lambda req: requests.append(req.url))
        await page.goto(url)

        async def delay(route):
            await gate.wait()
            await route.continue_()

        await page.route("**/main.js", delay)
        for theme, expected in [
            ("studio", "bloom"),
            ("geek", "bloom"),
            ("armor", "mark"),
            ("ink", "seal"),
            ("folio", "folio"),
            ("pine", "pine"),
            ("iris", "iris"),
            ("deco", "deco"),
        ]:
            await page.evaluate('t=>localStorage.setItem("linger.theme",t)', theme)
            requests.clear()
            gate = asyncio.Event()
            await page.reload(wait_until="commit")
            try:
                logo = page.locator(".brand > :first-child")
                await logo.wait_for()
                await page.evaluate(
                    "()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))"
                )
                assert await page.evaluate("document.readyState") != "complete"
                read = "el=>el.currentSrc || getComputedStyle(el).backgroundImage"
                first = await logo.evaluate(read)
                assert f"/{expected}.svg" in first, (theme, first)
                pos = await logo.bounding_box()
            finally:
                gate.set()
            await page.wait_for_load_state("load")
            assert await logo.evaluate(read) == first
            assert await logo.bounding_box() == pos
            assert not any(u.endswith("/terminal.svg") for u in requests)
            assert any(u.endswith("/" + expected + ".svg") for u in requests)
            print(theme, expected, "OK")
        await browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder, service(Path(folder)) as client:
        asyncio.run(check(str(client.base_url).removesuffix("api/")))
