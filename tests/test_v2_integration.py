"""跨模块验收，走真实 FastAPI 路由和临时 SQLite。"""

import asyncio
import json
from datetime import date

import integrations
from test_stage3 import scenario


async def say(client, text, sid=0):
    r = await client.post(
        "chat",
        json=dict(
            provider="offline", unified=True, auto_route=True, text=text, sid=sid
        ),
    )
    events = [json.loads(line) for line in r.raise_for_status().text.splitlines()]
    assert not any(e["kind"] in ("approval", "error") for e in events), events
    return events[0]["value"], "".join(
        e["value"] for e in events if e["kind"] == "text"
    )


def test_mail_versions_never_send(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(integrations, "mail", lambda *args: sent.append(args))

    async def check(client, get, post, wait):
        sid, first = await say(client, "你替我写封信，先别发")
        assert "邮件草稿 v1" in first and "未发送" in first
        _, second = await say(client, "改写一版", sid)
        assert "邮件草稿 v2" in second and "未发送" in second
        _, reply = await say(client, "第二版好", sid)
        assert "v2" in reply and "未发送" in reply
        assert not sent and not await get("jobs")
        assert "邮件草稿 v2" not in (await say(client, "第二版好"))[1]

    asyncio.run(scenario(tmp_path, check))


def test_goal_change_not_reminder(tmp_path):
    async def check(client, get, post, wait):
        sid, _ = await say(client, "周五给客户演示，帮我准备，别联系客户")
        await say(client, "性能", sid)
        assert "确认改期" in (await say(client, "改到下周三", sid))[1]
        assert not await get("jobs")
        await say(client, "确认改期", sid)
        assert "性能数据" in (await say(client, "上次到哪了", sid))[1]
        await say(client, "演示取消了，谢谢", sid)
        assert not (await get("today"))["goals"]
        assert not (await get("proactive"))["items"]

    asyncio.run(scenario(tmp_path, check))


def test_calendar_chat_and_failure(tmp_path):
    async def check(client, get, post, wait):
        await post(
            "calendar",
            content="BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:1\nSUMMARY:产品复盘\nDTSTART;VALUE=DATE:"
            + date.today().strftime("%Y%m%d")
            + "\nEND:VEVENT\nEND:VCALENDAR",
        )
        sid, reply = await say(client, "今天有什么安排？")
        assert "产品复盘" in reply and "ICS" in reply and "未连接" not in reply
        assert (await get("today"))["calendar"]["events"][0]["title"] == "产品复盘"
        assert (
            await client.post("calendar", json={"content": "bad"})
        ).status_code == 422
        assert "未知" in (await say(client, "今天有什么安排？", sid))[1]
        await post("calendar/disconnect")
        assert "未连接" in (await say(client, "今天有什么安排？", sid))[1]

    asyncio.run(scenario(tmp_path, check))


def test_spoken_dates():
    from datetime import datetime
    from core.conversation import setting

    now = datetime(2026, 12, 28, 23, 0)
    for phrase in ("明儿早八点叫我喝水", "明早八点提醒喝水"):
        assert setting(phrase, now) == (
            "reminder",
            dict(text="喝水", due=datetime(2026, 12, 29, 8).timestamp()),
        )
    assert setting("礼拜五叫我交稿", now) == (
        "clarify_time",
        dict(day="2027-01-01", text="交稿"),
    )
    assert setting("礼拜三都排了啥", now) == ("agenda", {"offset": 2})
    assert setting("明早8点提醒我礼拜五叫我交稿", now)[1]["text"] == "礼拜五叫我交稿"
    assert setting("叫我小陈", now)[0] == "address"


def test_calendar_limits():
    import pytest
    from core.calendar_local import expand

    data = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:a\nDTSTART:20261229T090000\nRRULE:FREQ=DAILY;INTERVAL=0;COUNT=3\nEND:VEVENT\nEND:VCALENDAR"
    with pytest.raises(ValueError):
        expand(data, date.today())


def test_real_goal_change_review(tmp_path):
    async def check(client, get, post, wait):
        sid, _ = await say(client, "周五给客户演示，帮我准备，别联系客户")
        await say(client, "性能", sid)
        assert not (await get("proactive"))["items"]
        await say(client, "改到下周三", sid)
        assert not (await get("proactive"))["items"]
        await say(client, "确认改期", sid)
        tips = (await get("proactive"))["items"]
        assert (
            len(tips) == 1 and "截止时间" in tips[0]["reason"] and not tips[0]["ready"]
        )
        await say(client, "先放一下", sid)
        assert not (await get("proactive"))["items"]

    asyncio.run(scenario(tmp_path, check))
