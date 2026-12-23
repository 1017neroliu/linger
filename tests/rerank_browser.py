"""临时本机精排服务和 Chrome，验证配置、授权与真实 HTTP 请求。"""

import asyncio
import tempfile

import uvicorn
from fastapi import FastAPI
from playwright.async_api import async_playwright

from app import create_app
from storage import Store, atomic


async def check(root):
    store = Store(root)
    atomic(store.memory / "USER.md", "精排样本甲\n精排样本乙\n精排样本丙")
    mock = FastAPI()
    calls = []

    vectors = []

    @mock.post("/v1/embeddings")
    async def embed(body: dict):
        assert body["model"] == "test-embed"
        vectors.append(body["input"])
        return dict(
            data=[
                dict(
                    index=i,
                    embedding=[1, 0] if text in ("精排样本甲", "coffee") else [0, 1],
                )
                for i, text in enumerate(body["input"])
            ]
        )

    @mock.post("/v1/rerank")
    async def rank(body: dict):
        calls.append(body)
        return {
            "results": [
                {"index": i, "relevance_score": i}
                for i in range(len(body["documents"]))
            ]
        }

    servers = [
        uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
        for app in (mock, create_app(root))
    ]
    tasks = [asyncio.create_task(s.serve()) for s in servers]
    try:
        while not all(s.started for s in servers):
            assert not any(t.done() for t in tasks)
            await asyncio.sleep(0.05)
        base, url = [
            f"http://127.0.0.1:{s.servers[0].sockets[0].getsockname()[1]}"
            for s in servers
        ]
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome")
            p = await browser.new_page(viewport=dict(width=1200, height=850))
            p.set_default_timeout(7000)
            errors = []
            p.on("pageerror", lambda exc: errors.append(str(exc)))
            await p.goto(url + "/#settings/model-roles")

            async def click(label):
                await p.get_by_text(label, exact=True).click()

            await click("添加 Rerank 模型")
            assert await p.input_value("[name=profileKind]") == "rerank"
            await p.fill("[name=profileName]", "精排测试")
            await p.fill("[name=profileModel]", "test-ranker")
            await p.fill("[name=profileBase]", base + "/v1")
            await click("添加模型")
            await p.wait_for_selector(".roleForm [name=rerank]")
            assert await p.input_value(".roleForm [name=rerank]") == "rerank:1"
            assert not calls
            await click("测试重排")
            await click("开始测试")
            await p.get_by_text("测试通过，已收到有效排序。").wait_for()
            assert len(calls) == 1 and "精排样本" not in str(calls)
            await click("保存用途")
            await p.click("#dangerCancel")
            assert not store.rows("SELECT * FROM model_roles WHERE role='rerank'")
            await click("保存用途")
            await click("允许并保存")
            await p.get_by_text("用途已保存。已有对话保留原模型。").wait_for()
            await p.set_viewport_size(dict(width=360, height=800))
            assert await p.evaluate(
                '()=>[...document.querySelectorAll("article,.roleRow,.roleForm")].every(e=>e.scrollWidth<=e.clientWidth)'
            )
            await p.locator("article").get_by_text("检索记忆", exact=True).click()
            await p.get_by_placeholder("搜索历史发言和 Markdown 记忆").fill("精排样本")
            await p.get_by_role("button", name="检索", exact=True).click()
            await p.wait_for_selector("article .row pre")
            assert len(calls) == 2 and calls[-1]["model"] == "test-ranker"
            assert (
                await p.locator("article .row pre").all_text_contents()
                == calls[-1]["documents"][::-1]
            )
            assert "Rerank 精排" in await p.inner_text("article")
            await p.evaluate('()=>api("recall",{query:"精排样本",local_only:true})')
            assert len(calls) == 2
            await p.click("#close")
            await p.fill("#chat textarea", "/回忆 精排样本")
            await p.click("#send")
            await p.wait_for_function("()=>sid>0 && !controller")
            assert len(calls) == 3 and calls[-1]["query"] == "精排样本"
            reply = await p.inner_text("#log .assistant")
            assert reply.index(calls[-1]["documents"][-1]) < reply.index(
                calls[-1]["documents"][0]
            )
            await p.evaluate("()=>openModelRoles()")
            await p.select_option("[name=rerank]", "off")
            await click("保存用途")
            await p.get_by_text("用途已保存。已有对话保留原模型。").wait_for()
            await p.evaluate('()=>api("recall",{query:"精排样本"})')
            assert len(calls) == 3
            await click("添加 Embedding 模型")
            assert await p.input_value("[name=profileKind]") == "embedding"
            await p.fill("[name=profileName]", "语义检索")
            await p.fill("[name=profileModel]", "test-embed")
            await p.fill("[name=profileBase]", base + "/v1/embeddings")
            await click("添加模型")
            await p.wait_for_selector(".roleForm [name=embed]")
            assert await p.input_value("[name=embed]") == "embedding:1"
            assert not vectors
            await click("测试向量")
            await click("开始测试")
            await p.get_by_text("测试通过 · 2 维").wait_for()
            assert vectors == [["春天的花", "冬天的雪"]]
            await click("保存用途")
            await p.click("#dangerCancel")
            assert not store.rows("SELECT * FROM model_roles WHERE role='embed'")
            await click("保存用途")
            await click("允许并建立索引")
            await p.get_by_text("已索引 3/3 条 · 2 维", exact=False).wait_for(
                timeout=15000
            )
            assert len(vectors) == 2
            assert not await p.evaluate(
                '()=>api("recall",{query:"coffee",local_only:true})'
            )
            assert len(vectors) == 2
            hits = await p.evaluate('()=>api("recall",{query:"coffee"})')
            assert [r["text"] for r in hits] == ["精排样本甲"]
            await click("重建索引")
            async with p.expect_response("**/api/embedding/rebuild") as result:
                await click("确认重建")
            response = await result.value
            assert (
                response.ok and (await response.json())["ready"] == 0
            ), await response.text()
            for _ in range(60):
                state = await p.evaluate('()=>api("embedding/status")')
                if state["ready"] == 3:
                    break
                await asyncio.sleep(0.2)
            assert state["ready"] == 3, state
            assert len(vectors) == 4, vectors
            assert await p.evaluate(
                '()=>[...document.querySelectorAll("article,.roleRow,.roleForm")].every(e=>e.scrollWidth<=e.clientWidth)'
            )
            records = await p.evaluate('()=>api("model-capabilities")')
            assert {(r["capability"], r["passed"]) for r in records} == {
                ("embed", True),
                ("rerank", True),
            }
            assert not errors, errors
            await browser.close()
    finally:
        for server in servers:
            server.should_exit = True
        await asyncio.gather(*tasks)
        store.db.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(check(tmp))
