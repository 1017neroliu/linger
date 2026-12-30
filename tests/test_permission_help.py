import asyncio
import json

import agent
from test_stage3 import scenario


async def chat(c, text, sid=0, quick=True, provider="openai"):
    response = await asyncio.wait_for(
        c.post(
            "chat",
            json=dict(
                text=text,
                sid=sid,
                provider=provider,
                unified=True,
                auto_route=True,
                quick_reads=quick,
            ),
        ),
        5,
    )
    events = [
        json.loads(line) for line in response.raise_for_status().text.splitlines()
    ]
    assert not any(e["kind"] in ("error", "approval") for e in events), events
    return (
        events[0]["value"],
        "".join(e["value"] for e in events if e["kind"] == "text"),
        events,
    )


def test_product_and_permission_followup(tmp_path, monkeypatch):
    calls = []
    searches = []

    async def execute(store, tool, args, *rest):
        searches.append((tool, args))
        return "公开搜索结果"

    monkeypatch.setattr(agent, "execute", execute)

    async def model(store, provider, messages, allow):
        calls.append((messages, allow))
        yield "text", "往复式剃须刀"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        sid, _, _ = await chat(c, "如果胡子很硬是不是不推荐使用电动剃须刀")
        await chat(c, "往复式的有什么推荐的吗", sid)
        assert not calls[-1][1] and "电动剃须刀" in str(calls[-1][0])
        assert len(calls) == 2
        for text in (
            "以后这种弹窗是不是可以直接访问，不需要请求确认",
            "在哪里设置，找不到",
            "linger页面在哪里设置",
            "你可以访问前后端源码的",
        ):
            _, answer, events = await chat(c, text, sid)
            assert "设置 → 数据与安全 → 公开网页与查询免确认" in answer
            assert "已开启" in answer and "本轮" in answer
            assert any(e["kind"] == "open_read_settings" for e in events)
        assert "工作区" in answer and "/项目" in answer
        assert len(calls) == 2 and not await get("jobs")
        assert (
            sum(
                bool(row.get("open_read_settings"))
                for row in await get(f"history/{sid}")
            )
            == 4
        )
        _, answer, _ = await chat(
            c, "联网搜索怎么关闭确认弹窗", quick=False, provider="offline"
        )
        assert "未开启" in answer and "没有修改" in answer
        _, answer, _ = await chat(c, "在哪里设置，找不到")
        assert "数据与安全" not in answer
        await chat(c, "帮我搜一下往复式剃须刀最新价格", sid)
        assert searches == [("search", {"query": "往复式剃须刀最新价格"})]

    asyncio.run(scenario(tmp_path, check))


def test_actual_search_denial_explains_reason(tmp_path, monkeypatch):
    async def model(store, provider, messages, allow):
        yield "call", dict(
            id="one",
            function=dict(
                name="search", arguments=json.dumps({"query": "往复式剃须刀 最新价格"})
            ),
        )

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        task = asyncio.create_task(
            c.post(
                "chat",
                json=dict(
                    provider="openai",
                    text="帮我查查往复式的价格",
                    quick_reads=True,
                    unified=True,
                    auto_route=True,
                ),
            )
        )
        for _ in range(200):
            run = c._transport.app.state.active_chats.get(1)
            if run and run.pending:
                break
            if task.done():
                raise AssertionError(task.result().text)
            await asyncio.sleep(0.01)
        await post("decision", token=next(iter(run.pending)), accept=False)
        card = next(
            e["value"]
            for e in map(json.loads, (await task).text.splitlines())
            if e["kind"] == "approval"
        )
        assert "本轮原文" in card["reason"]
        _, answer, _ = await chat(c, "为什么还要确认？", 1)
        assert card["reason"] in answer and "最新价格" not in answer
        _, answer, _ = await chat(c, "在哪里设置", 1, quick=False)
        assert "未开启" in answer

    asyncio.run(scenario(tmp_path, check))


def test_existing_chat_and_separate_topics(tmp_path, monkeypatch):
    from core.read_policy import settings_help
    from core.turn_request import interpret
    from storage import Store
    from pathlib import Path

    store = Store(tmp_path)
    store.db.execute("INSERT INTO sessions VALUES (1,'旧对话')")
    store.add(1, "user", "以后这种弹窗是不是可以直接访问，不需要请求确认")
    store.add(1, "assistant", "请去客户端设置")
    assert "数据与安全" in settings_help(store, 1, "在哪里设置，找不到", True)
    store.add(1, "user", "linger页面在哪里设置")
    monkeypatch.setenv("LINGER_PI_PROJECTS", str(Path(tmp_path) / "missing"))
    result = settings_help(store, 1, "你可以访问前后端源码的", True)
    assert "未配置" in result and "/项目" not in result
    for text in (
        "微信浏览器弹窗怎么设置",
        "请检查 Linger 源码里的搜索免确认逻辑",
        "帮我联网搜索如何设置浏览器通知权限",
    ):
        assert not settings_help(store, 1, text, True)
    store.add(1, "user", "换个话题，聊聊闹钟")
    assert not settings_help(store, 1, "在哪里设置", True)
    assert not interpret("哪款比较好，有什么推荐的").allows_tool("search")
    for text in (
        "联网查一下有什么推荐的",
        "有什么推荐的？查查今天的价格",
        "有什么推荐的？给官网链接",
    ):
        assert interpret(text).task != "recommendation"
    store.db.close()
