"""离线双标签验证，浏览器使用临时上下文。"""

import asyncio
import os
from datetime import date, timedelta
from pathlib import Path
import uvicorn
from playwright.async_api import async_playwright
from app import create_app


async def main():
    root = Path(os.environ["LINGER_DATA"])
    app = create_app(root)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        async with async_playwright() as pw:
            b = await pw.chromium.launch(
                channel="chrome", args=["--disable-background-networking"]
            )
            ctx = await b.new_context(viewport=dict(width=1200, height=900))
            errors = []

            async def tab():
                p = await ctx.new_page()
                p.set_default_timeout(7000)
                p.on("pageerror", lambda e: errors.append(str(e)))
                await p.goto(f"http://127.0.0.1:{port}")
                if await p.get_by_text("先用默认形象", exact=True).count():
                    await p.get_by_text("先用默认形象", exact=True).click()
                await p.evaluate('desk("目标")')
                await p.get_by_text("只记录目标", exact=True).wait_for()
                return p

            p = await tab()
            await p.fill("article [name=title]", "浏览器验收")
            await p.fill("article [name=prompt]", "准备一次离线演示")
            await p.get_by_text("只记录目标", exact=True).click()
            await p.get_by_text("本机生成计划和初稿", exact=True).wait_for()
            q = await tab()
            await p.get_by_text("本机生成计划和初稿", exact=True).click()
            await p.get_by_text("补材料并保存新版", exact=True).wait_for()
            async with q.expect_response(
                lambda r: "/api/goals/" in r.url and r.request.method == "PATCH"
            ) as res:
                await q.get_by_text("标为完成", exact=True).click()
            assert (await res.value).status == 409
            await q.get_by_text("补材料并保存新版", exact=True).wait_for()
            await p.fill(
                "article [name=due]", (date.today() + timedelta(days=8)).isoformat()
            )
            await p.get_by_text("查看改期影响", exact=True).click()
            await p.get_by_text("拒绝变更", exact=True).wait_for()
            await p.screenshot(path=root / "goals.png")
            await p.get_by_text("拒绝变更", exact=True).click()
            await p.get_by_text("查看改期影响", exact=True).wait_for()
            await p.set_viewport_size(dict(width=390, height=820))
            await p.get_by_text("取消目标", exact=True).click()
            await p.get_by_text("重新打开", exact=True).wait_for()
            await p.get_by_text("历史版本", exact=True).click()
            await p.get_by_text("返回产物", exact=True).wait_for()
            await p.get_by_text("回到会话", exact=True).click()
            await p.locator("#conversation").get_by_text(
                "准备一次离线演示", exact=False
            ).first.wait_for()
            if not await p.is_visible("#new"):
                await p.click("#menu")
            await p.click("#new")

            async def say(text, expect):
                await p.fill("#chat textarea", text)
                await p.click("#send")
                await p.wait_for_selector("#new:enabled", state="attached")
                await p.locator("#conversation").get_by_text(
                    expect, exact=False
                ).last.wait_for()

            await say("周五给客户演示，帮我准备，别联系客户", "性能还是实施周期")
            await say("性能", "初稿可在产物页编辑")
            await say("改到下周三，性能数据还没来", "确认改期")
            await say("确认改期", "验收日 ")
            await say("上次到哪了", "可先核对初稿")
            await p.screenshot(path=root / "goals-mobile.png")
            assert await p.evaluate("document.documentElement.scrollWidth<=innerWidth")
            await say("演示取消了，谢谢", "已停止跟进")
            assert not errors, errors
            await b.close()
            print("PASS", root / "goals.png")
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    asyncio.run(main())
