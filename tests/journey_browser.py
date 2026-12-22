"""临时库验证阶段七至十的入口，不请求外部模型。"""

import asyncio
from pathlib import Path
import tempfile
import sys
import uvicorn
from playwright.async_api import async_playwright
from app import create_app


async def check(root, out):
    server = uvicorn.Server(
        uvicorn.Config(create_app(root), host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        async with async_playwright() as pw:
            b = await pw.chromium.launch(channel="chrome")
            p = await b.new_page(viewport=dict(width=1366, height=900))
            p.set_default_timeout(6500)
            errors = []
            p.on("pageerror", lambda err: errors.append(str(err)))
            p.on("dialog", lambda d: d.accept())
            await p.goto(f"http://127.0.0.1:{port}")
            await p.get_by_text("先用默认形象", exact=True).click()
            await p.evaluate("tasks()")

            async def click(name):
                await (
                    p.locator("article")
                    .get_by_role("button", name=name, exact=True)
                    .click()
                )

            await p.evaluate('desk("预算")')
            await p.check("article [name=include_pi]")
            await p.fill("article [name=money]", "0")
            await click("保存预算")
            await p.wait_for_function(
                'async () => (await api("studio")).usage.limits.include_pi === 1'
            )
            await p.screenshot(path=out / "pi-budget.png")
            await p.evaluate("tasks()")
            await click("多步执行")
            await p.fill("article [name=goal]", "核对上次的检索方案")
            await p.check("article [name=回忆]")
            await p.check("article [name=报告]")
            await p.screenshot(path=out / "execution.png")
            await click("填入普通对话")
            assert (await p.input_value("#chat textarea")).startswith("/执行 回忆,报告")
            await p.fill("#chat textarea", "")
            await p.evaluate("tasks()")
            await click("持续研究")
            await p.fill("article [name=goal]", "本地向量索引选型")
            await p.fill(
                "article [name=urls]",
                "https://one.example.org/\nhttps://two.example.org/",
            )
            await p.select_option("article [name=provider]", "auto")
            await click("核对计划")
            await click("暂停")
            await p.get_by_text("继续", exact=True).wait_for()
            await p.screenshot(path=out / "research.png")
            await click("继续")
            await click("取消")
            await click("返回任务中心")
            await click("经验与近况")
            await click("新建偏好")
            await p.fill("article [name=rule]", "故障分析先给结论和验证依据")
            await click("确认启用")
            await click("停用")
            await p.get_by_text("重新启用", exact=True).wait_for()
            await p.set_viewport_size(dict(width=375, height=810))
            await p.wait_for_timeout(200)
            await p.screenshot(path=out / "preferences.png")
            assert await p.evaluate("document.documentElement.scrollWidth<=innerWidth")
            await click("返回任务中心")
            await click("改进与恢复")
            await p.get_by_text("暂无恢复点", exact=True).wait_for()
            await p.click("#close")
            await p.fill("#chat textarea", "今天太累了，先不弄了。")
            await p.click("#send")
            await p.locator("#log .assistant", has_text="先休息").wait_for()
            assert not errors, errors
            await b.close()
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(check(root, out))
