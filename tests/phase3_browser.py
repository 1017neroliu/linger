"""临时服务，使用可复现的模型和网页响应验证并行联网审批。"""

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import uvicorn
from playwright.async_api import async_playwright

import agent
import tools
from app import create_app


async def check(root, out):
    app = create_app(root)
    store = app.state.discovery.store
    calls = []
    reads = []
    url = "https://example.org/pottery"

    async def execute(store, tool, args):
        reads.append(tool)
        if tool == "search":
            return tools.SearchResults([("陶艺资料", url)])
        assert tool == "fetch" and args["url"] == url
        return "合成来源，釉料效果受烧制温度影响。"

    async def model(store, provider, messages, allow, **kwargs):
        calls.append(len(messages))
        if not kwargs:
            assert not allow and str(messages).count("合成来源") == 2
            yield "text", "复核结论：两份资料引用同一来源，需独立验证烧制温度。"
        elif len(messages) < 6:
            assert allow == {"search", "fetch"}
            name, args = (
                ("search", dict(query="陶艺"))
                if len(messages) == 2
                else ("fetch", dict(url=url))
            )
            yield (
                "call",
                dict(id=name, function=dict(name=name, arguments=json.dumps(args))),
            )
        else:
            yield "text", "未复核子结论"

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            if task.done():
                await task
            await asyncio.sleep(0.05)
        with patch.object(agent, "model", model), patch.object(
            tools, "execute", execute
        ):
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(channel="chrome")
                page = await browser.new_page(viewport=dict(width=1360, height=960))
                page.set_default_timeout(9000)
                errors = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                await page.goto(
                    "http://127.0.0.1:"
                    + str(server.servers[0].sockets[0].getsockname()[1])
                )
                await page.wait_for_selector("#examples button")
                await page.select_option("#provider", "ollama")
                for accept in [False, True]:
                    await page.fill(
                        "#chat textarea", "并行分析最新陶艺资料，保存为报告"
                    )
                    await page.click("#send")
                    box = page.locator("#approval")
                    await box.get_by_text(
                        "授权子任务读取公开网页", exact=False
                    ).wait_for()
                    assert not calls and not reads
                    assert "独立审查风险" in await box.inner_text()
                    await page.screenshot(path=out / "approval.png")
                    await box.locator(
                        ".primary" if accept else "button:not(.primary)"
                    ).click()
                    if not accept:
                        await page.wait_for_function("()=>!controller")
                        assert not calls and not reads
                await box.get_by_text("保存到本次对话和产物库", exact=False).wait_for()
                assert not store.rows("SELECT * FROM drafts")
                assert "未复核子结论" not in await page.inner_text("#log")
                await page.screenshot(path=out / "review.png")
                await box.locator(".primary").click()
                await page.wait_for_function("()=>!controller")
                assert (
                    len(calls) == 7
                    and reads.count("search") == reads.count("fetch") == 2
                )
                assert len(store.rows("SELECT * FROM drafts")) == 1 and not errors
                assert "复核结论" in await page.inner_text("#log")
                await page.screenshot(path=out / "delivery.png")
                await page.fill("#chat textarea", "后台分析最新陶艺资料")
                await page.click("#send")
                checkbox = box.locator("[name=unattended]")
                await checkbox.wait_for()
                assert not await checkbox.is_checked()
                await checkbox.check()
                await page.screenshot(path=out / "background.png")
                await box.locator(".primary").click()
                await page.wait_for_function("()=>!controller")
                await page.reload()
                await page.wait_for_selector("#log .assistant")
                await page.wait_for_function(
                    "async()=> (await api('executions')).some(r=>r.mode==='后台分析' && r.state==='已完成')"
                )
                await page.evaluate("executionHistory()")
                assert "后台分析 · 已完成" in await page.inner_text("article"), (
                    await page.inner_text("article"),
                    errors,
                )
                await page.locator(
                    "article .sheet strong", has_text="后台分析"
                ).first.wait_for()
                await page.screenshot(path=out / "history.png")
                assert len(store.rows("SELECT * FROM drafts")) == 1 and not errors
                await browser.close()
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(check(root, Path(sys.argv[1])))
    print("Phase 3 UI OK")
