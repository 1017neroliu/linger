import asyncio
import json
import time
from datetime import date, datetime, timedelta

from storage import Store
from test_stage3 import scenario


def test_offline_goal_and_two_tabs(tmp_path):
    async def check(c, get, post, wait):
        data = dict(goal=True, title="会展", prompt="拟定提纲", request_id="new")
        creation = await post("plans", **data)
        assert creation == await post("plans", **data)
        state = await get("studio")
        assert len(state["goals"]) == 1 and not state["progress"]
        g = state["goals"][0]
        assert g["status"] == "已记录" and not g["steps"] and not g["version"]
        path = f"goals/{g['id']}"
        patch = dict(done=True, expected_revision=g["revision"], request_id="first")
        first = (await c.patch(path, json=patch)).raise_for_status().json()
        assert first["done"] and first["revision"] == g["revision"] + 1
        assert (await c.patch(path, json=patch)).json() == first
        for change in (dict(done=False), dict(request_id="other")):
            stale = await c.patch(path, json=patch | change)
            assert stale.status_code == 409 and stale.json()["current"] == first
        assert (await c.post(path + "/toggle")).status_code in (404, 405, 410)
        assert not (await get("today"))["goals"]

    asyncio.run(scenario(tmp_path, check))


async def chat(c, text, sid=0):
    res = await c.post(
        "chat",
        json=dict(
            text=text, sid=sid, provider="offline", unified=True, auto_route=True
        ),
    )
    events = [json.loads(x) for x in res.raise_for_status().text.splitlines()]
    return events[0]["value"], "".join(
        e["value"] for e in events if e["kind"] == "text"
    )


def test_demo_chat(tmp_path):
    async def check(c, get, post, wait):
        sid, reply = await chat(c, "周五给客户演示，帮我准备，别联系客户")
        assert "性能还是实施周期" in reply

        async def say(text):
            return (await chat(c, text, sid))[1]

        async def goal():
            return (await get("studio"))["goals"][0]

        assert "初稿" in await say("性能")
        g = await goal()
        assert len(g["steps"]) == 3 and g["version"] == 1 and g["gap"] == "性能数据"
        due = datetime.combine(
            date.fromisoformat(g["due_at"]), datetime.min.time()
        ).replace(hour=10)
        if due.timestamp() < time.time():
            due += timedelta(days=1)
        await post(
            "jobs", kind="reminder", text="客户演示", sid=sid, due=due.timestamp()
        )
        assert "确认改期" in await say("改到下周三，性能数据还没来")
        assert (await goal())["due_at"] == g["due_at"]
        assert "提醒" in await say("确认改期")
        assert (await goal())["due_at"] != g["due_at"]
        assert (await get("jobs"))[0]["due"] == due.timestamp()
        assert "性能数据" in await say("上次到哪了")
        assert "已改" in await say("确认调整提醒")
        assert (await get("jobs"))[0]["due"] != due.timestamp()
        assert "独立提醒" in await say("演示取消了，谢谢")
        assert not (await get("today"))["goals"]
        assert not [i for i in (await get("today"))["ideas"] if i.get("sid") == sid]
        assert len(await get(f"drafts/{g['draft']}")) == 1
        assert len(await get("jobs")) == 1

    asyncio.run(scenario(tmp_path, check))


def test_process_replay(tmp_path):
    import os
    import subprocess
    import sys
    from core import goal_service

    def run(phase, expected=0):
        result = subprocess.run(
            [sys.executable, "tests/goal_process.py", phase],
            env=dict(os.environ, LINGER_DATA=str(tmp_path)),
            timeout=40,
        )
        assert result.returncode == expected

    run("start")
    s = Store(tmp_path)
    for phase, code in [("generation", 71), ("save", 72), ("return", 73)]:
        run(phase, code)
        assert goal_service.read(s, 1)["version"] == int(phase == "return")
    run("retry")
    run("day2")
    run("day3")
    assert not goal_service.listing(s, active=True)
    assert len(s.rows("SELECT * FROM versions")) == 1
    assert len(s.rows("SELECT * FROM activity_items WHERE draft IS NOT NULL")) == 1
    assert s.rows("SELECT kind,status FROM jobs") == [
        dict(kind="reminder", status="等待中")
    ]
    assert not s.rows("SELECT * FROM usage")


def test_choices_pause_and_done(tmp_path):
    async def check(c, get, post, wait):
        for title in ("第一份", "第二份"):
            plan = await post(
                "plans", goal=True, title=title, prompt="保密材料" + title
            )
        sid, reply = await chat(c, "接着做")
        assert "保密材料" not in reply and "第一份" in reply and "第二份" in reply
        assert "第二份" in (await chat(c, "1", sid))[1]
        assert "暂停" in (await chat(c, "先放一下", sid))[1]
        sid = plan["sid"]
        assert len((await get("today"))["goals"]) == 1
        assert not [
            item for item in (await get("today"))["ideas"] if item.get("sid") == sid
        ]
        assert "第二份" in (await chat(c, "继续上次", sid))[1]
        assert len((await get("today"))["goals"]) == 2
        assert "已完成" in (await chat(c, "已经交了", sid))[1]
        assert len((await get("today"))["goals"]) == 1

    asyncio.run(scenario(tmp_path, check))


def test_stop_running_and_never_retry(tmp_path, monkeypatch):
    import jobs

    started = asyncio.Event()
    cancelled = asyncio.Event()
    calls = []

    async def slow(store, provider, messages, allow):
        calls.append(provider)
        assert not allow
        started.set()
        try:
            await asyncio.sleep(30)
            yield "text", "不应交付"
        finally:
            cancelled.set()

    monkeypatch.setattr(jobs, "model", slow)

    async def check(c, get, post, wait):
        d = await post(
            "plans", goal=True, title="演示", prompt="准备", provider="ollama"
        )
        await asyncio.wait_for(started.wait(), 4)
        assert "已取消" in (await chat(c, "演示取消了，谢谢", d["sid"]))[1]
        await asyncio.wait_for(cancelled.wait(), 2)
        j = (await get("jobs"))[0]
        assert j["status"] == "已取消"
        assert (
            await c.post(f"jobs/{j['id']}/retry", json={"runs": 0})
        ).status_code == 409
        assert not await get(f"drafts/{d['draft']}")
        assert calls == ["ollama"] and not await get("activity")

    asyncio.run(scenario(tmp_path, check))


def test_recovery_requires_unchanged_authority_and_input(tmp_path, monkeypatch):
    from jobs import Jobs
    from core import goal_service
    from recall import signature
    import pytest
    import jobs

    async def fake(store, provider, messages, allow):
        assert not allow
        yield "text", "完成初稿"

    monkeypatch.setattr(jobs, "model", fake)

    async def check(c, get, post, wait):
        d = await post(
            "plans", goal=True, title="第一份", prompt="写一份草稿", provider="ollama"
        )
        j = await wait((await get("jobs"))[0]["id"])
        assert j["status"] == "完成"
        assert (
            await c.post(f"jobs/{j['id']}/again", json={"runs": 1})
        ).status_code == 409
        await post(f"drafts/{d['draft']}", revision=1, body="用户修改")

    asyncio.run(scenario(tmp_path, check))
    store = Store(tmp_path)
    jobs_manager = Jobs(store)
    db = store.db
    g = goal_service.read(store, 1)
    assert g["version"] == 2
    db.execute(
        "INSERT INTO jobs(sid,kind,text,provider,target,due,status,cron) VALUES(?,'agent','输入','ollama',?,0,'运行中','')",
        (g["sid"], store.target("ollama")),
    )
    db.execute("INSERT INTO writing VALUES(2,?,2,'修改')", (g["draft"],))
    goal_service.authorize(store, 1, 2)
    jobs_manager.recover()
    assert goal_service.read(store, 1)["status"] == "结果待核实"
    source = db.execute(
        "SELECT content FROM messages WHERE id=?", (g["source_mid"],)
    ).fetchone()[0]
    digest = signature(f"会话 {g['sid']} · 消息 {g['source_mid']}", source)
    for sql, args in [
        ("UPDATE goal_grants SET revoked=1", ()),
        ("UPDATE config SET model='changed' WHERE provider='ollama'", ()),
        ("UPDATE limits_config SET per_task=1", ()),
        ("UPDATE goal_state SET revision=revision+1", ()),
        ("UPDATE jobs SET text='changed' WHERE id=2", ()),
        ("INSERT INTO excluded VALUES(?)", (digest,)),
        ("UPDATE messages SET content='已删除' WHERE id=?", (g["source_mid"],)),
        ("DELETE FROM versions WHERE revision=2", ()),
    ]:
        db.execute("BEGIN IMMEDIATE")
        try:
            db.execute(sql, args)
            with pytest.raises(ValueError):
                jobs_manager.retry(2, 0)
        finally:
            db.rollback()
    jobs_manager.retry(2, 0)
    assert goal_service.read(store, 1)["status"] == "执行中"


def test_step_and_reminder_confirmations(tmp_path):
    async def check(c, get, post, wait):
        sid, _ = await chat(c, "周五给客户演示，帮我准备，别联系客户")
        await chat(c, "性能", sid)
        g = await get("goals/1")

        async def patch(value, **change):
            response = await c.patch(
                "goals/1",
                json=dict(
                    request_id=str(value["revision"]),
                    expected_revision=value["revision"],
                    **change,
                ),
            )
            return response.raise_for_status().json()

        g = await patch(g, action="supply", material="本机测试数据：P95 100 ms")
        assert g["version"] == 2 and not g["gap"]
        step = g["steps"][1]
        g = await patch(g, step_id=step["id"], done=True)
        assert g["steps"][1]["status"] == "已完成" and not g["done"]
        for n in (1, 2):
            await post(
                "jobs",
                kind="reminder",
                text=f"客户演示 {n}",
                sid=sid,
                due=time.time() + 3600 * n,
            )
        old = await get("jobs")
        before = g["steps"][:2]
        g = await patch(
            g, action="propose", due=(date.today() + timedelta(days=10)).isoformat()
        )
        assert len(g["changes"]) == 2
        g = await patch(g, action="confirm_date")
        assert g["steps"][:2] == before and g["version"] == 2
        await post(f"jobs/{old[0]['id']}/cancel")
        assert (
            await c.patch(
                "goals/1",
                json=dict(
                    action="confirm_reminders",
                    request_id="stale",
                    expected_revision=g["revision"],
                ),
            )
        ).status_code == 400
        assert (await get("jobs"))[-1]["due"] == old[-1]["due"]
        g = await patch(g, action="reject")
        assert not g["changes"] and g["version"] == 2

    asyncio.run(scenario(tmp_path, check))
