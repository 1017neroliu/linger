"""D1/D2 使用隔离库和本机模型替身，核对真实 HTTP 入口。"""

import asyncio
import json

import pytest

import agent
import assistant_feed
from app import Chat
from core import experience, intent, task_runtime
from memory import index
from storage import Store
from test_stage3 import scenario


@pytest.mark.parametrize(
    "text,task",
    [
        ("先列方案，别做", "draft"),
        ("先分头研究，算了，暂时别执行", "draft"),
        ("写封信，先别发", "draft"),
        ("先给个思路，不要动手", "draft"),
        ("只有差异才提醒", "changes"),
        ("有变化再通知我", "changes"),
        ("刚才第二个", "reference"),
        ("就选刚才的第2项", "reference"),
        ("他问“明天9点提醒我交稿”", "discussion"),
        ("难道要分头研究吗？", "discussion"),
    ],
)
def test_intent_guards(text, task):
    turn = intent.from_chat(Chat(text=text, provider="offline"))
    assert turn.task == task and not turn.operations
    assert task_runtime.decide(text)[0] == "直接回答"
    assert not intent.infer(text, [])["operations"]


def test_request_modes_and_shadow(tmp_path, monkeypatch):
    calls = []

    async def model(store, provider, messages, allow):
        calls.append((messages, allow))
        yield "text", "候选方案"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        for modes in [
            dict(project="0" * 16, answer_only=True),
            dict(resume=7, continuation="a"),
            dict(length=2),
            dict(answer_only=True, attachments=[1]),
        ]:
            res = await c.post(
                "chat", json=dict(text="冲突", provider="ollama", **modes)
            )
            assert res.status_code == 400 and "模式" in res.text
        assert not store.rows("SELECT * FROM sessions")
        for text, provider, expected in [
            ("分头研究私有样本，先列方案，别做", "ollama", "候选方案"),
            ("只有差异才提醒", "offline", "定期分析"),
            ("刚才第二个", "offline", "选项"),
        ]:
            res = await c.post(
                "chat",
                json=dict(text=text, provider=provider, unified=True, auto_route=True),
            )
            assert expected in res.text and "approval" not in res.text
        assert len(calls) == 1 and not calls[0][1]
        assert not await get("jobs")
        log = store.rows("SELECT result FROM audit WHERE action='意图差异'")
        assert log and "私有样本" not in str(log)
        store.add(3, "assistant", "1. 红色\n2. 蓝色")
        res = await c.post(
            "chat",
            json=dict(
                sid=3,
                text="刚才第二个",
                provider="offline",
                unified=True,
                auto_route=True,
            ),
        )
        assert "蓝色" in res.text and "红色" not in res.text

    asyncio.run(scenario(tmp_path, check))


def test_exception_and_source(tmp_path, monkeypatch):
    prompts = []

    async def model(store, provider, messages, allow):
        prompts.append(str(messages))
        yield "text", "本轮答复"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        await post("experience", rule="总结都短点", scene="全局")
        rule = (await get("experience"))["saved"][0]
        assert "手动" in rule["origin"]
        for text in ["这次详细说，介绍火星", "请总结火星"]:
            await c.post(
                "chat",
                json=dict(text=text, provider="ollama", unified=True, auto_route=True),
            )
        assert "总结都短点" not in prompts[0] and "详细说" in prompts[0]
        assert "总结都短点" in prompts[1] and "详细说" not in prompts[1]
        index.sync(store)
        assert not store.rows("SELECT 1 FROM recall_docs WHERE mid=1")
        assert not experience.rules(store, "本次例外 #1，回答一下")
        assert experience.rules(store, "另一个问题")

    asyncio.run(scenario(tmp_path, check))


def test_forget_every_consumer(tmp_path):
    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        db = store.db
        db.execute("INSERT INTO sessions VALUES(1,'测试')")
        text = "以后请先总结青山项目"
        mid = store.add(1, "user", text)
        store.add(1, "assistant", "青山项目已了解")
        store.add(1, "user", "独立的消息")
        index.sync(store)
        key = db.execute(
            "SELECT digest FROM recall_docs WHERE mid=?", (mid,)
        ).fetchone()[0]
        experience.save_preference(
            store,
            experience.Preference(rule="先总结青山项目", scene="全局"),
            confirmed_source=f"m{mid}",
        )
        db.execute(
            "INSERT INTO memory_summaries(refs,state,summary) VALUES(?,'已保存','青山')",
            (json.dumps([key]),),
        )
        db.execute(
            "INSERT INTO discovery_interests(id,topic,evidence,status) VALUES(1,'青山',?,'paused')",
            (json.dumps([dict(mid=mid, sid=1, quote="青山")]),),
        )
        db.execute(
            "INSERT INTO discovery_cards(interest,reason_quote) VALUES(1,'青山')"
        )
        rule = (await get("experience"))["saved"][0]
        assert f"消息 {mid}" in rule["origin"]
        endpoint = f"experience/{rule['id']}/forget?revision=1"
        await post(endpoint)
        assert (await c.post(endpoint, json={})).status_code == 409
        assert "青山" in str(await get("history/1"))
        assert "青山" not in str(store.context(1)) and "独立" in str(store.context(1))
        assert not db.execute("SELECT * FROM memory_summaries").fetchall()
        assert not db.execute(
            "SELECT * FROM recall_docs WHERE digest=?", (key,)
        ).fetchall()
        assert not experience.rules(store, "总结") and not experience.candidates(store)
        assert "青山" not in str(assistant_feed.sources(store))
        assert tuple(
            db.execute("SELECT status,evidence FROM discovery_interests").fetchone()
        ) == ("paused", "[]")
        assert tuple(
            db.execute("SELECT status,reason_quote FROM discovery_cards").fetchone()
        ) == ("expired", "")

    asyncio.run(scenario(tmp_path, check))
    store = Store(tmp_path)
    index.sync(store)
    assert "青山" not in str(store.context(1))
    store.db.close()


def test_explicit_preference_exception_and_update(tmp_path, monkeypatch):
    from test_local_files import ask

    prompts = []

    async def model(store, provider, messages, allow):
        prompts.append(str(messages))
        yield "text", "火星介绍"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        sid, reply, _ = await ask(c, post, "以后总结都短点", approvals=[True])
        assert "已记下" in reply
        assert "消息 1" in (await ask(c, post, "偏好 #1 来源", sid))[1]
        await ask(c, post, "这次详细说，总结火星", sid, provider="ollama")
        await ask(c, post, "总结火星", provider="ollama")
        assert "都短点" not in prompts[0] and "都短点" in prompts[1]
        saved = (await get("experience"))["saved"][0]
        store = c._transport.app.state.discovery.store
        index.sync(store)
        key = store.rows("SELECT digest FROM recall_docs WHERE mid=1")[0]["digest"]
        store.db.execute(
            "INSERT INTO memory_summaries(refs,state,summary) VALUES(?,'已保存','都短点')",
            (json.dumps([key]),),
        )
        await post("experience", **dict(saved, rule="只写三句"))
        assert not store.rows("SELECT * FROM memory_summaries")
        assert not store.rows("SELECT 1 FROM recall_docs WHERE mid=1")
        assert "手动" in (await get("experience"))["saved"][0]["origin"]
        assert (await c.post("experience", json=saved)).status_code == 409
        await ask(c, post, "总结火星", sid, provider="ollama")
        assert "都短点" not in prompts[-1] and "只写三句" in prompts[-1]

    asyncio.run(scenario(tmp_path, check))


def test_same_person_conflict_offline(tmp_path):
    from memory import facts

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        store.add(90, "user", "表弟的职业是教师")
        index.sync(store)
        digest = store.rows("SELECT digest FROM recall_docs")[0]["digest"]
        await post(
            "facts",
            subject="表弟",
            attribute="职业",
            scope="全局",
            source=digest,
            start="2023-01-01",
        )
        assert not facts.conflicts(store, "表妹的职业是医生")
        assert not facts.conflicts(store, "如果表弟的职业是医生呢？")
        assert not facts.relevant(store, "表妹的职业是什么")
        reply = await c.post(
            "chat",
            json=dict(
                text="表弟的职业是医生",
                provider="offline",
                unified=True,
                auto_route=True,
            ),
        )
        assert "教师" in reply.text and "消息 1" in reply.text and "核对" in reply.text
        assert (await get("facts"))[0]["内容"] == "表弟的职业是教师"

    asyncio.run(scenario(tmp_path, check))


def test_multiple_projects_and_no_unverified_claims(tmp_path, monkeypatch):
    calls = []

    async def model(store, provider, messages, allow):
        calls.append(allow)
        yield "text", "我已发送给客户。"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        store.db.execute("INSERT INTO sessions VALUES(1,'测试')")
        for child in (2, 3):
            store.db.execute(
                "INSERT INTO conversation_projects VALUES(1,?,?,0)", (child, str(child))
            )
        result = await c.post(
            "chat",
            json=dict(
                text="接着做", sid=1, provider="ollama", unified=True, auto_route=True
            ),
        )
        assert "选定前" in result.text and not calls
        result = await c.post(
            "chat",
            json=dict(
                text="帮我写封信，别联系客户",
                sid=1,
                provider="ollama",
                unified=True,
                auto_route=True,
            ),
        )
        assert "已发送给客户" not in result.text and "未执行" in result.text
        assert calls == [False]

    asyncio.run(scenario(tmp_path, check))


def test_single_feedback_is_not_a_permanent_instruction(tmp_path):
    from memory import personal
    from jobs import Jobs

    store = Store(tmp_path)
    Jobs(store)
    store.add(1, "user", "介绍火星")
    mid = store.add(1, "assistant", "火星有两颗卫星")
    store.db.execute(
        "INSERT INTO response_feedback VALUES(?,1,-1,'多说些','now')", (mid,)
    )
    store.save_user_feedback(mid, 1, -1, "多说些", "")
    assert experience.retry_feedback(store, 1, "再来一次")
    assert not experience.retry_feedback(store, 2, "再来一次")
    assert not experience.candidates(store)
    assert "多说些" not in str(personal.visible_notes(store, store.notes()))
    assert "多说些" not in str(assistant_feed.sources(store))
    index.sync(store)
    assert not store.rows("SELECT * FROM recall_docs WHERE file='USER.md'")
    store.db.close()


def test_note_update_and_exclusion_are_synchronous(tmp_path):
    import studio

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        original = "偏好：去青山徒步"
        await post("note", name="USER.md", original="", content=original)
        key = (await post("recall", query="青山"))[0]["digest"]
        store.db.execute(
            "INSERT INTO memory_summaries(refs,state,summary) VALUES(?,'已保存','青山')",
            (json.dumps([key]),),
        )
        await post(
            "note", name="USER.md", original=original, content="偏好：去白沙划船"
        )
        assert not store.rows("SELECT * FROM memory_summaries")
        assert not store.rows("SELECT * FROM recall_docs WHERE digest=?", key)
        key = (await post("recall", query="白沙"))[0]["digest"]
        await post("exclude", digest=key)
        assert "白沙" not in str(assistant_feed.sources(store)) and "白沙" not in str(
            studio.ideas(store)
        )
        studio.curate(store, manual=True)
        assert "白沙" not in store.notes()["MEMORY.md"]
        assert "白沙" in store.notes()["USER.md"]

    asyncio.run(scenario(tmp_path, check))


def test_complex_proposal_is_single_and_unprivileged(tmp_path, monkeypatch):
    from test_local_files import ask

    calls = []

    async def model(store, provider, messages, allow, **kwargs):
        calls.append((allow, kwargs))
        yield (
            "text",
            json.dumps(
                {"steps": [{"name": "列依据", "requires": [], "check": "标明来源"}]}
            ),
        )

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        text = "比较两种实现的成本与风险并给选型建议"
        _, reply, events = await ask(
            c, post, text, provider="ollama", approvals=[False]
        )
        assert "拒绝" in reply
        assert len(calls) == 1 and not calls[0][0] and "response_format" in calls[0][1]
        assert [e["value"]["tool"] for e in events if e["kind"] == "approval"] == [
            "subtask_plan"
        ]
        store = c._transport.app.state.discovery.store
        assert not store.rows("SELECT * FROM task_checkpoints")

    asyncio.run(scenario(tmp_path, check))


def test_rejected_rule_and_temporary_tools(tmp_path, monkeypatch):
    from test_local_files import ask

    offered = []

    async def model(store, provider, messages, allow):
        offered.append(allow)
        yield "text", "本次答复"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        sid, _, _ = await ask(c, post, "以后请回答先讲观点", approvals=[False])
        assert not experience.candidates(store)
        await ask(c, post, "这次详细讲，不要联网搜索", sid, provider="ollama")
        assert offered and not (
            {"remember", "fetch", "search", "browse", "mcp"} & offered[0]
        )
        assert "先讲观点" not in str(store.context(sid))
        assert not (await get("experience"))["saved"]

    asyncio.run(scenario(tmp_path, check))


def test_refusal_and_reference_variants():
    for text, kind in [
        ("先不要实际操作，给我一个方案", "draft"),
        ("只在有变化时通知我", "changes"),
        ("没变就别提醒", "changes"),
        ("第二版好", "reference"),
        ("他说要我删除报告", "discussion"),
    ]:
        request = intent.interpret(text)
        assert request.task == kind and not request.allows_tool("write")
    turn = intent.interpret("帮我问问表弟下周三的安排，不要联网")
    assert (
        turn.subject == "表弟"
        and turn.date == "下周三"
        and not turn.allows_tool("fetch")
    )
