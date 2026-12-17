"""使用本地假模型和真实 Chrome 验证刷新后的断点续写。"""

import asyncio
import tempfile
from datetime import date, timedelta
from storage import Store
import weekend
import uvicorn
from playwright.async_api import async_playwright
import agent
from app import create_app


async def check(root):
    from pathlib import Path
    import json

    db = Store(root)
    db.db.close()
    (Path(root) / "memory" / "character.json").write_text(
        json.dumps({"c0000000000000001": {"style": "fairy"}})
    )
    calls = []

    async def fake(store, provider, messages, allow):
        calls.append(messages)
        if len(calls) == 1:
            for char in "第一部分":
                yield "text", char
                await asyncio.sleep(0.14)
            await asyncio.sleep(20)
        elif len(calls) == 2:
            assert not allow and messages[-2]["content"] == "第一部分"
            yield "text", "，第二部分"

        else:
            assert not allow and "上海出游" in messages[0]["content"]
            yield "text", "上周提到上海，后来去成了吗？"

    async def sample(city):
        assert city == "上海"
        return "模拟周末天气和活动"

    weekend.brief = sample
    agent.model = fake
    server = uvicorn.Server(
        uvicorn.Config(create_app(root), host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(channel="chrome")
            page = await browser.new_page(viewport=dict(width=1320, height=780))
            page.set_default_timeout(5000)
            await page.goto(f"http://127.0.0.1:{port}")
            await page.wait_for_selector("#examples button")
            await page.select_option("#provider", "ollama")
            await page.wait_for_selector("#actor.snowPack img.visible")
            await page.get_by_text("先用默认形象", exact=True).click()
            await page.click("#companion")
            await page.click(".faces button:nth-child(2)")
            await page.get_by_text("保存形象与称呼").click()
            await page.wait_for_selector("#rail.shown #actor .arm")
            await page.evaluate(
                """() => {
              window.taps=[];
              const run=Element.prototype.animate;
              Element.prototype.animate=function(...args){
                if(this.matches('#actor .hand'))window.taps.push(this.closest('.arm').classList.contains('left'));
                return run.apply(this,args);
              }
            }"""
            )
            await page.fill("#chat textarea", "原问题")
            await page.click("#send")
            await page.wait_for_selector(".assistant .markdown p")
            await page.get_by_text("第一部分", exact=True).first.wait_for()
            assert await page.evaluate("window.taps") == [False, True, False, True]
            await page.wait_for_timeout(440)
            assert await page.evaluate(
                "[...document.querySelectorAll('#actor .hand,#actor .sleeve')].every(n=>!n.getAnimations().length)"
            )
            await page.set_viewport_size(dict(width=375, height=760))
            await page.wait_for_selector("#orb[data-state=typing]")
            await page.reload()
            await page.click("#menu")
            await page.click("#companion")
            await page.get_by_text("原问题 · 4 字").click()
            await page.wait_for_selector(".partial")
            page.on("dialog", lambda d: d.accept())
            await page.get_by_text("继续生成", exact=True).click()
            await page.get_by_text("第一部分，第二部分", exact=True).wait_for()
            assert len(calls) == 2
            assert (
                await page.locator("#log .assistant").count() == 1
                and await page.locator("#log .user").count() == 1
            )
            assert await page.evaluate("document.documentElement.scrollWidth<=375")
            store = Store(root)
            store.db.execute("INSERT INTO sessions VALUES(100,'历史')")
            mid = store.add(100, "user", "上海周末游玩攻略")
            store.db.execute(
                "UPDATE message_time SET created=? WHERE id=?",
                (
                    (date.today() - timedelta(days=7)).isoformat() + "T10:00:00+08:00",
                    mid,
                ),
            )
            store.db.close()
            await page.click("#menu")
            await page.click("#new")
            await page.fill("#chat textarea", "hi")
            await page.click("#send")
            await page.get_by_text("看看上海这周末有什么").click()
            await page.get_by_text("模拟周末天气和活动").wait_for()
            await page.get_by_text("每周五提醒我").click()
            await page.get_by_text("已开启周五提醒").wait_for()
            await page.click("#menu")
            await page.click("#inbox")
            await page.locator(".switches").get_by_text("巡检").click()
            await page.select_option("[name=source]", "weekend")
            await page.select_option("[name=city]", "上海")
            assert await page.input_value("[name=cron]") == "0 17 * * 5"
            await browser.close()
            print("stream resume OK")
    finally:
        server.should_exit = True
        await task


with tempfile.TemporaryDirectory() as root:
    asyncio.run(check(root))
