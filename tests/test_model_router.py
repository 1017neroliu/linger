import asyncio
import json

import pytest
from fastapi import HTTPException

import agent
from core import model_roles as roles, model_router
from storage import Store
from test_stage3 import scenario


def configure(s, router="profile:1", expert="profile:3"):
    for model in ("router", "small", "big"):
        s.configure_profile(model, "ollama", model, None)
    return roles.save(
        s,
        roles.Roles(
            main="ollama",
            mem="off",
            embed="keyword",
            router=router,
            fast="profile:2",
            expert=expert,
            revision=roles.settings(s)["revision"],
        ),
    )


def test_auto_chat(tmp_path, monkeypatch):
    calls = []
    query = "帮我理解这个问题的核心思路"
    result = ""

    async def fake(store, provider, messages, allow, **kw):
        calls.append(provider)
        if provider == "profile:1":
            assert not allow and len(messages) == 2 and messages[-1]["content"] == query
            assert (
                kw["max_tokens"] == 96
                and kw["response_format"]["json_schema"]["name"] == "chat_route"
            )
            yield "text", result
        else:
            assert bool(allow) == (provider != "profile:2")
            yield "text", "回答"

    monkeypatch.setattr(agent, "model", fake)

    async def check(c, get, post, wait):
        nonlocal result
        s = Store(tmp_path)
        body = dict(provider="auto", unified=True, auto_route=True, text=query)
        assert (await c.post("chat", json=body)).status_code == 409
        config = configure(s)
        assert config["routing"]
        assert (
            await c.post("chat", json={**body, "routing_revision": "old"})
        ).status_code == 409
        assert not calls
        for result, role, provider in [
            ('{"difficulty":"simple","needs_tools":false}', "fast", "profile:2"),
            ('{"difficulty":"standard","needs_tools":false}', "main", "ollama"),
            ('{"difficulty":"complex","needs_tools":false}', "expert", "profile:3"),
            ('{"difficulty":"simple","needs_tools":true}', "main", "ollama"),
            (
                '{"difficulty":"complex","needs_tools":false,"provider":"openai"}',
                "main",
                "ollama",
            ),
            ("invalid", "main", "ollama"),
        ]:
            calls.clear()
            response = await c.post("chat", json=body)
            events = [json.loads(line) for line in response.text.splitlines()]
            assert calls == ["profile:1", provider], events
            assert [e["value"]["role"] for e in events if e["kind"] == "route"] == [
                role
            ]
            history = await get(f"history/{events[0]['value']}")
            assert (
                history[-1]["provider"] == provider and history[-1]["content"] == "回答"
            )
        calls.clear()
        await c.post("chat", json={**body, "text": "查看通知统计"})
        assert not calls
        await c.post("chat", json={**body, "text": "如何搜索最新进展"})
        assert calls == ["ollama"]
        calls.clear()
        await c.post("chat", json={**body, "provider": "profile:3"})
        assert calls == ["profile:3"]
        s.db.close()

    asyncio.run(scenario(tmp_path, check))


def test_rules_and_missing_tier(tmp_path):
    s = Store(tmp_path)
    config = configure(s, "rules")

    async def check():
        run = agent.Run(s, 1)
        assert await model_router.choose(run, "早上好！", config) == "profile:2"
        assert await model_router.choose(run, "翻译这句话", config) == "profile:2"
        assert (
            await model_router.choose(run, "请深入分析多种策略", config) == "profile:3"
        )
        assert (
            await model_router.choose(run, "请深入分析并保存报告", config) == "ollama"
        )
        assert await model_router.choose(run, "接着说", config) == "ollama"
        s.delete_profile(3)
        current = roles.settings(s)
        assert "expert" in current["invalid"]
        assert await model_router.choose(run, "深入分析数学建模", current) == "ollama"
        with pytest.raises(HTTPException):
            roles.save(
                s,
                roles.Roles(
                    main="offline",
                    mem="off",
                    embed="auto",
                    router="rules",
                    fast="ollama",
                    revision=current["revision"],
                ),
            )

    asyncio.run(check())
    s.db.close()


def test_timeout_and_stale_config(tmp_path, monkeypatch):
    s = Store(tmp_path)
    config = configure(s)
    run = agent.Run(s, 1)

    async def timeout(*args):
        raise asyncio.TimeoutError

    monkeypatch.setattr(model_router, "classify", timeout)
    assert asyncio.run(model_router.choose(run, "讲个故事", config)) == "ollama"

    async def changed(*args):
        s.delete_profile(2)
        return model_router.Classification(difficulty="simple", needs_tools=False)

    monkeypatch.setattr(model_router, "classify", changed)
    with pytest.raises(ValueError, match="已变化"):
        asyncio.run(model_router.choose(run, "讲个故事", config))
    s.db.close()


def test_router_protocol_and_budget(tmp_path, monkeypatch):
    import httpx

    s = Store(tmp_path)
    config = configure(s)
    s.add(1, "user", "不可传给路由模型的历史")
    run = agent.Run(s, 1)
    calls = []

    def transport(request):
        body = json.loads(request.content)
        calls.append(body)
        assert body["model"] == "router" and body["max_tokens"] == 96
        assert "tools" not in body and "不可传给路由模型的历史" not in str(body)
        assert body["messages"][-1]["content"] == "把这段话变简洁"
        vals = ['{"difficulty":"sim', 'ple","needs_tools":false}']
        return httpx.Response(
            200,
            text="".join(
                "data: "
                + json.dumps(dict(choices=[dict(delta=dict(content=v))]))
                + "\n\n"
                for v in vals
            )
            + "data: [DONE]\n\n",
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(transport), **kw),
    )
    assert (
        asyncio.run(model_router.choose(run, "把这段话变简洁", config)) == "profile:2"
    )
    assert len(calls) == 1
    assert s.rows("SELECT model FROM usage") == [{"model": "router"}]
    s.db.execute("UPDATE limits_config SET daily=1")
    assert asyncio.run(model_router.choose(run, "帮我看看这句话", config)) == "ollama"
    assert len(calls) == 1
    s.db.close()
