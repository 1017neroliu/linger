"""隔离库，使用模型桩验证称呼、真实工作根与路径误识别恢复。"""

import asyncio
import tempfile
from pathlib import Path
from unittest.mock import patch
import uvicorn
from playwright.async_api import async_playwright
import agent
from app import create_app


async def check(root):
    folder = root / "demo"
    folder.mkdir()
    (folder / "test.md").write_text("LOCAL_ONLY_MARKER")
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(root / "data"), host="127.0.0.1", port=0, log_level="error"
        )
    )
    task = asyncio.create_task(server.serve())
    calls = []

    async def fake(store, provider, messages, allow, **kw):
        calls.append((messages, allow))
        yield "text", "回答"

    try:
        while not server.started:
            await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        with patch.object(agent, "model", fake):
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(channel="chrome")
                page = await browser.new_page(viewport=dict(width=1350, height=880))
                page.set_default_timeout(7000)
                await page.goto(f"http://127.0.0.1:{port}/")
                await page.wait_for_selector("#examples button", state="attached")
                await page.evaluate('()=>api("profile",{address:"liu"})')

                async def send(text, approve=False):
                    await page.fill("#chat textarea", text)
                    await page.click("#send")
                    if approve:
                        await page.click("#approval .primary")
                    await page.wait_for_function("()=>!controller")

                await send("以后叫我 Boss", True)
                await page.click("#new")
                assert "Boss" in await page.inner_text("h1")
                assert (
                    await page.evaluate(
                        'async()=> (await api("profile")).profile.address'
                    )
                    == "Boss"
                )
                await send("/目录 " + str(folder), True)
                await send("/命令 grep LOCAL_ONLY_MARKER")
                assert "test.md:1:LOCAL_ONLY_MARKER" in await page.inner_text("#log")
                await send("/命令 ls ..")
                assert "超出授权" in await page.inner_text("#log")
                await page.select_option("#provider", "ollama")
                await send("文件/终端/联网搜索可以用吗？")
                assert (
                    len(calls) == 1
                    and "Boss" in str(calls[0][0])
                    and "LOCAL_ONLY_MARKER" not in str(calls)
                )
                await send("请分析 " + str(folder / "missing.py"))
                await page.get_by_text("按普通文本发送", exact=True).click()
                await page.wait_for_function("()=>!controller")
                assert len(calls) == 2 and not calls[-1][1]
                await browser.close()
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(check(Path(tmp)))
