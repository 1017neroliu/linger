"""隔离验收。加 --demo 可手动打开临时长会话，无需真实模型。"""

import asyncio
import sys
import tempfile

import uvicorn
from playwright.async_api import async_playwright

import agent
from app import create_app
from storage import Store


def seed(root):
    s = Store(root)
    for i in range(1, 35):
        s.db.execute("INSERT INTO sessions VALUES(?,?)", (i, f"演示 {i}"))
    s.db.execute("INSERT INTO sessions VALUES(35,'压缩验收 · 早期决定')")
    s.add(35, "user", "早期决定：最终使用青瓷色。")
    for n in range(12):
        s.add(35, "assistant", f"第 {n+1} 段。" + "样例正文。" * 200)
    s.add(
        35,
        "delivery",
        "2026-12-15T12:00:00+08:00 · 定时巡检发现「示例」有变化\n原值：旧条目\n新值：无关快照\n来源：https://example.org/",
    )
    s.db.close()


async def check(root):
    calls = []

    async def fake(store, provider, messages, allow, *, probe=False):
        calls.append(messages)
        if probe:
            yield "text", "OK"
        elif "早期决定" in messages[-1]["content"]:
            assert "青瓷色" in messages[0]["content"] and "无关快照" not in str(
                messages
            )
            yield "text", "青瓷色"
        else:
            assert "先给结论" in messages[0]["content"]
            yield "text", "先给结论"

    agent.model = fake
    server = uvicorn.Server(
        uvicorn.Config(create_app(root), host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome")
            page = await browser.new_page(viewport=dict(width=1280, height=800))
            page.set_default_timeout(6000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: d.accept())
            await page.goto(f"http://127.0.0.1:{port}")

            async def send(text):
                await page.fill("#chat textarea", text)
                await page.click("#send")

            async def done():
                await page.wait_for_selector("#new:enabled")

            await page.click("nav button:first-child")
            await page.get_by_text("后台投递 · 定时巡检").wait_for()
            await page.locator("#contextUsage", has_text="已压缩").click()
            assert "青瓷色" in await page.inner_text(".contextSummary")
            if "--proof" in sys.argv:
                await page.screenshot(path=sys.argv[sys.argv.index("--proof") + 1])
            await page.click("#close")
            await page.select_option("#provider", "ollama")
            await send("早期决定是什么？")
            await done()
            assert (
                await page.locator(".assistant .markdown").last.inner_text() == "青瓷色"
            )
            await page.click("nav .sessionItem:last-child button:first-child")
            await page.click("#new")
            await page.select_option("#provider", "openai")
            await send("[acceptance-test] 请记住我的偏好：先给结论")
            await page.locator("#approval", has_text="用户档案").wait_for()
            await page.click("#approval .primary")
            await done()
            await page.get_by_text("已追加到 USER.md", exact=True).wait_for()
            assert await page.evaluate(
                "document.querySelector('nav').scrollTop===0 && document.querySelector('nav button:first-child').classList.contains('current')"
            )
            await page.click("#preferences")
            await page.click('[data-settings-group="memory"]')
            await page.click("#memory")
            assert "先给结论" in await page.input_value("article textarea")
            await page.click("#close")
            await page.click("#new")
            await send("我的偏好是什么？")
            await done()
            await page.reload()
            await page.locator(".assistant", has_text="先给结论").wait_for()
            assert (
                await page.input_value("#provider") == "openai" and len(calls[-1]) == 2
            )
            await page.locator("nav button", has_text="压缩验收").click()
            assert await page.input_value("#provider") == "ollama"
            await page.click("nav button:first-child")
            await page.click("#preferences")
            await page.click('[data-settings-group="models"]')
            await page.click("#technical")
            await page.check("#simulate")
            await page.click("#probe")
            await page.locator("#probeResult", has_text="模拟网络断开").wait_for()
            await page.click("#close")
            await send("重试测试")
            await done()
            assert "模拟网络断开" in await page.inner_text("#log") and len(calls) == 2
            await page.click("#preferences")
            await page.click('[data-settings-group="models"]')
            await page.click("#technical")
            await page.uncheck("#simulate")
            await page.click("#probe")
            await page.locator("#probeResult", has_text="连接成功").wait_for()
            await page.click("#close")
            await page.get_by_text("将原问题填回输入框").click()
            await page.click("#send")
            await done()
            assert len(calls) == 4
            await page.select_option("#provider", "offline")
            agent.APPROVAL_TIMEOUT = 0.25
            await send("/写入 timeout.txt test")
            await page.get_by_text("继续生成（重新请求确认）").wait_for()
            await done()
            agent.APPROVAL_TIMEOUT = 60
            await page.get_by_text("继续生成（重新请求确认）").click()
            await page.click("#approval button:first-of-type")
            await done()
            await page.wait_for_selector("#companion[data-state=idle]")
            assert not (Store(root).workspace / "timeout.txt").exists()
            await send("/命令 rm")
            await done()
            await page.wait_for_selector("#companion[data-state=idle]")
            await page.click("#preferences")
            await page.click('[data-settings-group="data"]')
            await page.click("#audit")
            await page.wait_for_selector(".auditRow small")
            assert not errors, errors
            await browser.close()
            print("acceptance browser OK")
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        seed(root)
        if "--demo" in sys.argv:
            uvicorn.run(create_app(root), host="127.0.0.1", port=18766)
        else:
            asyncio.run(check(root))
