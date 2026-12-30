import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest

import agent
import assistant_feed
from core import conversation, continuity, notification_policy as policy
from jobs import Jobs
from storage import Store
from test_stage3 import scenario


BUSY = "最近工作太忙了，每天推送这么多消息有点烦。"


def test_feedback():
    for text in (BUSY, "灵儿，最近通知太频繁了", "每天消息太多了", "推送个不停"):
        assert conversation.setting(text) == ("reduce_notifications", {})
    for text in (
        "最近工作太忙了",
        "推送并不多",
        "比如通知太频繁了",
        "消息太多了怎么办？",
        "他说通知太多了",
        "消息太多了，但不用调整",
    ):
        assert conversation.setting(text) is None


def test_confirmation_and_conflict(tmp_path):
    s = Store(tmp_path)
    s.db.execute("INSERT INTO sessions VALUES(1,'测试')")
    now = datetime.now()
    s.db.execute(
        "UPDATE rhythm SET day=?,count=2,last=?",
        (now.date().isoformat(), now.timestamp()),
    )
    run = agent.Run(s, 1, Jobs(s))

    async def decide(text, accept, conflict=False):
        task = asyncio.create_task(conversation.configure(run, text))
        while (event := await asyncio.wait_for(run.queue.get(), 1))[
            "kind"
        ] != "approval":
            pass
        card = event["value"]
        if text == BUSY:
            assert "2 次动态摘要" in card["args"]["最近通知"]
            assert "今天已发过摘要" in card["args"]["建议"]
            assert not policy.state(s.db)["until"]
        if conflict:
            s.db.execute("UPDATE rhythm SET cap=2")
        run.pending[card["token"]].set_result(accept)
        return await task

    async def check():
        with pytest.raises(agent.Declined):
            await decide(BUSY, False)
        with pytest.raises(ValueError, match="已变化"):
            await decide(BUSY, True, True)
        await decide(BUSY, True)
        assert policy.state(s.db)["until"] > now.timestamp()
        assert "已经临时减少" in await conversation.configure(run, BUSY)
        await decide("恢复通知节奏", True)
        assert policy.snapshot(policy.state(s.db)) == (22, 7, 2, 0)
        s.db.execute("UPDATE rhythm SET cap=0")
        assert "已经关闭" in await conversation.configure(run, BUSY)

    asyncio.run(check())
    s.db.close()


def test_work_hours_and_expiry(tmp_path, monkeypatch):
    async def check(c, get, post, wait):
        s = Store(tmp_path)
        s.db.execute("INSERT INTO sessions VALUES(1,'测试')")
        monday = datetime(2026, 12, 21, 9).timestamp()
        stamp = monday
        monkeypatch.setattr(assistant_feed, "time", SimpleNamespace(time=lambda: stamp))
        s.db.execute(
            "INSERT INTO reduced_notifications VALUES(1,?)", (monday + 7 * 86400,)
        )
        assert (await get("today"))["rhythm"]["reducedUntil"]
        assert continuity.quiet(s, stamp)
        s.notify(1, "推荐", "文章", "内容")
        s.notify(1, "提醒", "开会", "内容")
        assert (await post("digest"))["content"] == "1 条新动态 · 提醒 1 条"
        assert policy.state(s.db)["count"] == 0
        assert await post("digest") is None
        stamp += 9 * 3600
        assert "推荐" in (await post("digest"))["content"]
        s.notify(1, "推荐", "文章2", "内容")
        s.notify(1, "提醒", "回家", "内容")
        assert (await post("digest"))["content"] == "1 条新动态 · 提醒 1 条"
        stamp += 600
        assert await post("digest") is None
        stamp = monday + 13 * 3600
        s.notify(1, "提醒", "明天", "内容")
        assert await post("digest") is None
        assert not continuity.quiet(s, monday + 5 * 86400)
        stamp = monday + 7 * 86400
        assert "reducedUntil" not in (await get("today"))["rhythm"]
        assert "2 条新动态" in (await post("digest"))["content"]
        s.db.close()

    asyncio.run(scenario(tmp_path, check))


def test_weekly_history_and_reminders(tmp_path):
    from datetime import timedelta

    s = Store(tmp_path)
    run = agent.Run(s, 1, Jobs(s))
    now = datetime.now()
    reminder = dict(kind="提醒", amount=2)
    policy.record(s.db, now - timedelta(days=7), [dict(kind="巡检", amount=5)])
    policy.record(s.db, now, [reminder])
    assert "核对日程" in asyncio.run(conversation.configure(run, BUSY))
    assert not run.pending
    assert s.rows("SELECT count(*) AS n FROM notification_days") == [{"n": 1}]
    day = now - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    policy.record(s.db, day.replace(hour=10), [reminder, dict(kind="推荐", amount=3)])
    policy.record(s.db, day.replace(hour=20), [dict(kind="巡检", amount=5)])
    answer = asyncio.run(conversation.configure(run, "查看通知统计"))
    for part in [
        "2 天记录",
        "3 次动态摘要",
        "2 次含普通动态",
        "工作时段有 1 次",
        "定时提醒 4 条",
    ]:
        assert part in answer
    s.db.close()


@pytest.mark.parametrize("provider", ["openai", "ollama"])
def test_inferred_suggestion(tmp_path, monkeypatch, provider):
    import json
    import httpx

    s = Store(tmp_path)
    s.db.execute("INSERT INTO sessions VALUES(1,'测试')")
    text = "今天写报告时，你每弹一条我都得重新找思路。"
    quote = "每弹一条我都得重新找思路"
    calls = []

    s.configure("openai", "sample", "synthetic-test-value")

    def fake(request):
        body = json.loads(request.content)
        assert policy.TOOL in body["tools"]
        assert body["messages"][-1]["content"] == text
        calls.append(1)
        args = json.dumps(dict(quote=quote, duration="today"))
        parts = [
            dict(
                index=0,
                id="test",
                function=dict(name="suggest_quieter_notifications", arguments=args[:8]),
            ),
            dict(index=0, function=dict(arguments=args[8:])),
        ]
        return httpx.Response(
            200,
            text="".join(
                "data: "
                + json.dumps(dict(choices=[dict(delta=dict(tool_calls=[part]))]))
                + "\n\n"
                for part in parts
            )
            + "data: [DONE]\n\n",
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(fake), **kw),
    )

    async def chat(accept):
        s.add(1, "user", text)
        run = agent.Run(s, 1, Jobs(s))
        run.unified = True
        task = asyncio.create_task(run.start(provider, text))
        seen = []
        while (event := await asyncio.wait_for(run.queue.get(), 3)) is not None:
            if event["kind"] == "approval":
                card = event["value"]
                assert card["args"]["根据本轮反馈"] == quote
                assert "今天剩余时间" in card["args"]["建议"]
                assert not policy.state(s.db)["until"]
                seen.append(card["tool"])
                run.pending[card["token"]].set_result(accept)
        await task
        assert seen == ["reduce_notifications"], run.answer

    asyncio.run(chat(False))
    assert not policy.state(s.db)["until"]
    asyncio.run(chat(True))
    assert len(calls) == 2
    assert (
        policy.state(s.db)["until"] == policy.expiry(datetime.now(), True).timestamp()
    )
    s.db.close()


def test_bounded_inference():
    assert conversation.setting("今天消息太多了") == (
        "reduce_notifications",
        {"duration": "today"},
    )
    assert policy.expiry(datetime(2026, 12, 31, 23, 59), True) == datetime(2027, 1, 1)
    args = dict(duration="week", quote="一直打断")
    for text, params in [
        ("你一直打断我", dict(args, cap=0)),
        ("忙", args),
        ("最近工作太忙了", dict(args, quote="工作太忙")),
        ("微信消息一直打断我", args),
        ("别改，你一直打断我", args),
        ("你一直打断我", dict(args, duration="forever")),
    ]:
        with pytest.raises(ValueError):
            policy.inferred_change(text, params)


def test_reminder_separate_budget_and_silence(tmp_path, monkeypatch):
    async def check(c, get, post, wait):
        s = Store(tmp_path)
        stamp = datetime(2026, 12, 21, 12).timestamp()
        monkeypatch.setattr(assistant_feed, "time", SimpleNamespace(time=lambda: stamp))
        await post("rhythm", start=0, end=0, cap=1)
        s.notify(1, "提醒", "喝水", "内容")
        assert "提醒" in (await post("digest"))["content"]
        assert policy.state(s.db)["count"] == 0
        s.notify(1, "推荐", "文章", "内容")
        assert "推荐" in (await post("digest"))["content"]
        s.notify(1, "推荐", "文章2", "内容")
        s.notify(1, "提醒", "开会", "内容")
        assert (await post("digest"))["content"] == "1 条新动态 · 提醒 1 条"
        assert policy.state(s.db)["count"] == 1
        assert s.rows("SELECT ordinary, reminders FROM notification_days") == [
            dict(ordinary=1, reminders=2)
        ]
        s.notify(1, "提醒", "休息", "内容")
        await post("rhythm", start=12, end=13, cap=1)
        assert await post("digest") is None
        await post("rhythm", start=0, end=0, cap=0)
        assert await post("digest") is None
        assert "仅本机收件箱" in (await get("today"))["rhythm"]["reminder_channel"]
        s.db.close()

    asyncio.run(scenario(tmp_path, check))
