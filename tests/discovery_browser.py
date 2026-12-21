import asyncio
import json
import tempfile

import uvicorn
from playwright.async_api import async_playwright

import agent
import discovery
from app import create_app


async def check(root):
    app = create_app(root)
    s = app.state.discovery.store
    text = "我想学摄影"
    s.db.execute("INSERT INTO sessions VALUES(1,'测试')")
    s.add(1, "user", text)
    s.configure_profile("本机备用", "ollama", "qwen", None)

    async def search(*args):
        return [dict(title="摄影入门", url="https://example.org/photo")]

    async def fetch(url):
        return "摄影入门，周末试试在公园调整快门，观察曝光效果。"

    async def fake(store, provider, messages, allow, **kw):
        assert provider == "profile:1"
        if kw["response_format"]["json_schema"]["name"] == "interests":
            yield (
                "text",
                json.dumps(
                    dict(
                        items=[
                            dict(
                                topic="摄影",
                                kind="domain",
                                source_id=1,
                                quote=text,
                                confidence="high",
                                future_date="",
                            )
                        ]
                    )
                ),
            )
        else:
            yield (
                "text",
                json.dumps(
                    dict(
                        cards=[
                            dict(
                                interest="摄影",
                                source_index=0,
                                kind="idea",
                                title="摄影入门",
                                summary="观察曝光效果",
                                quote=text,
                            )
                        ]
                    )
                ),
            )

    discovery.search_web, discovery.fetch_page, agent.model = search, fetch, fake
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        async with async_playwright() as pw:
            b = await pw.chromium.launch(channel="chrome")
            p = await b.new_page()
            p.set_default_timeout(4000)
            errors = []
            p.on("pageerror", lambda err: errors.append(str(err)))
            await p.goto(
                "http://127.0.0.1:" + str(server.servers[0].sockets[0].getsockname()[1])
            )
            await p.get_by_text("先用默认形象", exact=True).click()
            await p.click("#ideas")
            block = p.locator("#inboxView .discoveryBlock")
            await block.get_by_text("去设置").click()
            await p.check("article [name=enabled]")
            await p.select_option("article [name=provider]", "duckduckgo")
            await p.select_option("article [name=model_provider]", "profile:1")
            await p.get_by_text("保存设置", exact=True).click()
            await p.wait_for_selector("dialog[open]", state="hidden")
            await p.click("#ideas")
            await block.get_by_text("立即刷新").click()
            await p.locator("article").get_by_text("取消", exact=True).click()
            assert (await p.evaluate("api('discovery')"))["usage"]["searches"] == 0
            await block.get_by_text("立即刷新").click()
            await p.locator("article").get_by_text("批准一次", exact=True).click()
            await block.get_by_text("收藏", exact=True).click()
            await block.get_by_text("取消收藏", exact=True).wait_for()
            await block.get_by_text("展开聊聊", exact=True).click()
            await p.wait_for_function(
                "document.querySelector('#chat textarea').value.includes('摄影')"
            )
            await p.evaluate("discovery.settings()")
            assert await p.input_value("article [name=model_provider]") == "profile:1"
            await p.locator("article").get_by_text("暂停", exact=True).click()
            await p.locator("article").get_by_text("恢复", exact=True).wait_for()
            assert not (await p.evaluate("api('discovery')"))["cards"]
            await p.keyboard.press("Escape")
            # 切换会话后才返回的上传记录不能进入新会话，也不能留在资料库。
            uploaded = asyncio.Event()
            release = asyncio.Event()

            async def hold_upload(route):
                response = await route.fetch()
                uploaded.set()
                await release.wait()
                await route.fulfill(response=response)

            await p.route("**/api/attachments", hold_upload)
            await p.set_input_files(
                "#attachInput",
                {"name": "draft.txt", "mimeType": "text/plain", "buffer": b"draft"},
            )
            await asyncio.wait_for(uploaded.wait(), 5)
            await p.evaluate("openSession(1)")
            release.set()
            await p.wait_for_selector('#attach[aria-busy="false"]')
            assert await p.locator("#attachmentTray").is_hidden()
            assert not s.rows("SELECT id FROM attachments")
            assert not errors, errors
            await b.close()
            print("Discovery UI OK")
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(check(root))
