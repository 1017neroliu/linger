import asyncio
import json
import pytest
import agent
from core import capabilities
from test_stage3 import scenario


async def ask(c, text, sid=0, **params):
    r = await c.post(
        "chat",
        json=dict(
            provider="openai",
            unified=True,
            auto_route=True,
            text=text,
            sid=sid,
            **params,
        ),
    )
    events = [json.loads(line) for line in r.raise_for_status().text.splitlines()]
    assert not {e["kind"] for e in events} & {"approval", "error"}
    cards = [e["value"] for e in events if e["kind"] == "help_card"]
    assert len(cards) == 1, events
    return events[0]["value"], cards[0]


def test_help_routes_and_history(tmp_path, monkeypatch):
    def forbidden(*a, **k):
        pytest.fail("本机帮助不应调用模型、执行工具或新探测")

    monkeypatch.setattr(agent, "model", forbidden)
    monkeypatch.setattr(agent, "execute", forbidden)
    monkeypatch.setattr(capabilities, "probe", forbidden)

    async def check(c, get, post, wait):
        items = await get("help/catalog")
        assert len({e["id"] for e in items}) == 8
        sid, card = await ask(c, "公开网页与查询免确认开启了吗")
        assert "未报告" in card["summary"] and "未开启" not in card["summary"]
        _, card = await ask(c, "这个在哪里设置", sid, quick_reads=True)
        assert "已开启" in card["summary"]
        _, card = await ask(
            c, "会把哪些记忆发给云端模型？", sid, ask_extra_memory=False
        )
        assert card["id"] == "memory.extra_history" and "未开启" in card["summary"]
        _, card = await ask(c, "在哪里设置", sid, ask_extra_memory=True)
        assert card["actions"][0]["id"] == "askExtraMemory"
        assert (await get(f"history/{sid}"))[-1]["help_card"]["id"] == card["id"]
        assert not await get("jobs")
        assert (
            await c.post("help/inspect", json={"help_id": "../other"})
        ).status_code == 422
        assert (
            await c.post("help/inspect", json={"help_id": "files.roots", "sid": 999})
        ).status_code == 404

    asyncio.run(scenario(tmp_path, check))


def test_help_model_target_and_workspace(tmp_path, monkeypatch):
    root = tmp_path / "unrelated"
    root.mkdir()
    monkeypatch.setenv("LINGER_PI_PROJECTS", str(root))

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        store.configure(
            "openai", "fixture", "synthetic-secret", "http://127.0.0.1:1/v1"
        )
        with capabilities.checking(store, "openai", "chat"):
            pass
        sid, card = await ask(c, "为什么能聊天却用不了工具？")
        assert "通过" in str(card) and "未测试" in str(card)
        assert "synthetic-secret" not in str(card) and "127.0.0.1" not in str(card)
        store.configure(
            "openai", "fixture2", "synthetic-secret", "http://127.0.0.1:2/v1"
        )
        fresh = await post(
            "help/inspect", help_id="models.tools", provider="openai", sid=sid
        )
        assert "通过" not in str(fresh)
        _, card = await ask(c, "你能查看自己的代码吗", sid)
        assert "未配置" in card["summary"] and str(root) not in str(card)
        assert not any(a["id"] == "sourceCheck" for a in card["actions"])
        _, card = await ask(c, "为什么看不到我的文件", sid)
        assert card["id"] == "files.roots" and "未授权" in str(card)
        await post("quality/settings", enabled=False, clear=True)
        await post("help/feedback", help_id="files.roots", outcome="opened")
        assert not store.rows("SELECT * FROM quality_events")

    asyncio.run(scenario(tmp_path, check))


def test_approval_scope_and_cleanup(tmp_path):
    async def check(c, get, post, wait):
        from core import decision_events

        store = c._transport.app.state.discovery.store
        store.db.execute("INSERT INTO sessions VALUES(1,'本机')")
        store.db.execute("INSERT INTO sessions VALUES(2,'其他')")
        run = agent.Run(store, 1)
        run.goal_mid = store.add(1, "user", "写入笔记")

        async def reject():
            task = asyncio.create_task(
                decision_events.ask(run, dict(tool="write", args={}), 2)
            )
            card = (await run.queue.get())["value"]
            run.pending[card["token"]].set_result(False)
            assert not await task
            await run.queue.get()
            return card

        event = await reject()
        _, card = await ask(c, "刚才为什么要确认？", 1)
        assert (
            card["id"] == "files.roots"
            and "已拒绝" in str(card)
            and "联网免确认" not in card["summary"]
        )
        assert event["token"] not in str(card)
        other = await post(
            "help/inspect",
            sid=2,
            help_id="network.quick_reads",
            help_event_id=event["event_id"],
        )
        assert "未知" in str(other) and "写入" not in str(other)
        await post("decision-events/settings", enabled=False, clear=True)
        assert not decision_events.recent(store, 1)
        assert not (await get("history/1"))[-1].get("help_card")

    asyncio.run(scenario(tmp_path, check))


def test_non_help_and_resume_context(tmp_path):
    from core.help_intent import classify

    for text in [
        "这个模型怎么训练",
        "怎么设计一个提醒系统",
        "微信浏览器弹窗怎么关",
        "他说别再提醒",
        "帮我设置提醒",
        "如果免确认开了会怎样",
        "检查 Linger 前后端源码",
        "你觉得这份草稿哪里需要改",
        "明天有什么提醒？",
    ]:
        assert not classify(text), text


def test_back_to_recommendation_no_replay(tmp_path, monkeypatch):
    calls = []

    async def model(*args, **kwargs):
        calls.append(True)
        yield "text", "可以考虑 A100 和 B200。"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        r = await c.post(
            "chat",
            json=dict(
                provider="openai",
                text="往复式的有什么推荐的吗",
                unified=True,
                auto_route=True,
            ),
        )
        assert "A100" in r.text
        await ask(c, "联网免确认在哪里设置", 1, quick_reads=True)
        _, card = await ask(c, "那继续吧", 1)
        assert "A100" in card["summary"] and "B200" in card["summary"]
        assert card["actions"][0] == dict(
            id="editSearch", label="编辑后搜索", ref="A100 最新价格"
        )
        assert len(calls) == 1 and not await get("jobs")

    asyncio.run(scenario(tmp_path, check))


def test_catalog_contract_and_ambiguous_requests(tmp_path):
    from core import self_help, affordances
    from pathlib import Path

    assert set(self_help.READERS) == set(affordances.CATALOG)
    for entry in affordances.ENTRIES:
        assert all(Path(path).is_file() for path in entry.implementation)

    async def check(c, get, post, wait):
        sid, card = await ask(c, "你有哪些功能")
        assert card["id"] == "catalog" and len(card["actions"]) == 8
        _, card = await ask(c, "不要打扰在哪设置", sid)
        assert {a["id"] for a in card["actions"]} == {"rhythm", "proactive"}
        _, card = await ask(c, "帮我关闭搜索免确认", sid, quick_reads=True)
        assert "没有修改" in card["summary"]
        assert not (await get("jobs"))

    asyncio.run(scenario(tmp_path, check))


def test_refresh_rechecks_same_subject(tmp_path):
    async def check(c, get, post, wait):
        sid, card = await ask(c, "本会话的目标进度怎么样")
        await post("plans", goal=True, title="别的会话", prompt="不要在这里显示")
        req = dict(help_id=card["id"], sid=sid, help_mid=card["mid"])
        fresh = await post("help/inspect", **req)
        assert "别的会话" not in str(fresh) and "未找到" in fresh["summary"]
        assert (
            await c.post("help/inspect", json={**req, "help_id": "files.roots"})
        ).status_code == 409
        assert (await c.post("help/inspect", json={**req, "sid": 0})).status_code == 409

    asyncio.run(scenario(tmp_path, check))


def test_resume_rechecks_sources_and_cannot_cross_sessions(tmp_path):
    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        store.db.execute("INSERT INTO sessions VALUES(1,'选购'),(2,'其他')")
        for name in ("A100", "B200"):
            store.add(1, "user", f"{name} 系列有什么推荐的")
            last = store.add(1, "assistant", "推荐 " + name)
        await ask(c, "你可以访问前后端源码的", 1)
        _, card = await ask(c, "那继续吧", 1)
        assert card["id"] == "product.resume" and "自身项目" not in str(card)
        assert [a["ref"] for a in card["actions"]] == ["B200 最新价格", "A100 最新价格"]
        req = dict(help_mid=card["mid"], help_id=card["id"], sid=1)
        assert (await post("help/inspect", **req))["actions"] == card["actions"]
        assert (await c.post("help/inspect", json={**req, "sid": 2})).status_code == 409
        assert (await get("history/1"))[-1]["help_card"] == card
        store.db.execute("UPDATE messages SET content='推荐 C300' WHERE id=?", (last,))
        assert (await c.post("help/inspect", json=req)).status_code == 409
        assert "help_card" not in (await get("history/1"))[-1]
        assert not await get("jobs")

    asyncio.run(scenario(tmp_path, check))


def test_event_followup_stays_on_message(tmp_path):
    from test_decision_events import make_run, card_for
    from core import decision_events

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        run = make_run(store)
        task = asyncio.create_task(decision_events.ask(run, {"tool": "search"}, 3))
        event = await card_for(run)
        run.pending[event["token"]].set_result(False)
        assert not await task
        for text in ("为什么刚才搜索还要确认", "为什么还要确认？"):
            _, card = await ask(c, text, 1)
            assert card["event_refs"] == [event["event_id"]]
            assert "已拒绝" in card["summary"]
        store.add(1, "user", "查另一款价格")
        for text in ("为什么还要确认？", "为什么刚才搜索还要确认"):
            _, card = await ask(c, text, 1)
            assert not card["event_refs"] and "具体原因未知" in card["summary"]
            assert "已拒绝" not in card["summary"]

    asyncio.run(scenario(tmp_path, check))
