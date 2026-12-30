"""独立临时库和模型替身。浏览器只访问回环服务。"""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import uvicorn
from playwright.async_api import async_playwright

import agent
from app import create_app
from core import experience
from storage import Store


async def model(store, provider, messages, allow):
    yield "text", "简短回答" if "先讲结论" in str(messages) else "本轮详细回答"


async def check(root, out):
    store = Store(root)
    store.db.execute("INSERT INTO sessions VALUES(1,'场景测试')")
    mid = store.add(1, "user", "以后回答先讲结论")
    experience.save_preference(
        store,
        experience.Preference(scene="全局", rule="先讲结论"),
        confirmed_source=f"m{mid}",
    )
    store.db.close()
    server = uvicorn.Server(
        uvicorn.Config(create_app(root), host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            if task.done():
                await task
                raise RuntimeError("启动失败")
            await asyncio.sleep(0.05)
        url = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome")
            p = await browser.new_page(viewport=dict(width=1360, height=844))
            await p.route(
                "**/*",
                lambda route: route.continue_()
                if route.request.url.startswith(url + "/")
                else route.abort(),
            )
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.set_default_timeout(7000)
            await p.goto(url)

            def named(text):
                return p.get_by_text(text, exact=True)

            await named("先用默认形象").click()
            await p.evaluate("provider.value='ollama'")
            box = p.locator("#chat textarea")
            await box.fill("请介绍火星")
            await p.click("#send")
            await named("根据什么 · 本轮参考偏好").click()
            await p.get_by_text("来源 会话 1 · 消息 1", exact=False).first.wait_for()
            await p.screenshot(path=out / "mind-source.png")
            await named("本次例外").first.click()
            assert await box.input_value() == "本次例外 #1，"
            await box.fill(await box.input_value() + "详细介绍火星")
            await p.click("#send")
            await named("本轮详细回答").first.wait_for()
            await named("更新或忘记偏好").first.click()
            await named("编辑并更新").click()
            await p.fill("article [name=rule]", "先列摘要")
            await named("确认启用").click()
            await named("先列摘要").first.wait_for()
            await p.set_viewport_size(dict(width=390, height=844))
            await named("忘记偏好").click()
            await p.locator("#dangerConfirm", has_text="旧备份").wait_for()
            await p.screenshot(path=out / "mind-forget-mobile.png")
            assert await p.evaluate("document.documentElement.scrollWidth<=innerWidth")
            await p.click("#dangerAccept")
            await p.wait_for_function(
                "async () => !(await api('experience')).saved.length"
            )
            await p.click("#close")
            await p.evaluate("provider.value='offline'")
            await box.fill("只有差异才提醒")
            await p.click("#send")
            await named("编辑定期分析").click()
            assert await p.input_value('#schedule [name=kind]') == 'agent'
            assert await p.input_value('#schedule [name=plan]') == 'cron'
            assert await p.is_checked('#schedule [name=quiet]')
            assert await p.input_value('#schedule [name=text]') == '只有差异才提醒'
            assert await p.evaluate("async () => !(await api('jobs')).length")
            await p.screenshot(path=out/"mind-changes-mobile.png")
            assert not errors, errors
            await browser.close()
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    out = Path(os.environ["LINGER_DATA"])
    with TemporaryDirectory(dir=out) as temp, patch.object(agent, "model", model):
        asyncio.run(check(Path(temp), out))
    print("Chrome 来源、单轮例外、更新、忘记、移动宽度通过", out)
