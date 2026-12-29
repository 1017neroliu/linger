import asyncio
from datetime import date, timedelta
import json

import agent
from core import model_roles
from memory import candidates, summaries
from storage import Store, atomic
from test_stage3 import scenario


def session(s):
    return s.db.execute(
        "INSERT INTO sessions(title) VALUES(?)",
        (f"[test] {date.today()} 记忆批量整理",),
    ).lastrowid


def configure(s, auto=False, save=False):
    return model_roles.save(
        s,
        model_roles.Roles(
            main="session",
            mem="ollama",
            embed="keyword",
            auto_extract=auto,
            batch_extract=auto,
            auto_save=save,
            revision=model_roles.settings(s)["revision"],
        ),
    )


def draft(
    summary="周报先列风险再写进度",
    kind="偏好",
    refs=(1,),
    topic="周报结构",
    conflict=False,
):
    return dict(
        kind=kind, topic=topic, summary=summary, sources=list(refs), conflict=conflict
    )


def test_manual_confirmation_and_recall(tmp_path, monkeypatch):
    calls = []
    output = [
        draft(refs=(1, 2)),
        draft("沿海项目使用青色标记", "长期", (2,), "项目标记"),
        draft("空引用", refs=(73,)),
        draft("包含家庭住址"),
    ]

    async def model(s, p, messages, allow, **kw):
        if "response_format" in kw:
            assert not allow
            assert kw["response_format"]["json_schema"]["name"] == "memory_draft"
            calls.append(json.loads(messages[1]["content"]))
            yield "text", json.dumps(dict(items=output))
        else:
            calls.append(messages[0]["content"])
            yield "text", "核对完成"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        sid = session(s)
        configure(s)
        for line in [
            "我们周报按风险和进度分两栏",
            "沿海规划延续青色标记，周报重点放风险",
            "不要记录我的爱好",
            "家庭住址不公开",
            "/时间",
        ]:
            s.add(sid, "user", line)
        s.add(sid, "assistant", "模型的猜测")
        atomic(s.memory / "USER.md", "日常习惯使用折页本")
        atomic(s.memory / "MEMORY.md", "准备整理蓝图")
        atomic(s.memory / f"{date.today()}.md", "今天完成校对")
        plan = await get("memory/review")
        assert len(plan["rows"]) == 5 and not calls
        body = dict(
            sources=[d["key"] for d in plan["rows"] if d["mid"]],
            revision=plan["revision"],
        )
        assert (await c.post("memory/review", json=body)).status_code == 403
        assert not calls
        report = await post("memory/review", consent=True, **body)
        assert len(calls[0]) == 2 and report["pending"] == 2 and report["skipped"] == 2
        assert not summaries.relevant(s, "周报")
        a, b = sorted(await get("memory/summaries"), key=lambda r: r["id"])
        assert a["file"] == "USER.md" and b["file"] == "MEMORY.md"
        assert len(a["sources"]) == 2
        for row in [a, b]:
            await post(
                f"memory/summaries/{row['id']}",
                version=row["version"],
                action="accept",
                summary=row["summary"] + "。",
            )
        assert (s.memory / "USER.md").read_text() == "日常习惯使用折页本"
        assert len(summaries.relevant(s, "沿海项目")) == 2
        assert (await post("recall", query="周报结构"))[0]["summary_id"] == a["id"]
        import tools

        assert "周报先列风险再写进度" in await tools.execute(
            s, "recall", dict(query="周报结构")
        )
        assert (await post("memory/review", consent=True, **body))["duplicate"] == 2
        msg = dict(
            sid=session(s),
            unified=True,
            auto_route=True,
            provider="ollama",
            text="沿海项目的周报如何组织？",
        )
        response = await c.post("chat", json=msg)
        assert response.status_code == 200
        assert (
            "周报先列风险再写进度。" in calls[-1]
            and "沿海项目使用青色标记。" in calls[-1]
        )
        await post("exclude", digest=body["sources"][0])
        assert len(await get("memory/summaries")) == 1
        assert (
            await c.post("memory/review", json=dict(body, consent=True))
        ).status_code == 409
        await post(f"memory/summaries/{b['id']}", version=2, action="revoke")
        assert not summaries.relevant(s, "沿海项目")

    asyncio.run(scenario(tmp_path, check))


def test_auto_batch_and_revocation(tmp_path, monkeypatch):
    s = Store(tmp_path)
    from jobs import Jobs

    Jobs(s)
    sid = session(s)
    calls = []
    phrase = "周报先列风险再写进度"

    async def model(store, provider, messages, allow, **kw):
        payload = json.loads(messages[1]["content"])
        calls.append(payload)
        yield "text", json.dumps(dict(items=[draft(refs=range(1, len(payload) + 1))]))

    monkeypatch.setattr(agent, "model", model)

    def add(text):
        mid = s.add(sid, "user", text)
        candidates.enqueue(s, mid, sid, text)
        s.db.execute("UPDATE memory_candidates SET after=0")
        return mid

    add("未授权前的旧发言")
    assert not s.rows("select * from memory_candidates")
    configure(s, True, True)
    add("不要记住我的行程")
    add("这是我的家庭住址")
    first = add(phrase)
    s.db.execute(
        "UPDATE message_time SET created=? WHERE id=?",
        ((date.today() - timedelta(days=1)).isoformat(), first),
    )
    asyncio.run(candidates.tick(s))
    assert len(calls[0]) == 1 and summaries.entries(s)[0]["state"] == "待确认"
    add(phrase)
    asyncio.run(candidates.tick(s))
    (row,) = summaries.entries(s)
    assert (
        len(calls[1]) == 2 and row["state"] == "已保存" and row["origin"] == "自动保存"
    )
    assert summaries.relevant(s, "写周报")
    configure(s)
    add("本周工作要做一次数据验证")
    asyncio.run(candidates.tick(s))
    assert len(calls) == 2
    s.db.execute("UPDATE messages SET content='修订原文' WHERE id=?", (first,))
    assert not summaries.entries(s)
    s.db.close()


def test_scope_conflict_and_retry(tmp_path, monkeypatch):
    replies = [None]

    async def model(*args, **kwargs):
        if not replies[0]:
            raise ValueError("模拟模型错误")
        yield "text", json.dumps({"items": replies[0]})

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        sid = session(s)
        cfg = configure(s, True)
        msg = "工作周报使用两栏"
        mid = s.add(sid, "user", msg)
        candidates.enqueue(s, mid, sid, msg)
        for _ in range(3):
            s.db.execute("UPDATE memory_candidates SET after=0")
            await candidates.tick(s)
        assert (await get("memory/review-status"))["failed"] == 1
        await post("memory/review-retry")
        replies[0] = [draft()]
        await candidates.tick(s)
        (a,) = await get("memory/summaries")
        await post(f"memory/summaries/{a['id']}", version=1, action="accept")
        new = s.add(sid, "user", "工作周报改成一栏")
        keys = [
            d["key"] for d in (await get("memory/review"))["rows"] if d["mid"] == new
        ]
        body = dict(sources=keys, consent=True, revision=cfg["revision"])
        replies[0] = [draft("工作周报改成一栏")]
        assert (await post("memory/review", **body))["conflict"] == 1
        assert (await post("memory/review", **body))["duplicate"] == 1
        b, a = await get("memory/summaries")
        assert b["previous"] == a["id"]
        url = f"memory/summaries/{b['id']}"
        assert (
            await c.post(url, json=dict(version=1, action="accept"))
        ).status_code == 409
        await post(url, version=1, action="accept", previous=a["id"])
        assert (await get("memory/summaries"))[0]["summary"] == "工作周报改成一栏"
        assert len(await get("memory/summaries")) == 1
        configure(s)
        assert (await c.post("memory/review", json=body)).status_code == 409

    asyncio.run(scenario(tmp_path, check))


def test_stream_budget_and_untrusted_sources(tmp_path, monkeypatch):
    import httpx
    import budget
    from jobs import Jobs

    s = Store(tmp_path)
    Jobs(s)
    cfg = configure(s)
    sid = session(s)
    for line in ["工程例会改用图表讨论。", "我不想记录这件事，别记下来。"]:
        s.add(sid, "user", line)
    for i in range(2):
        other = session(s)
        s.add(other, "user", "这句话不能发送")
        if i:
            s.db.execute(
                "INSERT INTO pi_sessions VALUES(?,?,?)", (other, "test", "example")
            )
        else:
            s.db.execute(
                "INSERT INTO session_flags(sid,archived) VALUES(?,1)", (other,)
            )
    mid = s.add(sid, "user", "附件文字不能发送")
    s.db.execute("INSERT INTO message_attachments(mid,aid) VALUES(?,?)", (mid, 1))
    plan = summaries.preview(s, 0)
    assert len(plan["rows"]) == 1
    calls = []

    def respond(request):
        payload = json.loads(request.content)
        assert "tools" not in payload
        assert payload["response_format"]["json_schema"]["strict"]
        assert len(payload["messages"]) == 2
        docs = json.loads(payload["messages"][1]["content"])
        assert [d["原文"] for d in docs] == ["工程例会改用图表讨论。"]
        calls.append(1)
        content = json.dumps(
            {"items": [draft("工程例会改用图表讨论", "日记", topic="工程例会")]},
            ensure_ascii=False,
        )
        events = [
            {"choices": [{"delta": {"content": c}}]}
            for c in [content[:16], content[16:]]
        ] + [{"choices": [], "usage": {"total_tokens": 183}}]
        return httpx.Response(
            200,
            text="".join("data: " + json.dumps(event) + "\n\n" for event in events)
            + "data: [DONE]\n\n",
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(respond), **kw),
    )
    review = summaries.Review(
        revision=cfg["revision"], sources=[plan["rows"][0]["key"]], consent=True
    )
    report = asyncio.run(summaries.generate(s, review))
    assert report["pending"] == 1 and calls == [1]
    assert summaries.entries(s)[0]["file"] == f"{date.today()}.md"
    record = budget.report(s)["tasks"][0]
    assert record["role"] == "mem" and record["tokens"] == 183 and record["calls"] == 1
    s.db.close()


def test_prevent_stale_and_unconfirmed_capture(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from jobs import Jobs
    import pytest

    s = Store(tmp_path)
    Jobs(s)
    cfg = configure(s, True, True)
    sid = session(s)
    phrase = "验收报告先列出问题"
    for i in range(2):
        mid = s.add(sid, "user", "我不支持" + phrase + "。")
        s.db.execute(
            "UPDATE message_time SET created=? WHERE id=?",
            ((date.today() - timedelta(days=i)).isoformat(), mid),
        )
    plan = summaries.preview(s, 0)
    docs = plan["rows"]
    out = summaries.persist(
        s,
        docs,
        [summaries.Draft.model_validate(draft(phrase, refs=(1, 2)))],
        True,
        True,
    )
    assert out["pending"] == 1 and out["saved"] == 0

    async def model(*args, **kw):
        s.db.execute("INSERT INTO excluded VALUES(?)", (docs[0]["key"],))
        yield "text", json.dumps({"items": [draft()]})

    monkeypatch.setattr(agent, "model", model)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            summaries.generate(
                s,
                summaries.Review(
                    revision=cfg["revision"],
                    sources=[d["key"] for d in docs],
                    consent=True,
                ),
            )
        )
    assert exc.value.status_code == 409 and not summaries.entries(s)
    s.db.close()


def test_restore_and_cloud_consent(tmp_path, monkeypatch):
    from jobs import Jobs
    from test_acceptance import run_chat
    import maintenance
    import secrets

    s = Store(tmp_path / "original")
    Jobs(s)
    configure(s, True, True)
    sid = session(s)
    for i in range(2):
        mid = s.add(sid, "user", "周报先列风险再写进度")
        s.db.execute(
            "UPDATE message_time SET created=? WHERE id=?",
            ((date.today() - timedelta(days=i)).isoformat(), mid),
        )
        candidates.enqueue(s, mid, sid, "周报先列风险再写进度")
    doc = summaries.preview(s, 0)["rows"]
    report = summaries.persist(
        s, doc, [summaries.Draft.model_validate(draft(refs=(1, 2)))], True, True
    )
    assert report["saved"] == 1
    pw = secrets.token_urlsafe(24)
    backup = maintenance.export(s, pw)
    s.db.close()
    maintenance.restore(backup, pw, tmp_path / "restored")
    restored = Store(tmp_path / "restored")
    assert (
        not model_roles.settings(restored)["batch_extract"]
        and not model_roles.settings(restored)["auto_save"]
    )
    assert not restored.rows("SELECT * FROM memory_candidates")
    assert summaries.relevant(restored, "周报")
    prompts = []

    async def fake(store, provider, messages, allow):
        prompts.append(messages[0]["content"])
        yield "text", "收到"

    monkeypatch.setattr(agent, "model", fake)
    for accept in (False, True):
        answer, events = run_chat(
            restored, session(restored), "这周周报如何组织？", "openai", accept
        )
        assert answer == "收到"
        assert any(
            event["kind"] == "approval" and event["value"]["tool"] == "facts"
            for event in events
        )
        assert ("周报先列风险再写进度" in prompts[-1]) == accept
    restored.db.close()
