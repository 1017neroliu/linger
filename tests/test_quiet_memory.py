import asyncio
import json

import agent
from memory import facts
from test_stage3 import scenario


def test_quiet_cloud_chat_does_not_share_or_wait(tmp_path, monkeypatch):
    seen = []

    async def model(store, provider, messages, allow):
        assert "旧会话私有内容" not in str(messages)
        seen.append(bool(allow))
        if allow:
            yield "call", dict(
                id="r",
                function=dict(name="recall", arguments=json.dumps({"query": "旧会话"})),
            )
        else:
            assert "未分享额外历史" in messages[-1]["content"]
            yield "text", "继续回答"

    monkeypatch.setattr(agent, "model", model)
    monkeypatch.setattr(
        facts,
        "context",
        lambda *_: [dict(来源="示例", 生效="今天", 内容="旧会话私有内容")],
    )

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        store.add(88, "user", "旧会话私有内容")
        store.db.execute(
            "INSERT INTO memory_facts(subject,attribute,scope,start) VALUES('样例','测试','全局','2020-01-01')"
        )
        res = await asyncio.wait_for(
            c.post(
                "chat",
                json=dict(
                    provider="openai",
                    text="帮我整理思路",
                    unified=True,
                    auto_route=True,
                    ask_extra_memory=False,
                ),
            ),
            3,
        )
        events = [json.loads(line) for line in res.raise_for_status().text.splitlines()]
        assert not any(
            e["kind"] in ("error", "approval") or e["value"] == "等待确认"
            for e in events
        )
        assert "继续回答" in res.text and seen == [True, False]

    asyncio.run(scenario(tmp_path, check))


def test_quiet_mode_preserves_write_consent(tmp_path):
    async def check(c, get, post, wait):
        app = c._transport.app
        task = asyncio.create_task(
            c.post(
                "chat",
                json=dict(
                    provider="openai",
                    text="/记住 偏好：合成样例",
                    ask_extra_memory=False,
                ),
            )
        )
        for _ in range(100):
            if app.state.active_chats and (
                pending := next(iter(app.state.active_chats.values())).pending
            ):
                await post("decision", token=next(iter(pending)), accept=False)
                break
            await asyncio.sleep(0.01)
        response = await asyncio.wait_for(task, 2)
        assert "approval" in response.text and "已拒绝" in response.text
        assert not app.state.discovery.store.notes()["USER.md"]

    asyncio.run(scenario(tmp_path, check))


def test_cloud_preferences_do_not_interrupt_unrelated_chat(tmp_path, monkeypatch):
    from memory import summaries
    from test_summaries import session, draft
    from storage import Store
    from jobs import Jobs
    from test_acceptance import run_chat

    s = Store(tmp_path)
    Jobs(s)
    s.add(session(s), "user", "周报先列风险再写进度")
    doc = summaries.preview(s, 0)["rows"]
    summaries.persist(s, doc, [summaries.Draft.model_validate(draft())], False, False)
    s.db.execute("UPDATE memory_summaries SET state='已保存'")
    assert summaries.relevant(s, "天气晴朗")
    assert not summaries.relevant(s, "天气晴朗", cloud=True)
    assert summaries.relevant(s, "周报如何组织", cloud=True)
    prompts = []

    async def model(store, provider, messages, allow):
        prompts.append(messages[0]["content"])
        yield "text", "普通回答"

    monkeypatch.setattr(agent, "model", model)
    answer, events = run_chat(
        s, session(s), "宝宝添加辅食后最近不爱喝水，应该注意什么？", "openai"
    )
    assert answer == "普通回答" and not any(e["kind"] == "approval" for e in events)
    assert "周报先列风险" not in prompts[-1]
    s.db.close()

    async def check(c, get, post, wait):
        res = await asyncio.wait_for(
            c.post("chat", json={"provider": "openai", "text": "周报如何组织？"}), 3
        )
        assert "普通回答" in res.text and "approval" not in res.text
        assert "周报先列风险" not in prompts[-1]

    asyncio.run(scenario(tmp_path, check))
