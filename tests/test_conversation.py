import asyncio
from datetime import datetime
import json
import pytest
import agent
from core import conversation
from jobs import Jobs
from storage import Store
from test_stage3 import scenario
from pi_bridge import workspace
from memory import index


def test_local_language():
    fixed = datetime(2026, 12, 31, 21, 0)
    assert conversation.setting("每天晚上十点到早上七点别打扰我") == (
        "quiet",
        dict(start=22, end=7),
    )
    assert conversation.setting("每天最多提醒我两次") == ("cap", dict(cap=2))
    assert conversation.setting("每周五下午三点半提醒我写周报") == (
        "repeat",
        dict(cron="30 15 * * 5", text="写周报"),
    )
    assert conversation.setting("以后写代码时保持原有架构") == (
        "preference",
        dict(scene="编程", rule="保持原有架构"),
    )
    assert (
        conversation.setting("明天上午九点提醒我复查", fixed)[1]["due"]
        == datetime(2027, 1, 1, 9).timestamp()
    )
    assert not conversation.setting("比如明天上午九点提醒我复查")
    assert not conversation.setting("今天下午三点提醒我吗？")
    with pytest.raises(ValueError):
        conversation.setting("今天上午九点提醒我复查", fixed)


def test_approval_only(tmp_path):
    s = Store(tmp_path)
    jobs = Jobs(s)

    async def send(text, accept):
        r = agent.Run(s, 1, jobs)
        r.unified = True
        s.add(1, "user", text)
        task = asyncio.create_task(r.start("offline", text))
        cards = []
        while (ev := await asyncio.wait_for(r.queue.get(), 2)) is not None:
            if ev["kind"] == "approval":
                cards.append(ev["value"])
                r.pending[ev["value"]["token"]].set_result(accept)
        await task
        assert len(cards) == 1
        return r.answer

    s.db.execute("INSERT INTO sessions VALUES(1,'测试')")
    for text in [
        "每天最多提醒我两次",
        "每天晚上九点到早上六点别打扰我",
        "以后技术分析先给结论",
        "每天上午八点提醒我看日程",
    ]:
        asyncio.run(send(text, False))
    assert not s.rows("SELECT * FROM jobs") and not s.rows("SELECT * FROM preferences")
    assert s.rows("SELECT cap,start,end FROM rhythm") == [dict(cap=3, start=22, end=7)]
    for text in [
        "每天最多提醒我两次",
        "每天晚上九点到早上六点别打扰我",
        "以后技术分析先给结论",
        "每天上午八点提醒我看日程",
        "每天上午八点提醒我看日程",
    ]:
        assert asyncio.run(send(text, True))
    assert s.rows("SELECT cap,start,end FROM rhythm") == [dict(cap=2, start=21, end=6)]
    assert s.rows("SELECT rule FROM preferences") == [dict(rule="先给结论")]
    assert s.rows("SELECT cron FROM jobs") == [dict(cron="0 8 * * *")]
    assert "已取消" in asyncio.run(send("取消提醒 #1", True))
    assert "已停用" in asyncio.run(send("停用偏好 #1", True))
    assert not s.rows("SELECT id FROM preferences WHERE enabled=1")
    s.db.close()


def test_visible_thread_and_private_context(tmp_path, monkeypatch):
    s = Store(tmp_path)
    s.db.execute("INSERT INTO sessions VALUES(1,'原会话')")
    s.add(1, "user", "普通问题")
    key = next(iter(workspace.projects(s.root)))
    proj = conversation.branch(s.db, 1, key, None)
    child = proj["sid"]
    conversation.activate(s.db, 1, child)
    s.add(child, "user", "用户的私有源码问题")
    s.add(child, "assistant", "不应送给普通模型")
    assert conversation.route(s, 1, "继续")[0] == key
    assert conversation.route(s, 1, "灵儿，帮我修改这个项目的代码")[0] == key
    assert conversation.route(s, 1, "这个项目如何启动")[0] == key
    assert conversation.route(s, 1, "今天有什么安排？") == ("", None)
    assert conversation.route(s, 1, "以后写代码时先说明思路") == ("", None)
    assert conversation.branch(s.db, 1, key, None)["session"] == proj["session"]
    index.sync(s)
    assert not s.rows("SELECT * FROM recall_docs WHERE mid=2")

    async def fake(store, provider, messages, allow):
        assert (
            "普通问题" in str(messages)
            and "私有源码" not in str(messages)
            and "不应送给" not in str(messages)
        )
        yield "text", "普通回复"

    monkeypatch.setattr(agent, "model", fake)

    async def check(c, get, post, wait):
        result = await c.post(
            "chat",
            json=dict(
                text="吃什么好", provider="ollama", sid=1, unified=True, auto_route=True
            ),
        )
        assert "普通回复" in result.text
        assert conversation.route(s, 1, "继续") == ("", None)
        assert conversation.route(s, 1, "继续核对代码")[0] == key
        assert len((await get("home"))["sessions"]) == 1
        assert [r["content"] for r in await get("history/1")][:3] == [
            "普通问题",
            "用户的私有源码问题",
            "不应送给普通模型",
        ]
        assert await get("sessions/search?q=私有源码") == [1]
        await post("sessions/manage", ids=[1], action="archive")
        assert (
            s.rows("SELECT archived FROM session_flags WHERE sid=?", child)[0][
                "archived"
            ]
            == 1
        )
        await post("sessions/manage", ids=[1], action="restore")
        assert (
            s.rows("SELECT archived FROM session_flags WHERE sid=?", child)[0][
                "archived"
            ]
            == 0
        )

    asyncio.run(scenario(tmp_path, check))
    s.db.close()


def test_legacy_migration(tmp_path):
    s = Store(tmp_path)
    s.db.execute("INSERT INTO sessions VALUES(1,'旧项目')")
    s.db.execute("INSERT INTO pi_sessions VALUES(1,'abc','old')")
    s.add(1, "user", "旧项目请求")
    s.add(1, "assistant", "旧项目结果")

    async def check(c, get, post, wait):
        reply = await c.post(
            "chat",
            json=dict(
                text="/时间", provider="offline", sid=1, unified=True, auto_route=True
            ),
        )
        assert (
            reply.status_code == 200
            and json.loads(reply.text.splitlines()[0])["value"] == 1
        )
        assert len((await get("home"))["sessions"]) == 1
        assert [m["role"] for m in await get("history/1") if m["role"] != "tool"] == [
            "user",
            "assistant",
            "user",
            "assistant",
        ]
        assert conversation.current(s.db, 1)["session"] == "old"
        assert "旧项目" not in str(s.context(1))

    asyncio.run(scenario(tmp_path, check))
    s.db.close()


@pytest.mark.parametrize(
    "text",
    ["每天晚上12点提醒我睡觉", "每天早上18点提醒我出门", "明天下午零点提醒我开会"],
)
def test_ambiguous_clock(text):
    with pytest.raises(ValueError):
        conversation.setting(text)


def test_clock_boundaries():
    fixed = datetime(2026, 12, 31, 23, 50)
    for text, due in [
        ("明天9:30", datetime(2027, 1, 1, 9, 30)),
        ("20 分钟后", datetime(2027, 1, 1, 0, 10)),
        ("明天凌晨零点", datetime(2027, 1, 1)),
        ("明天中午十二点", datetime(2027, 1, 1, 12)),
    ]:
        assert conversation.setting(text + "提醒我交稿", fixed) == (
            "reminder",
            dict(due=due.timestamp(), text="交稿"),
        )
    assert (
        conversation.setting("下周一9点提醒我交稿", datetime(2027, 1, 3))[1]["due"]
        == datetime(2027, 1, 4, 9).timestamp()
    )


def test_repeat_tomorrow(tmp_path, monkeypatch):
    from jobs import Job
    import jobs
    from types import SimpleNamespace

    class Clock(datetime):
        @classmethod
        def now(cls):
            return cls(2026, 12, 31, 10)

    monkeypatch.setattr(conversation, "datetime", Clock)
    monkeypatch.setattr(
        jobs, "time", SimpleNamespace(time=lambda: Clock.now().timestamp())
    )
    s = Store(tmp_path)
    queue = Jobs(s)
    queue.create(Job(kind="reminder", text="交稿", cron="59 23 * * *"))
    before = s.rows("SELECT * FROM jobs")
    answer = asyncio.run(
        conversation.configure(agent.Run(s, 1, queue), "明天有什么安排？")
    )
    assert "2027-01-01" in answer and "23:59" in answer and "交稿" in answer
    assert s.rows("SELECT * FROM jobs") == before
    s.db.close()
