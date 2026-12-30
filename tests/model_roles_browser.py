"""隔离数据库，验证用途选择和记忆登记。模型返回为测试数据。"""

import asyncio
import json
import tempfile
from unittest.mock import patch

import uvicorn
from playwright.async_api import async_playwright

import agent
from app import create_app
from test_report_sources import seed
from storage import Store, atomic


async def check(root):
    app = create_app(root)
    store = Store(root)
    seed(store)
    atomic(store.memory / "USER.md", "周报先写结论")
    store.configure_profile("记忆小模型", "ollama", "small", None)
    store.configure_profile("本机向量", "ollama", "bge-m3", None)
    store.configure_profile("旗舰模型", "ollama", "expert", None)
    calls = []

    async def fake(s, provider, messages, allow, **kw):
        if kw.get("probe"):
            yield "text", "OK"
            return
        if "response_format" not in kw:
            calls.append(provider)
            yield "text", "已由所选模型回答"
            return
        assert not allow and messages[-1]["content"] == "周报先写结论"
        calls.append(provider)
        yield (
            "text",
            json.dumps(
                dict(
                    summary="周报先写结论",
                    subject="周报",
                    scope="写作",
                    attribute="结构",
                    kind="偏好",
                )
            ),
        )

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            if task.done():
                await task
                raise RuntimeError("服务未启动")
            await asyncio.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        with patch.object(agent, "model", fake):
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(channel="chrome")
                p = await browser.new_page(viewport=dict(width=1300, height=900))
                p.set_default_timeout(10000)
                errors = []
                p.on("pageerror", lambda exc: errors.append(str(exc)))
                await p.goto(f"http://127.0.0.1:{port}/")
                await p.wait_for_selector("#examples button", state="attached")
                await p.click("#inbox")
                await p.locator(".sourceReviews .sheet button").first.click()
                await p.locator(".reportSources summary").click()
                assert "摘录已变化" in await p.inner_text(".reportSources")
                await p.click("#close")
                await p.click("#inbox")
                await (
                    p.locator(".sourceReviews")
                    .get_by_text("已核对", exact=True)
                    .click()
                )
                await p.get_by_text("研究来源变化 · 0 项待核对").click()
                await p.get_by_text("已处理和稍后核对").click()
                await (
                    p.locator(".sourceReviews").get_by_text("恢复", exact=True).click()
                )
                await p.get_by_text("研究来源变化 · 1 项待核对").wait_for()
                await (
                    p.locator("#inboxView")
                    .get_by_text("关闭", exact=True)
                    .first.click()
                )
                await p.click("#preferences")
                await p.click("[data-settings-group=models]")
                await p.click("#modelRoles")
                for key, model in [
                    ("main", "ollama"),
                    ("router", "rules"),
                    ("fast", "profile:1"),
                    ("expert", "profile:3"),
                    ("mem", "profile:1"),
                    ("embed", "profile:2"),
                ]:
                    await p.select_option(f".roleForm [name={key}]", model)
                await p.get_by_text("模型能力实测", exact=True).click()
                await p.get_by_text("测试聊天", exact=True).click()
                await p.get_by_text("开始测试", exact=True).click()
                await p.get_by_text("聊天 · 通过", exact=True).wait_for()
                await p.locator(".roleForm").get_by_label("长对话自动精简").check()
                await p.click(".roleForm button.primary")
                await p.get_by_text("确认分配", exact=True).click()
                await p.get_by_text("允许并保存", exact=True).click()
                await p.wait_for_function(
                    '()=>document.querySelector(".roleForm .profileReport").textContent.includes("已保存")'
                )
                assert await p.input_value("#provider") == "ollama"
                await p.set_viewport_size(dict(width=360, height=800))
                assert await p.evaluate(
                    '()=>[...document.querySelectorAll("article,.roleRow,.roleForm")].every(e=>e.scrollWidth<=e.clientWidth)'
                )
                await p.set_viewport_size(dict(width=1300, height=900))
                await p.locator("article").get_by_text("检索记忆", exact=True).click()
                await p.get_by_placeholder("搜索历史发言和 Markdown 记忆").fill("周报")
                await p.get_by_role("button", name="检索", exact=True).click()
                button = p.get_by_text("提取摘要与事实", exact=True)
                await button.click()
                await p.click("#dangerCancel")
                assert not calls
                await button.click()
                await p.click("#dangerAccept")
                assert await p.input_value(".factForm [name=subject]") == "周报"
                assert calls == ["profile:1"] and not store.rows(
                    "SELECT * FROM memory_facts"
                )
                await p.get_by_text("确认登记", exact=True).click()
                await p.wait_for_selector(".factForm", state="detached")
                assert store.rows("SELECT subject FROM memory_facts") == [
                    {"subject": "周报"}
                ]
                await p.click("#close")
                await p.select_option("#provider", "offline")
                await p.fill("#chat textarea", "/时间")
                await p.click("#send")
                await p.wait_for_function("()=>sid>0 && !controller")
                await p.fill("#chat textarea", "/写入 demo.md 仅测试")
                await p.click("#send")
                await p.click("#approval .primary")
                await p.wait_for_function("()=>!controller")
                await p.evaluate('()=>document.querySelector("#audit").click()')
                await p.get_by_text("本地操作回执", exact=False).click()
                await p.get_by_text("只读核对文件", exact=True).click()
                await p.get_by_text("当前内容与批准稿一致", exact=False).wait_for()
                await p.click("#close")
                old = await p.evaluate("()=>sid")
                await p.click("#new")
                assert await p.input_value("#provider") == "ollama"
                assert await p.get_attribute("#autoModel", "aria-pressed") == "true"
                await p.set_viewport_size(dict(width=360, height=800))
                assert await p.evaluate(
                    '()=>document.querySelector("header").scrollWidth<=document.querySelector("header").clientWidth'
                )
                await p.set_viewport_size(dict(width=1300, height=900))
                calls.clear()
                for text, expected in [
                    ("请翻译成英文：小鸟", "profile:1"),
                    ("深入分析几种方案", "profile:3"),
                ]:
                    await p.fill("#chat textarea", text)
                    await p.click("#send")
                    await p.wait_for_function("()=>sid>0 && !controller")
                    assert calls.pop() == expected
                    assert (
                        await p.evaluate(
                            'async()=> (await api("history/"+sid)).at(-1).provider'
                        )
                        == expected
                    )
                assert "模型路由 · 旗舰" in await p.inner_text("#log")
                routed = await p.evaluate("()=>sid")
                await p.select_option("#provider", "profile:1")
                assert await p.get_attribute("#autoModel", "aria-pressed") == "false"
                await p.click("#autoModel")
                assert await p.input_value("#provider") == "ollama"
                await p.evaluate("id=>openSession(id)", old)
                assert await p.input_value("#provider") == "offline"
                assert await p.get_attribute("#autoModel", "aria-pressed") == "false"
                await p.evaluate("id=>openSession(id)", routed)
                assert await p.get_attribute("#autoModel", "aria-pressed") == "true"
                assert not errors, errors
                await browser.close()
    finally:
        server.should_exit = True
        await task
        store.db.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(check(tmp))
