"""长对话、流式追加和审批时只滚动消息区，输入框始终在视口内。"""

import asyncio
import sys
import tempfile
from pathlib import Path

import uvicorn
from playwright.async_api import async_playwright

from app import create_app
from storage import Store


async def check(root, out):
    store = Store(root)
    store.db.execute("INSERT INTO sessions VALUES(1,'长对话测试')")
    with store.db:
        store.db.execute("BEGIN")
        for i in range(80):
            store.add(1, "user", f"第 {i + 1} 轮 · 项目进展如何？")
            store.add(
                1,
                "assistant",
                "已核对本周记录。下一步需要总结测试结果，并记录尚未解决的问题。",
            )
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
            page = await browser.new_page()
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(f"http://127.0.0.1:{port}")
            await page.get_by_text("先用默认形象", exact=True).click()
            await page.evaluate("openSession(1)")
            await page.wait_for_selector("#log .assistant")
            await page.evaluate("""() => {
                window.layout=()=>{
                  const rect=sel=>document.querySelector(sel).getBoundingClientRect();
                  const list=document.querySelector('#conversation');
                  if(document.documentElement.scrollHeight>innerHeight+1 || window.scrollY || rect('#send').bottom>innerHeight+1 || rect('#chat textarea').top<0 || !list.clientHeight || list.scrollHeight<innerHeight*3)throw Error('视口溢出或消息区域尺寸异常');
                  return rect('#chat textarea').top;
                };
            }""")
            for theme in ["studio", "geek", "armor", "ink"]:
                for w, h in [(1366, 768), (375, 810), (375, 568), (812, 375)]:
                    await page.set_viewport_size(dict(width=w, height=h))
                    await page.evaluate(
                        "theme=>{ document.documentElement.dataset.theme=theme; scroll(); }",
                        theme,
                    )
                    await page.wait_for_timeout(300)
                    top = await page.evaluate("layout()")
                    await page.evaluate("""()=>{
                        window.reply=streamReply();reply.append('正在核对…');
                        document.querySelector('#conversation').scrollTop=200;
                    }""")
                    await page.locator("#latestMessage").wait_for()
                    await page.evaluate("""()=>{
                      reply.append('新增内容。'.repeat(800));reply.finish();
                      message('tool','执行回执 · 任务完成');
                    }""")
                    await page.wait_for_timeout(130)
                    assert (
                        await page.evaluate(
                            "document.querySelector('#conversation').scrollTop"
                        )
                        == 200
                    )
                    assert abs(await page.evaluate("layout()") - top) < 1
                    await page.click("#latestMessage")
                    await page.wait_for_function(
                        "conversation.scrollHeight-conversation.clientHeight-conversation.scrollTop<2"
                    )
                    if theme == "geek" and h in (768, 810):
                        await page.screenshot(path=out / f"chat-{w}.png")
                    await page.evaluate("""()=>{
                      document.querySelector('#progress').textContent='等待确认';
                      approval({tool:'write',args:{name:'报告.md',content:'测试内容。\\n'.repeat(500)}});
                    }""")
                    await page.wait_for_timeout(100)
                    assert abs(await page.evaluate("layout()") - top) < 1
                    await page.locator(
                        "#approval .primary"
                    ).scroll_into_view_if_needed()
                    assert abs(await page.evaluate("layout()") - top) < 1
                    await page.evaluate(
                        "approval(null);document.querySelector('#progress').textContent=''"
                    )
                    print(theme, w, h, "OK", flush=True)
            assert not errors, errors
            await browser.close()
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(check(root, out))
