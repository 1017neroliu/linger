"""使用本地协议夹具，从多步执行表单提交并核对实际文件与任务记录。"""

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import uvicorn
from playwright.async_api import async_playwright

import agent
from app import create_app
from storage import Store


async def model(store, provider, messages, allow):
    if allow == {"read"}:
        name, args = "read", {"name": "进度.md"}
    elif allow == {"write"}:
        assert "项目检查完成" in messages[-1]["content"]
        target = (
            "汇总.md"
            if any(
                "汇总.md" in m.get("content", "")
                for m in messages
                if m["role"] == "user"
            )
            else "摘要.md"
        )
        name, args = "write", dict(name=target, content="完成了项目检查。")
    else:
        assert not allow
        yield "text", "已保存摘要。"
        return
    yield "call", dict(id=name, function=dict(name=name, arguments=json.dumps(args)))


async def check(root, out):
    store = Store(root)
    (store.workspace / "进度.md").write_text("项目检查完成")
    store.db.execute("INSERT INTO sessions VALUES(8,'之前的项目')")
    from pi_bridge import workspace

    key = next(
        k for k, v in workspace.projects(store.root).items() if v == workspace.BASE
    )
    store.db.execute("INSERT INTO pi_sessions VALUES(8,?,'old')", (key,))
    store.add(8, "tool", "Pi · 已写入 memory/context.py")
    store.db.close()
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
            p = await browser.new_page(viewport=dict(width=1260, height=900))
            errors = []
            p.on("pageerror", lambda err: errors.append(str(err)))
            p.set_default_timeout(6500)
            await p.goto(f"http://127.0.0.1:{port}")
            await p.get_by_text("先用默认形象", exact=True).click()
            await p.select_option("#provider", "ollama")
            await p.evaluate("tasks()")
            await p.get_by_text("多步执行", exact=True).click()
            await p.fill("[name=goal]", "读进度文件，提炼一句话摘要")
            await p.check("article [name=写入]")
            await p.fill("article [name=destination]", "摘要.md")
            await p.check("article [name=file]")
            await p.get_by_text("填入普通对话", exact=True).click()
            await p.click("#send")
            await p.locator("#approval", has_text="本次只读路径检查").locator(".primary").click()
            await p.locator("#approval", has_text="摘要.md").wait_for()
            assert not (store.workspace / "摘要.md").exists()
            await p.click("#approval .primary")
            await p.wait_for_selector("#new:enabled")
            assert (store.workspace / "摘要.md").read_text() == "完成了项目检查。"
            await p.fill("#chat textarea", "读进度.md，整理成摘要并写入汇总.md")
            await p.click("#send")
            await p.get_by_text("核对执行计划", exact=True).wait_for()
            await p.get_by_text("确认并执行", exact=True).wait_for()
            assert await p.is_checked('article [name=file][value="进度.md"]')
            assert await p.input_value("article [name=destination]") == "汇总.md"
            await p.screenshot(path=out / "natural.png")
            await p.click("#close")
            assert not (store.workspace / "汇总.md").exists()
            await p.click("#send")
            await p.get_by_text("确认并执行", exact=True).click()
            await p.locator("#approval", has_text="本次只读路径检查").locator(".primary").click()
            await p.locator("#approval", has_text="汇总.md").wait_for()
            await p.locator("#approval").get_by_text("拒绝", exact=True).click()
            await p.wait_for_selector("#new:enabled")
            assert not (store.workspace / "汇总.md").exists()
            await p.evaluate("tasks()")
            await p.locator("article").get_by_text("执行记录", exact=True).click()
            await p.locator("article").get_by_text("接续未完成步骤", exact=True).click()
            await p.get_by_text("确认并执行", exact=True).wait_for()
            assert await p.input_value("article [name=destination]") == "汇总.md"
            await p.screenshot(path=out / "continuation.png")
            await p.get_by_text("确认并执行", exact=True).click()
            await p.locator("#approval", has_text="本次只读路径检查").locator(".primary").click()
            await p.locator("#approval", has_text="汇总.md").wait_for()
            await p.click("#approval .primary")
            await p.wait_for_selector("#new:enabled")
            assert (store.workspace / "汇总.md").read_text() == "完成了项目检查。"
            await p.fill("#chat textarea", "/项目 检查记忆模块")
            await p.click("#send")
            await p.get_by_text("继续到 Pi 审批", exact=True).wait_for()
            box = p.locator(".handoffEntry", has_text="memory/context.py")
            assert not await box.locator("input").is_checked()
            await box.click()
            await p.get_by_text("已选 1 / 4 条", exact=True).wait_for()
            await p.screenshot(path=out / "handoff.png")
            await p.get_by_text("返回编辑", exact=True).click()
            assert await p.input_value("#chat textarea") == "/项目 检查记忆模块"
            await p.fill("#chat textarea", "")
            await p.evaluate("tasks()")
            await p.locator("article").get_by_text("执行记录", exact=True).click()
            await p.locator("article li", has_text="已写入 摘要.md").wait_for()
            await p.screenshot(path=out / "receipts.png")
            await p.set_viewport_size(dict(width=375, height=810))
            await p.wait_for_timeout(250)
            assert await p.evaluate("document.documentElement.scrollWidth<=innerWidth")
            await p.screenshot(path=out / "receipts-mobile.png")
            assert not errors, errors
            await browser.close()
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as root, patch.object(agent, "model", model):
        asyncio.run(check(root, out))
