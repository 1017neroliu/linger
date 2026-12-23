import asyncio
import json

import httpx
import pytest
from fastapi import HTTPException

import agent
import recall
from core import model_roles as roles
from storage import Store
from test_stage3 import scenario


def assign(store, main="session", mem="off", embed="auto"):
    return roles.save(
        store,
        roles.Roles(
            main=main, mem=mem, embed=embed, revision=roles.settings(store)["revision"]
        ),
    )


def test_roles_are_atomic_and_bound(tmp_path):
    s = Store(tmp_path)
    key = s.configure_profile("小模型", "ollama", "small", None)
    profile = f"profile:{key}"
    config = assign(s, main="ollama", mem=profile, embed=profile)
    s.db.close()
    s = Store(tmp_path)
    assert roles.settings(s) == config
    for wrong in ["profile:999", "openai", "offline", "profile:01"]:
        with pytest.raises(HTTPException):
            assign(s, embed=wrong)
        assert roles.settings(s) == config
    s.configure_profile("小模型", "ollama", "changed", None, ident=key)
    updated = roles.settings(s)
    assert updated["mem"] == "off" and updated["embed"] == "auto"
    assert set(updated["invalid"]) == {"mem", "embed"}
    s.delete_profile(key)
    assert roles.settings(s)["main"] == "ollama"
    s.db.close()


def test_extract_api(tmp_path, monkeypatch):
    calls = []

    async def fake(store, provider, messages, allow_tools, **kw):
        assert not allow_tools and "response_format" in kw
        assert messages[1]["content"] == "周报先写结论"
        assert len(messages) == 2
        calls.append(provider)
        yield (
            "text",
            json.dumps(
                dict(
                    kind="偏好",
                    summary="周报先写结论",
                    subject="周报",
                    attribute="顺序",
                    scope="写作",
                )
            ),
        )

    monkeypatch.setattr(agent, "model", fake)

    async def check(c, get, post, wait):
        s = Store(tmp_path)
        s.add(1, "user", "周报先写结论")
        s.add(1, "user", "不应发送的私人内容")
        model = await post("models", kind="ollama", model="small", name="记忆专用")
        profile = f"profile:{model['id']}"
        initial = (await get("home"))["model_roles"]
        body = dict(
            main="ollama", mem=profile, embed="keyword", revision=initial["revision"]
        )
        current = await post("model-roles", **body)
        assert current == (await get("home"))["model_roles"]
        assert (await c.post("model-roles", json=body)).status_code == 409
        doc = (await post("recall", query="周报"))[0]
        args = dict(source=doc["digest"], revision=current["revision"])
        assert (await c.post("memory/extract", json=args)).status_code == 403
        assert (
            await c.post(
                "memory/extract", json={**args, "revision": "stale", "consent": True}
            )
        ).status_code == 409
        result = await post("memory/extract", **args, consent=True)
        assert result["subject"] == "周报" and result["kind"] == "偏好"
        assert not await get("facts")
        await post("exclude", digest=doc["digest"])
        assert (
            await c.post("memory/extract", json={**args, "consent": True})
        ).status_code == 409
        assert calls == [profile]
        s.db.close()

    asyncio.run(scenario(tmp_path, check))


def test_rerank_and_fallback(tmp_path, monkeypatch):
    s = Store(tmp_path)
    s.add(1, "user", "SQLite 数据库")
    s.add(1, "user", "SQLite 日程")
    rows = recall.search(s, "SQLite")
    assert len(rows) == 2
    provider = "profile:" + str(
        s.configure_profile("向量", "ollama", "embed-local", None)
    )
    assign(s, embed=provider)
    answers = [[[1, 0], [0, 1], [1, 0]], [[1], [2, 3], [4]]]

    def fake(request):
        assert str(request.url) == "http://127.0.0.1:11434/api/embed"
        assert json.loads(request.content) == dict(
            model="embed-local", input=["SQLite", *[r["text"] for r in rows]]
        )
        return httpx.Response(
            200, json=dict(embeddings=answers.pop(0), prompt_eval_count=15)
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(fake), **kw),
    )
    assert asyncio.run(recall.ranked_search(s, "SQLite")) == rows[::-1]
    assert asyncio.run(recall.ranked_search(s, "SQLite")) == rows
    assert "已使用关键词" in recall.mode(s)
    assert len(s.rows("SELECT * FROM usage")) == 2
    assign(s, embed="keyword")
    assert asyncio.run(recall.ranked_search(s, "SQLite")) == rows
    s.db.close()


@pytest.mark.parametrize("reply", ['{"keep":[1]}', '{"keep":[999]}', "无效响应"])
def test_long_chat_preserves_original_lines(tmp_path, monkeypatch, reply):
    s = Store(tmp_path)
    s.db.execute("INSERT INTO sessions VALUES(1,'测试')")
    key = s.configure_profile("轻量", "ollama", "small", None)
    mem = f"profile:{key}"
    roles.save(
        s,
        roles.Roles(
            main="ollama",
            mem=mem,
            embed="auto",
            compress=True,
            revision=roles.settings(s)["revision"],
        ),
    )
    text = "项目的技术方案还记得吗"
    s.add(1, "user", text)
    lines = ["#1 决定采用 SQLite", "#2 使用 Python"] + [
        f"#{i} 无关内容" + ("甲" * 120) for i in range(3, 13)
    ]
    summary = "\n".join(lines)
    monkeypatch.setattr(
        s, "context", lambda sid: (summary, [dict(role="user", content=text)])
    )
    calls = []

    async def fake(store, provider, messages, allow, **kw):
        calls.append(provider)
        if provider == mem:
            assert not allow
            assert json.loads(messages[1]["content"]) == dict(
                question=text, lines=lines
            )
            yield "text", reply
        else:
            prompt = messages[0]["content"]
            assert lines[0] in prompt and lines[1] in prompt
            assert (lines[2] in prompt) == (reply != '{"keep":[1]}')
            yield "text", "技术方案继续使用 SQLite"

    monkeypatch.setattr(agent, "model", fake)
    run = agent.Run(s, 1)
    run.unified = True
    asyncio.run(run.start("ollama", text))
    assert calls == [mem, "ollama"] and run.answer == "技术方案继续使用 SQLite"
    s.db.close()


def test_main_api_resolves_to_profile(tmp_path, monkeypatch):
    calls = []

    async def fake(store, provider, messages, allow):
        calls.append(provider)
        yield "text", "主力回答"

    monkeypatch.setattr(agent, "model", fake)

    async def check(c, get, post, wait):
        body = dict(provider="main", text="请分析两种数据库的区别", unified=True)
        assert (await c.post("chat", json=body)).status_code == 409
        model = await post("models", kind="ollama", model="big", name="主力专用")
        profile = f"profile:{model['id']}"
        rev = (await get("home"))["model_roles"]["revision"]
        await post("model-roles", main=profile, mem="off", embed="auto", revision=rev)
        response = await c.post("chat", json=body)
        assert response.status_code == 200 and calls == [profile]
        await post(f"models/{model['id']}/delete")
        assert (await get("home"))["model_roles"]["main"] == "offline"

    asyncio.run(scenario(tmp_path, check))
