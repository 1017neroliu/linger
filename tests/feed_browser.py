"""临时资料库、模型协议夹具和本地页面响应，只验证交互，不代替用户盲测。"""

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path
import uvicorn
from playwright.async_api import async_playwright
import agent
import studio
from app import create_app
from storage import Store, atomic


async def check(root, out):
    app = create_app(root)
    s = Store(root)
    s.configure("openai", "gpt-astra", "synthetic-test-secret")
    db = s.db
    db.execute("INSERT INTO sessions VALUES(1,'[test] 协议记录')")
    s.add(1, "user", "原始正文")
    s.add(1, "assistant", "已答复")
    db.execute("INSERT INTO goals VALUES(1,1,'协议目标','测试步骤',0)")
    db.execute("INSERT INTO drafts VALUES(1,1,'产物排版核验','md',1)")
    studio.save_version(
        s,
        1,
        0,
        "下一步：核对结果\n\n$$E=mc^2$$\n\n```mermaid\nflowchart LR\n A[输入] --> B[输出]\n```",
        "",
    )
    db.execute("UPDATE rhythm SET cap=0")
    db.execute(
        "INSERT INTO jobs(sid,kind,text,status,due) VALUES(1,'reminder','协议提醒','完成',?)",
        (time.time() + 5,),
    )
    atomic(s.memory / "USER.md", "测试依据甲\n测试依据乙\n测试依据丙")
    versions = iter(["v1", "v2"])
    studio.webpage = lambda *a, **kw: "<body><p>" + next(versions) + "</p></body>"
    answers = []
    empty = asyncio.Event()
    paused = asyncio.Event()
    cancelled = asyncio.Event()

    async def reply(store, provider, messages, allow, **kw):
        if "response_format" in kw:
            assert not allow
            if paused.is_set():
                try:
                    await asyncio.sleep(30)
                finally:
                    cancelled.set()
            yield (
                "text",
                json.dumps(
                    dict(
                        items=[
                            dict(
                                index=i,
                                title="协议建议 " + chr(65 + i),
                                topic="同类测试"
                                if i in (1, 2)
                                else "独立分组" + chr(65 + i),
                                value="检查这条记录的关联结果。",
                                minutes=6,
                            )
                            for i in range(4)
                        ]
                    )
                ),
            )
            return
        if not empty.is_set():
            empty.set()
            return
        text = messages[-1]["content"]
        answers.append(text)
        if messages[-1]["role"] == "tool":
            yield "text", "巡检已创建"
            return
        if text == "触发审批":
            name = "watch"
            args = dict(
                title="页面变化测试", url="https://example.org/", when="0 8 * * *"
            )
        elif len(answers) <= 4:
            kind = ["single", "multiple", "range", "confirm"][len(answers) - 1]
            name = "decision"
            args = dict(
                question="选择测试 · " + kind,
                kind=kind,
                options=["选项甲", "选项乙"] if kind in ("single", "multiple") else [],
                value=4,
                low=0,
                high=10,
                step=0.5,
                unit="项",
            )
        else:
            yield "text", "已收到自由输入"
            return
        yield (
            "call",
            dict(
                id="card",
                type="function",
                function=dict(name=name, arguments=json.dumps(args)),
            ),
        )

    agent.model = reply
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        async with async_playwright() as pw:
            b = await pw.chromium.launch(channel="chrome")
            p = await b.new_page(viewport={"width": 1440, "height": 980})
            p.set_default_timeout(6000)
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.on(
                "console",
                lambda m: print(m.text[:200], flush=True)
                if m.type == "error"
                else None,
            )
            await p.goto(f"http://127.0.0.1:{port}")
            await p.get_by_text("先用默认形象", exact=True).click()
            await p.select_option("#provider", "openai")

            async def shot(name):
                await p.wait_for_timeout(250)
                await p.screenshot(path=out / f"{name}.png")
                print(name, flush=True)

            async def wait_for(expr):
                for _ in range(100):
                    if await p.evaluate(expr):
                        return
                    await asyncio.sleep(0.05)
                raise AssertionError(expr)

            async def send(text):
                await p.fill("#chat textarea", text)
                await p.click("#send")
                await p.wait_for_selector("#new:enabled")

            await p.locator("#examples").get_by_text("生成建议").click()
            await p.click("article .primary")
            await p.locator("#examples").get_by_text("协议建议 A").wait_for()
            rail = await p.inner_text("#today")
            assert "协议目标" in rail and "协议提醒" not in rail
            assert "协议提醒" in await p.inner_text("#examples .dailyText")
            assert not await p.locator("#today .idea").count()
            assert await p.locator("#examples .idea").count() == 1
            await p.locator('.ideaGeneration [role="status"]', has_text="已生成 4 条").wait_for()
            assert p.url.endswith("#ideas")
            assert await p.locator(".allIdeas .idea").count() == 3
            await p.get_by_text("查看其余 1 条点子", exact=True).click()
            assert await p.locator(".allIdeas .idea").count() == 4
            await p.get_by_text("收起更多点子", exact=True).click()
            await p.keyboard.press("Escape")
            await p.locator("#examples .idea summary").first.click()
            assert (
                "核对结果"
                in await p.locator("#examples .idea details").first.inner_text()
            )
            await shot("01-home")
            paused.set()
            await p.locator("#examples .feedHead").get_by_text("换一批").click()
            await p.click("article .primary")
            await p.wait_for_selector(".ideaGeneration progress:not([value])")
            await wait_for("!document.querySelector('.ideaElapsed').textContent.includes(' 0 秒')")
            await shot("01-progress")
            await p.keyboard.press("Escape")
            await p.locator("#examples").get_by_text("查看生成进度").click()
            await p.locator(".ideaGeneration").get_by_text("取消生成").click()
            await asyncio.wait_for(cancelled.wait(), 3)
            await p.locator(".ideaGeneration", has_text="已停止等待").wait_for()
            assert not await p.locator(".ideaGeneration progress").count()
            await shot("01-stopped")
            paused.clear()
            await p.set_viewport_size({"width": 390, "height": 844})
            await p.route("**/api/ideas/generate", lambda route: route.fulfill(
                status=502, json={"detail": "模型暂时不可用"}
            ), times=1)
            await p.locator(".ideaGeneration .primary").click()
            await p.click("article .primary")
            await p.locator(".ideaGeneration", has_text="模型暂时不可用").wait_for()
            assert await p.evaluate("document.querySelector('#inboxView').scrollWidth <= innerWidth")
            await p.locator(".ideaGeneration").get_by_text("重新生成").click()
            await p.click("article .primary")
            await p.locator(".ideaGeneration", has_text="这次没有新的建议").wait_for()
            await p.set_viewport_size({"width": 1440, "height": 980})
            await p.click("#ideas")
            await p.locator(".allIdeas .idea").nth(1).get_by_text("不感兴趣").click()
            await wait_for("document.querySelectorAll('.allIdeas .idea').length===2")
            assert "协议建议 D" in await p.inner_text(".allIdeas")
            await p.keyboard.press("Escape")
            await shot("02-feedback")
            await (
                p.locator("#examples .idea")
                .first.get_by_text("开始", exact=True)
                .click()
            )
            await p.click("article .primary")
            await p.wait_for_selector(".decisionCard")
            await shot("03-single")
            await p.fill("#chat textarea", "草稿")
            await p.get_by_text("选项乙", exact=True).click()
            assert (
                "草稿" in await p.inner_text("#log .error")
                and await p.input_value("#chat textarea") == "草稿"
            )
            await p.fill("#chat textarea", "")
            await p.get_by_text("选项乙", exact=True).click()
            await p.wait_for_selector(".decisionCard label")
            assert await p.get_by_text("选项乙", exact=True).first.is_disabled()
            await p.locator(".decisionCard label input").first.check()
            await shot("04-multiple")
            await p.get_by_text("发送选择", exact=True).last.click()
            await p.wait_for_selector(".decisionCard input[type=range]")
            await p.press(".decisionCard input[type=range]", "ArrowRight")
            await shot("05-range")
            await p.get_by_text("发送选择", exact=True).last.click()
            await p.get_by_text("确认", exact=True).wait_for()
            await shot("06-free")
            await send("自由回答")
            assert (
                answers[1:] == ["选项乙", "选项甲", "4.5项", "自由回答"]
                and "核对结果" in answers[0]
            )
            await p.fill("#chat textarea", "触发审批")
            await p.click("#send")
            await p.wait_for_selector("#approval .primary")
            await shot("07-approval")
            await p.click("#approval .primary")
            await p.wait_for_selector("#new:enabled")
            await wait_for("async()=> (await api('studio')).watches[0]?.runs===1")
            before = s.rows("SELECT * FROM messages")
            await p.evaluate(
                "async()=>api('watches/'+(await api('studio')).watches[0].id+'/run',{})"
            )
            await wait_for("async()=> (await api('studio')).watches[0]?.runs===2")
            assert before == s.rows("SELECT * FROM messages")
            await p.click("#inbox")
            await p.locator(".entryTitle", has_text="页面变化测试").click()
            await p.wait_for_selector(".entryBody")
            await shot("08-inbox")
            await p.click("#inboxView .feedHead button:last-child")
            db.execute("UPDATE activity_items SET seen=1")
            s.notify(0, "形象设计", "测试动态一", "1")
            s.notify(0, "形象设计", "测试动态二", "2")
            await p.evaluate("daily.sync()")
            await p.locator("#today", has_text="2 条待处理动态").wait_for()
            assert (await p.inner_text("#today")).count("待处理 · ") == 2
            print("pending matches", await p.inner_text("#today"), flush=True)
            await shot("08-count")
            await p.evaluate(
                r"""()=>message('assistant','```mermaid\nflowchart LR\n A[输入] --> B[输出]\n```')"""
            )
            await p.frame_locator("#log iframe").locator("#plot svg").wait_for()
            await p.wait_for_timeout(350)
            frame = p.frame_locator("#log iframe")
            metrics = await frame.locator("#plot svg").evaluate(
                "(el)=>[innerHeight,el.getBoundingClientRect().height,el.getBoundingClientRect().left+el.getBoundingClientRect().width/2-innerWidth/2]"
            )
            print("mermaid dimensions", metrics, flush=True)
            assert abs(metrics[2]) < 2 and 0 <= metrics[0] - metrics[1] < 30
            await p.get_by_role("button", name="全屏查看流程图").click()
            await p.wait_for_selector("#diagramViewer[open]")
            await p.locator('#diagramViewer [data-diagram-action="zoom-in"]').click()
            assert await p.locator("#diagramViewer [data-diagram-zoom]").text_content() == "125%"
            await p.locator('#diagramViewer [data-diagram-action="fit"]').click()
            assert await p.locator("#diagramViewer [data-diagram-zoom]").text_content() == "100%"
            await p.keyboard.press("Escape")
            await p.wait_for_selector("#diagramViewer[open]", state="hidden")
            await shot("09-chat")
            await p.evaluate("showDraft(1)")
            await p.get_by_text("并排查看").click()
            await p.wait_for_selector("#sideDraft .katex")
            await p.frame_locator("#sideDraft iframe").locator("#plot svg").wait_for()
            await shot("09-preview")
            await p.evaluate(
                r"""()=>renderArtifact(document.querySelector('#sideDraft .preview'),'```mermaid\nflowchart LR\n A[Input --> B[Output]\n```')"""
            )
            await p.frame_locator("#sideDraft iframe").locator("#plot ol").wait_for()
            await shot("09-fallback")
            await p.click("#sideDraft .feedHead button")
            await p.fill("#searchSessions", "[test]")
            await p.click(".sessionItem button:last-child")
            await shot("10-manage")
            await p.get_by_text("置顶", exact=True).click()
            await p.locator("nav button", has_text="置顶").first.wait_for()
            await p.click("#cleanTests")
            await p.locator(".archiveChoices input[value='1']").check()
            await shot("10-selection")
            await p.get_by_text("归档所选", exact=True).click()
            await p.locator(".archiveStatus", has_text="确认归档 1 条").wait_for()
            await shot("10-confirm")
            await p.locator("article").get_by_text("取消", exact=True).click()
            assert not s.rows(
                "SELECT sid FROM session_flags WHERE sid=1 AND archived=1"
            )
            await shot("10-cancel")
            await p.get_by_text("归档所选", exact=True).click()
            await p.get_by_text("确认归档", exact=True).click()
            await p.locator(".archiveStatus", has_text="已归档 1 条").wait_for()
            assert s.rows("SELECT sid FROM session_flags WHERE sid=1 AND archived=1")
            await shot("10-result")
            await p.locator("article").get_by_text("完成", exact=True).click()
            await p.click("#archives")
            await p.locator("nav button", has_text="协议记录").first.wait_for()
            await shot("10-archive")
            await p.click("#new")
            await p.set_viewport_size({"width": 375, "height": 810})
            await shot("11-mobile")
            assert await p.evaluate("document.documentElement.scrollWidth<=innerWidth")
            assert not errors, errors
            await b.close()
    finally:
        server.should_exit = True
        await task


async def real_agenda(root, out):
    from test_agenda_http import server

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="chrome")
        page = await browser.new_page(viewport={"width": 1440, "height": 980})
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        for first in (True, False):
            async with server(root) as url:
                await page.goto(url)
                if first:
                    await page.get_by_text("先用默认形象", exact=True).click()
                    await page.wait_for_selector("#examples .dailyText")
                    await page.evaluate("planner(true)")
                    assert await page.locator("#schedule [name=quiet]").is_disabled()
                    await page.select_option("#schedule [name=kind]", "agent")
                    await page.select_option("#schedule [name=plan]", "cron")
                    await page.check("#schedule [name=quiet]")
                    await page.select_option("#schedule [name=kind]", "reminder")
                    assert not await page.is_checked("#schedule [name=quiet]")
                    await page.select_option("#schedule [name=plan]", "now")
                    await page.fill("#schedule textarea", "真实入箱核验")
                    async with page.expect_response(
                        lambda r: r.url.endswith("/api/jobs")
                        and r.request.method == "POST"
                    ) as created:
                        await page.click("#schedule button")
                    assert (await created.value).ok
                    await page.locator("#taskRows", has_text="提醒 · 完成").wait_for()
                    await page.reload()
                summary = page.locator(
                    "#examples .dailyText", has_text="真实入箱核验（已入箱）"
                )
                await summary.wait_for()
                assert "真实入箱核验（已入箱）" not in await page.inner_text("#today")
                data = await page.evaluate('api("today")')
                assert (
                    len(data["reminders"]) == 1 and data["reminders"][0]["activity_id"]
                )
                await page.screenshot(
                    path=out / ("agenda-refresh.png" if first else "agenda-restart.png")
                )
                await page.goto("about:blank")
        assert not errors, errors
        await browser.close()
        print("真实 HTTP 提醒创建、入箱、刷新和重启通过", flush=True)


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(real_agenda(root, out))
    if "--agenda-only" not in sys.argv:
        with tempfile.TemporaryDirectory() as root:
            asyncio.run(check(root, out))
