"""临时站点演练。只替换 Pi 候选生成，不访问真实模型或生产文件。"""

import asyncio
import base64
import json
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

import uvicorn
from playwright.async_api import async_playwright

import app
from pi_bridge import PiRun, improvement, workspace


async def check(root, out):
    site = root / "site"
    shutil.copytree(workspace.BASE / "web", site / "web")
    changes = {
        "style.css": "#send { background: rgb(124, 42, 154) !important; }",
        "studio-layout.css": "#chat { border: 3px solid rgb(124, 42, 154) !important; }",
    }
    original = {name: (site / "web" / name).read_text() for name in changes}

    async def candidate(run, provider, text):
        run.improve_reason = text
        with tempfile.TemporaryDirectory() as folder:
            temp = Path(folder)
            originals = workspace.snapshot(site, temp, run.store.root)
            for name, rule in changes.items():
                (temp / "web" / name).write_text(original[name] + "\n" + rule + "\n")
            await improvement.evaluate(run, temp, originals)

    with patch.object(workspace, "BASE", site), patch.object(
        app, "BASE", site
    ), patch.object(PiRun, "loop", candidate), patch.object(
        app.pi_bridge, "executable", lambda: "fixture"
    ):
        application = app.create_app(root / "private")
        server = uvicorn.Server(
            uvicorn.Config(application, host="127.0.0.1", port=0, log_level="error")
        )
        task = asyncio.create_task(server.serve())
        try:
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(0.05)
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(channel="chrome")
                page = await browser.new_page(viewport=dict(width=1360, height=960))
                page.set_default_timeout(20000)
                errors = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                await page.goto(
                    "http://127.0.0.1:"
                    + str(server.servers[0].sockets[0].getsockname()[1])
                )
                await page.wait_for_selector("#examples button")
                if await page.get_by_text("先用默认形象", exact=True).is_visible():
                    await page.get_by_text("先用默认形象", exact=True).click()
                await page.fill("#chat textarea", "/改进 为输入框和发送按钮调整配色")
                await page.click("#send")
                await page.get_by_text("继续到 Pi 审批", exact=True).click()
                box = page.locator("#approval")
                await box.get_by_text(
                    "隔离运行原版与候选固定测试", exact=False
                ).wait_for()
                await box.locator(".primary").click()
                await page.wait_for_function(
                    '()=>document.querySelectorAll("#approval img").length===16'
                )
                images = await box.locator("img").evaluate_all(
                    "els=>els.map(i=>[i.alt,i.src])"
                )
                for i, (alt, src) in enumerate(images):
                    assert "undefined" not in alt
                    (out / f"preview-{i:02}.png").write_bytes(
                        base64.b64decode(src.split(",")[1])
                    )
                assert all(
                    (site / "web" / n).read_text() == v for n, v in original.items()
                )
                await box.locator("img").nth(9).scroll_into_view_if_needed()
                await page.screenshot(path=out / "approval.png")
                await box.locator(".primary").click()
                await page.wait_for_function("()=>!controller")
                assert (await page.evaluate("api('recovery')"))[0][
                    "status"
                ] == "已发布", await page.inner_text("#log")
                await page.wait_for_function(
                    """()=>getComputedStyle(document.querySelector('#send')).backgroundColor==='rgb(124, 42, 154)' && getComputedStyle(document.querySelector('#chat')).borderTopWidth==='3px' """
                )
                await page.screenshot(path=out / "published.png")
                await page.evaluate("recoveryDesk()")
                await page.get_by_text("回滚文件", exact=True).wait_for()
                await page.get_by_text("查看评估记录与版本").click()
                await page.screenshot(path=out / "point.png")
                await page.get_by_text("回滚文件", exact=True).click()
                await page.click("#dangerAccept")
                await page.get_by_text("已回退", exact=False).first.wait_for()
                await page.click("#close")
                await page.wait_for_function(
                    """()=>getComputedStyle(document.querySelector('#send')).backgroundColor!=='rgb(124, 42, 154)' && getComputedStyle(document.querySelector('#chat')).borderTopWidth!=='3px' """
                )
                assert all(
                    (site / "web" / n).read_text() == v for n, v in original.items()
                )
                await page.screenshot(path=out / "restored.png")
                points = await page.evaluate("api('recovery')")
                assert points[0]["status"] == "已回退" and not errors, errors
                (out / "result.json").write_text(
                    json.dumps(points, ensure_ascii=False, indent=2)
                )
                await browser.close()
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(check(Path(tmp), out))
    print("发布、浏览器刷新、双文件恢复均通过")
