import asyncio
import json
import time

import agent
import studio
from storage import Store, atomic
from test_stage3 import scenario


def test_inbox_isolation_and_limits(tmp_path, monkeypatch):
    values = iter(["A01", "A01", "A02"])
    monkeypatch.setattr(
        studio, "webpage", lambda *a, **k: "<body><p>" + next(values) + "</p></body>"
    )

    async def check(c, get, post, wait):
        s = Store(tmp_path)
        s.db.execute("INSERT INTO sessions VALUES(1,'[test] A')")
        s.add(1, "user", "original")
        before = await get("history/1")
        watch = await post(
            "watches",
            sid=1,
            url="https://example.org",
            title="protocol",
            start=0,
            end=0,
        )
        await wait(watch["id"])
        for n in (2, 3):
            await post(f"watches/{watch['id']}/run")
            await wait(watch["id"], n)
        assert await get("history/1") == before
        assert len(s.rows("SELECT * FROM messages")) == 1
        rows = await get("activity")
        assert len(rows) == 1 and rows[0]["sid"] == 1
        key = rows[0]["id"]
        assert (await get("today"))["unread"] == 1
        await post("rhythm", start=0, end=0, cap=0)
        assert await post("digest") is None
        hour = time.localtime().tm_hour
        await post("rhythm", start=hour, end=(hour + 2) % 24, cap=1)
        assert await post("digest") is None
        s.notify(1, "提醒", "提醒测试", "正文")
        await post("rhythm", start=0, end=0, cap=1)
        summary = (await post("digest"))["content"]
        assert "2 条新动态" in summary and "巡检" in summary and "提醒" in summary
        extra = (await get("activity"))[0]["id"]
        await post(f"activity/{extra}/read")
        assert await post("digest") is None
        await post(f"activity/{key}/later")
        assert (await get("today"))["unread"] == 0
        assert "A02" in (await post(f"activity/{key}/open"))["content"]
        await post(f"activity/{key}/unread")
        assert (await get("today"))["unread"] == 1
        assert await get("sessions/search?q=original") == [1]
        await post("sessions/manage", ids=[1], action="clear-tests")
        assert (await get("home"))["sessions"][0]["archived"]
        await post("sessions/manage", ids=[1], action="restore")
        await post("sessions/manage", ids=[1], action="pin")
        await post("sessions/manage", ids=[1], action="rename", title="renamed")
        assert (await get("home"))["sessions"][0]["pinned"]
        assert (
            await c.post("sessions/manage", json=dict(ids=[1], action="clear-tests"))
        ).status_code == 400
        s.add(1, "assistant", "决定保留前文。" + "字" * 15000 + "结尾")
        info = await get("context/1")
        assert (
            info["used"] <= 10000
            and "决定保留前文" in info["summary"]
            and s.context(1)[1][-1]["content"].endswith("结尾")
        )

    asyncio.run(scenario(tmp_path, check))


def test_feed_feedback_and_goals(tmp_path, monkeypatch):
    async def fake(store, provider, messages, allow_tools, *, response_format):
        assert not allow_tools and response_format["json_schema"]["strict"]
        yield (
            "text",
            json.dumps(
                dict(
                    items=[
                        dict(
                            index=i,
                            topic="group" + chr(65 + i // 2),
                            title="action" + str(i),
                            value="result" + str(i),
                            minutes=7,
                        )
                        for i in range(4)
                    ]
                )
            ),
        )

    monkeypatch.setattr(agent, "model", fake)

    async def check(c, get, post, wait):
        s = Store(tmp_path)
        atomic(s.memory / "USER.md", "recordA\nrecordB\nrecordC\nrecordD")
        assert (
            await c.post("ideas/generate", json=dict(provider="ollama"))
        ).status_code == 403
        assert (await post("ideas/generate", provider="ollama", consent=True))[
            "count"
        ] == 4
        a, b, c1, d = (await get("today"))["ideas"]
        await post("ideas/feedback", key=a["key"], choice="reject")
        assert [v["key"] for v in (await get("today"))["ideas"]] == [
            c1["key"],
            d["key"],
        ]
        assert s.rows("SELECT until FROM feedback")[0]["until"] >= time.time() + 604790
        await post("ideas/feedback", key=c1["key"], choice="start")
        assert (await get("today"))["ideas"][0]["score"]
        s.db.execute("INSERT INTO goals VALUES(1,1,'G','P',0)")
        s.db.execute("INSERT INTO drafts VALUES(1,1,'T','md',1)")
        studio.save_version(s, 1, 0, "下一步：STEP", "")
        await post("jobs", kind="reminder", due=time.time() + 600, text="due")
        today = await get("today")
        assert (
            today["goals"][0]["step"] == "待确认 · STEP"
            and today["reminders"][0]["text"] == "due"
        )
        (await c.patch("goals/1",json=dict(done=True,expected_revision=today["goals"][0]["revision"],request_id="done"))).raise_for_status()
        assert not (await get("today"))["goals"]

    asyncio.run(scenario(tmp_path, check))


def test_activity_detail_folders_and_later_cycle(tmp_path):
    async def check(c, get, post, wait):
        store = Store(tmp_path)
        ident = store.notify(0, "提醒", "例会", "会议室 3")
        detail = await c.get(f"activity/{ident}")
        assert detail.status_code == 200 and detail.json()["content"] == "会议室 3"
        assert len(await get("activity?folder=unread")) == 1
        await post(f"activity/{ident}/later")
        assert not await get("activity?folder=unread")
        later = await get("activity?folder=later")
        assert len(later) == 1 and later[0]["later"] > time.time()
        await post(f"activity/{ident}/unread")
        assert len(await get("activity?folder=unread")) == 1
        await post(f"activity/{ident}/read")
        assert len(await get("activity?folder=read")) == 1

    asyncio.run(scenario(tmp_path, check))
