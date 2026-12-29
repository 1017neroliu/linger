"""四条功能路径的本地浏览器演练。"""

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch
import uvicorn
from playwright.async_api import async_playwright
import agent
from app import create_app
from storage import Store
from pi_bridge import workspace


async def mock(store, provider, messages, allow, **kw):
    if kw.get("response_format"):
        if kw["response_format"]["json_schema"]["name"] == "verdict":
            assert "项目日志正文" in str(messages)
            yield "text", json.dumps(dict(passed=True, reason="已核对"))
            return
        assert "项目日志正文" not in str(messages)
        yield (
            "text",
            json.dumps(
                {
                    "steps": [
                        dict(name="读取", requires=[], check="检查进展文件"),
                        dict(
                            name="报告", requires=["读取"], check="引用进展并列出风险"
                        ),
                    ]
                }
            ),
        )
        return
    if allow == {"read"}:
        name, args = "read", dict(name="进展.md")
    elif allow == {"artifact"}:
        name, args = (
            "artifact",
            dict(title="进度报告", format="md", body="项目日志正文"),
        )
    else:
        yield "text", "已整理"
        return
    yield "call", dict(id=name, function=dict(name=name, arguments=json.dumps(args)))


async def run(root, out):
    app = create_app(root)
    s = Store(root)
    key = next(iter(workspace.projects(s.root)))
    s.db.execute("INSERT INTO sessions VALUES(1,'本地索引')")
    s.db.execute("INSERT INTO pi_sessions VALUES(1,?,'example')", (key,))
    s.db.execute("UPDATE rhythm SET start=0,end=0")
    s.add(1, "user", "核验本机记忆索引的召回效果")
    s.add(1, "tool", "Pi · 已写入 memory/index.py")
    s.add(1, "assistant", "下一步：补充语义评估")
    s.db.execute(
        "INSERT INTO project_turns VALUES(1,1,?,'已返回',2,1,?)",
        (key, time.time() - 3600),
    )
    s.db.execute("INSERT INTO sessions VALUES(2,'数据架构')")
    s.add(2, "user", "青山项目采用 SQLite 保存日志")
    (s.workspace / "进展.md").write_text("项目日志正文")
    s.db.close()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome")
            page = await browser.new_page(viewport=dict(width=1366, height=890))
            page.set_default_timeout(6000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: d.accept())
            await page.goto(f"http://127.0.0.1:{port}")
            await page.get_by_text("先用默认形象", exact=True).click()

            async def click(text):
                await page.get_by_role("button", name=text, exact=True).first.click()

            async def shot(name):
                await page.wait_for_timeout(180)
                await page.screenshot(path=out / f"{name}.png")

            await page.locator("#examples .focusCard").wait_for()
            await shot("focus")
            await click("查看项目")
            await click("更新进度")
            await page.fill("article [name=decision]", "保留 SQLite 与本机向量索引")
            await page.fill("article [name=next_step]", "复测中文同义表达")
            await click("保存进度")
            await page.locator("article", has_text="已确认决定").wait_for()
            await shot("timeline")
            await click("项目图谱")
            await page.locator(".graphHub").wait_for()
            await shot("project")
            await page.click("#close")
            await click("一小时后")
            await page.locator("#examples .focusCard").wait_for(state="hidden")
            await page.evaluate('document.querySelector("#lookup").click()')
            await page.fill("article form input", "青山")
            await page.click("article form .primary")
            await click("建立关联")
            for name, value in [
                ("subject", "青山"),
                ("relation", "采用"),
                ("object", "SQLite"),
            ]:
                await page.fill(".knowledgeForm [name=" + name + "]", value)
            await click("确认关联")
            await page.locator(".graphBranch").wait_for()
            await shot("graph")
            await page.locator(".graphBranch button").first.click()
            assert "SQLite" in await page.inner_text(".graphHub")
            await page.set_viewport_size(dict(width=375, height=810))
            await shot("graph-mobile")
            assert await page.evaluate(
                "document.documentElement.scrollWidth<=innerWidth"
            )
            await page.click("#close")
            await page.set_viewport_size(dict(width=1366, height=890))
            await page.select_option("#provider", "ollama")
            await page.fill("#chat textarea", "读取进展.md，生成报告")
            await page.click("#send")
            await click("让模型规划步骤")
            await page.locator(".outlineReview", has_text="引用进展").wait_for()
            await shot("outline")
            await click("确认并执行")
            await page.locator("#approval", has_text="本次只读路径检查").locator(".primary").click()
            await page.wait_for_selector("#approval .primary")
            await page.click("#approval .primary")
            await page.wait_for_selector("#new:enabled")
            assert "已整理" in await page.inner_text("#log")
            assert not errors, errors
            await browser.close()
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as root, patch.object(agent, "model", mock):
        asyncio.run(run(root, out))
