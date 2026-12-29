import asyncio
import json
import sys
import tempfile
from pathlib import Path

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

    delay = asyncio.Event()

    async def search(*args):
        if not delay.is_set():
            delay.set()
            await asyncio.sleep(60)
        return [dict(title="摄影入门", url="https://example.org/photo")]

    async def fetch(url):
        return "摄影入门，周末试试在公园调整快门，观察曝光效果。"

    async def fake(store, provider, messages, allow, **kw):
        assert provider == "profile:1"
        if kw["response_format"]["json_schema"]["name"] == "search_plan":
            request = json.loads(messages[-1]["content"])
            yield (
                "text",
                json.dumps(
                    dict(
                        items=[]
                        if request["verified"]
                        else [dict(id=1, angle="practice")]
                    )
                ),
            )
        elif kw["response_format"]["json_schema"]["name"] == "interests":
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
            # 模拟旧后台仍提供新版静态页面，但没有推荐接口。
            await p.route(
                "**/api/discovery",
                lambda route: route.fulfill(status=404, json={"detail": "Not Found"}),
            )
            await p.goto(
                "http://127.0.0.1:" + str(server.servers[0].sockets[0].getsockname()[1])
            )
            await p.get_by_text("先用默认形象", exact=True).click()
            await p.click("#new")
            await p.locator(
                "#examples .discoveryHint", has_text="缺少联网推荐接口"
            ).wait_for()
            await p.fill("#chat textarea", "/时间")
            await p.click("#send")
            await p.wait_for_selector("#log .assistant:not(.partial)")
            await p.wait_for_selector("#new:enabled")
            await p.click("#inbox")
            await p.locator(
                "#inboxView .discoveryHint", has_text="缺少联网推荐接口"
            ).wait_for()
            await p.evaluate("daily.sync()")
            assert not await p.locator("#log .error, #inboxView .error").count()
            assert await p.locator("#inboxView .discoveryHint").count() == 1
            await p.unroute("**/api/discovery")
            await p.locator("#inboxView").get_by_text("重试加载").click()
            await p.locator("#inboxView .discoveryOff").wait_for()
            await p.click("#ideas")
            block = p.locator("#inboxView .discoveryBlock")
            await block.get_by_text("去设置").click()
            await p.check("article [name=enabled]")
            assert await p.input_value("article [name=provider]") == "auto"
            assert await p.input_value("article [name=content_mode]") == "mixed"
            assert await p.locator("article [name=key]").is_hidden()
            await p.select_option("article [name=provider]", "searxng")
            assert await p.locator("article [name=searxng_url]").is_visible()
            await p.select_option("article [name=provider]", "auto")
            await p.select_option("article [name=content_mode]", "news")
            assert await p.locator("article [name=model_provider]").is_hidden()
            await p.select_option("article [name=content_mode]", "personal")
            await p.select_option("article [name=model_provider]", "profile:1")
            await p.get_by_text("保存设置", exact=True).click()
            await p.wait_for_selector("dialog[open]", state="hidden")
            await p.click("#ideas")
            await block.get_by_text("立即刷新").click()
            await p.locator("article").get_by_text("取消", exact=True).click()
            assert (await p.evaluate("api('discovery')"))["usage"]["searches"] == 0
            await block.get_by_text("立即刷新").click()
            await p.locator("article").get_by_text("批准一次", exact=True).click()
            await p.wait_for_function("async()=> (await api('discovery')).interests.some(i=>i.status==='pending')")
            await p.evaluate("api('discovery/interests/1',{action:'confirm'})")
            await block.get_by_text("立即刷新").click()
            await p.locator("article").get_by_text("批准一次", exact=True).click()
            await block.locator(".researchProgress", has_text="检索 1 次").wait_for()
            await p.keyboard.press("Escape")
            await p.click("#inbox")
            await block.get_by_text("停止生成").click()
            await block.get_by_text("已停止生成", exact=False).wait_for()
            await p.click("#ideas")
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
            quality = p.locator(".discoveryQuality")
            await quality.get_by_text("个人推荐 · 1 张", exact=True).wait_for()
            await quality.get_by_text("采纳 1 张（100%）", exact=False).wait_for()
            await quality.get_by_text("这七天没有发布卡片，暂无比率。", exact=True).wait_for()
            for width in (390, 1280):
                await p.set_viewport_size(dict(width=width, height=820))
                await quality.scroll_into_view_if_needed()
                assert await quality.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
                if len(sys.argv) > 1:
                    out = Path(sys.argv[1])
                    await quality.screenshot(path=out if width == 1280 else out.with_name('quality-mobile.png'))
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
            await p.evaluate("api('discovery/clear', {})")
            await p.click("#inbox")
            await block.get_by_text("重新分析近期对话", exact=True).click()
            await p.locator("article").get_by_text("取消", exact=True).click()
            await block.get_by_text("关注主题", exact=True).click()
            await p.fill('article [name="topic"]', "天文观测")
            await p.locator("article").get_by_text("确认关注", exact=True).click()
            await p.wait_for_selector("dialog[open]", state="hidden")
            saved = await p.evaluate("api('discovery')")
            assert saved["interests"][0]["topic"] == "天文观测"
            from memory import turn_topics
            import time
            s.add(1, "user", "表弟正在找工作")
            turn_topics.ingest(s, time.time())
            await block.get_by_text("＋ 兴趣标签", exact=True).click()
            await p.locator(".tagEditor summary", has_text="表弟找工作").click()
            await p.locator(".tagEditor details p", has_text="看看简历").wait_for()
            await p.get_by_text("移除本机候选", exact=True).click()
            await p.click("#dangerAccept")
            await p.locator(".tagEditor summary", has_text="表弟找工作").wait_for(state="detached")
            await p.fill('article [name="tags"]', "海洋生态，探戈、海洋生态")
            await p.get_by_text("保存标签", exact=True).click()
            await p.locator(".tagEditor .interestTags span", has_text="探戈").wait_for()
            assert len((await p.evaluate("api('discovery')"))["interests"]) == 3
            await p.get_by_label("移除 探戈").click()
            await p.click("#dangerAccept")
            await p.locator(".tagEditor .interestTags span", has_text="探戈").wait_for(
                state="detached"
            )
            await p.keyboard.press("Escape")
            await p.click("#new")
            await p.evaluate("""async () => {
                const state = await api('discovery');
                state.cards = Array.from({length:4}, (_,i) => ({
                    id:i+1, has_image:i===0, kind:'dynamic', topic:'本地要闻', public_news:true,
                    title:`推荐 ${i+1}`, summary:'测试正文。'.repeat(30), reason:'本地新闻',
                    url:'https://example.org/'+i, source_title:'原文', provider:'测试'
                }));
                window.testCards = state;
            }""")
            fixture = await p.evaluate("window.testCards")
            await p.route("**/api/discovery", lambda route: route.fulfill(json=fixture))
            from PIL import Image
            from io import BytesIO

            buf = BytesIO()
            Image.new("RGB", (320, 200), "#28639f").save(buf, format="JPEG")
            await p.route(
                "**/api/discovery/cards/1/cover",
                lambda route: route.fulfill(
                    body=buf.getvalue(), content_type="image/jpeg"
                ),
            )
            await p.evaluate("discovery.load()")
            home = p.locator("#examples .discoveryHome")
            cards = home.locator(".recommendationList")
            await home.get_by_text("共 4 条", exact=True).wait_for()
            await cards.locator("img.storyCover").wait_for()
            assert await cards.locator("img.storyCover").evaluate(
                "img=>img.naturalWidth===320"
            )
            for width in (1280, 390):
                await p.set_viewport_size(dict(width=width, height=820))
                assert await cards.locator(".discoveryCard").count() == 4
                assert await cards.evaluate(
                    "el=>el.scrollHeight>el.clientHeight && el.scrollWidth<=el.clientWidth+1"
                )
                await cards.evaluate("el=>el.scrollTop=el.scrollHeight")
                assert await cards.evaluate(
                    "el=>el.scrollTop>0 && el.lastElementChild.getBoundingClientRect().bottom<=el.getBoundingClientRect().bottom+1"
                )
                await home.get_by_text("展开全部", exact=True).click()
                assert await cards.evaluate("el=>el.scrollHeight<=el.clientHeight+1")
                await home.get_by_text("收起列表", exact=True).click()
            assert not errors, errors
            await b.close()
            print("Discovery UI OK")
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(check(root))
