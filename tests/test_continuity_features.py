import asyncio
import json
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import agent
from core import continuity, plan_review
from core.execution import Execution
from memory import graph
from pi_bridge import workspace, history
from recall import search
from storage import Store, atomic
from test_stage3 import scenario
from test_acceptance import run_chat


def test_knowledge_visibility_and_revoke(tmp_path, monkeypatch):
    store = Store(tmp_path)
    mid = store.add(1, "user", "青山选用SQLite存储任务")
    hit = search(store, "青山")[0]
    prompts = []

    async def fake(store, provider, messages, allow):
        prompts.append(messages[0]["content"])
        yield "text", "收到"

    monkeypatch.setattr(agent, "model", fake)

    async def create(c, get, post, wait):
        body = dict(
            subject="青山",
            subject_kind="项目",
            relation="采用",
            object="SQLite",
            object_kind="技术",
            source=hit["digest"],
        )
        pending = await get("knowledge/suggestions")
        assert pending[0]["proposal"]["object"] == "SQLite"
        assert not await get("knowledge")
        await post("knowledge", **body)
        assert not await get("knowledge/suggestions")
        assert (await c.post("knowledge", json=body)).status_code == 409
        edges = await get("knowledge")
        assert edges[0]["right"] == "SQLite"
        assert edges[0]["source"] == f"会话 1 · 消息 {mid}"

    asyncio.run(scenario(tmp_path, create))
    run_chat(store, 2, "青山用什么", "openai", False)
    run_chat(store, 3, "青山用什么", "openai", True)
    assert "SQLite" not in prompts[0] and "SQLite" in prompts[1]
    store.db.execute("INSERT INTO session_flags VALUES(1,0,1)")
    assert not graph.related(store, "青山")
    store.db.execute("DELETE FROM session_flags")
    store.db.execute("INSERT INTO excluded VALUES(?)", (hit["digest"],))
    assert not graph.related(store, "青山") and not store.rows(
        "SELECT id FROM knowledge_links"
    )
    store.db.close()


def test_project_timeline_attention(tmp_path, monkeypatch):
    root = tmp_path / "demo"
    root.mkdir()
    monkeypatch.setenv("LINGER_PI_PROJECTS", str(root))
    s = Store(tmp_path / "data")
    key = next(iter(workspace.projects(s.root)))
    s.db.execute("INSERT INTO sessions VALUES(1,'测试')")
    s.db.execute("INSERT INTO pi_sessions VALUES(1,?,'example')", (key,))
    s.db.execute("UPDATE rhythm SET start=0,end=0,cap=3")
    mid = s.add(1, "user", "核对检索")
    run = SimpleNamespace(store=s, sid=1, project_key=key)
    run.turn = continuity.begin(run)
    continuity.record_check(
        run,
        True,
        "python -m pytest",
        {"content": [{"text": "private sample: 3 passed, 1 failed"}]},
    )
    s.add(1, "tool", "Pi · 已写入 memory/index.py")
    s.add(1, "assistant", "下一步：核验历史数据")
    continuity.finish(run)

    async def check(c, get, post, wait):
        url = f"projects/{key}/timeline"
        row = (await get(url))[0]
        assert row["checks_detail"][0]["summary"] == "3 passed, 1 failed"
        assert "private sample" not in str(row)
        assert row["files"] == ["memory/index.py"] and row["failed"] == 1
        assert "历史数据" in row["suggestion"] and not row["next_step"]
        payload = dict(decision="采用SQLite", next_step="复查时间索引", revision=0)
        await post(url + f"/{mid}", **payload)
        assert (await c.post(url + f"/{mid}", json=payload)).status_code == 409
        assert not (await get("today"))["focus"]
        s.db.execute("UPDATE project_turns SET finished=?", (time.time() - 3600,))
        item = (await get("today"))["focus"]
        assert "复查时间索引" in item["title"]
        await post("attention", key=item["key"], action="稍后")
        assert not (await get("today"))["focus"]
        await post("attention", key=item["key"], action="恢复")
        await post("attention", key=item["key"], action="暂停项目")
        assert not (await get("today"))["focus"]
        await post("attention", key="project:" + key, action="恢复")
        assert len(await get("knowledge?project=" + key)) == 4
        assert not await get("knowledge")
        assert any("复查时间索引" in r["receipt"] for r in history.recent(s, key))
        s.db.execute("UPDATE rhythm SET cap=0")
        assert not (await get("today"))["focus"]
        s.db.execute("INSERT INTO session_flags VALUES(1,0,1)")
        assert not await get(url)
        assert not await get("knowledge?project=" + key)
        monkeypatch.setenv("LINGER_PI_PROJECTS", "")
        with pytest.raises(HTTPException):
            continuity.timeline(s, key)

    asyncio.run(scenario(s.root, check))
    s.db.close()


def test_model_plan_bounds_and_correction(tmp_path, monkeypatch):
    s = Store(tmp_path)
    s.db.execute("INSERT INTO sessions VALUES(1,'计划')")
    atomic(s.workspace / "a.md", "文档正文不应发送给规划器")
    text = "/执行 时间,读取 读取「a.md」核对时间"
    target = plan_review.fingerprint(s, "ollama")
    steps = [
        dict(name="读取", requires=["时间"], check="阅读正文"),
        dict(name="时间", requires=[], check="检查日期"),
    ]
    offered = []

    async def fake(store, provider, messages, allow, **kwargs):
        if kwargs:
            assert not allow and "文档正文不应发送给规划器" not in str(messages)
            yield "text", json.dumps(dict(steps=steps))
            return
        offered.append(allow)
        if len(offered) == 4:
            yield "text", "已完成"
            return
        name = "time" if len(offered) == 2 else "read"
        yield (
            "call",
            dict(
                id=str(len(offered)),
                function=dict(
                    name=name,
                    arguments=json.dumps({} if name == "time" else {"name": "a.md"}),
                ),
            ),
        )

    monkeypatch.setattr(agent, "model", fake)

    async def check(c, get, post, wait):
        review = await post(
            "executions/outline", text=text, provider="ollama", target=target
        )
        assert review["outline"]["steps"][0]["name"] == "时间"
        pending = asyncio.create_task(
            c.post(
                "chat", json=dict(provider="ollama", text=text, review=review, sid=1)
            )
        )
        for _ in range(200):
            run = c._transport.app.state.active_chats.get(1)
            if run and run.pending:
                await post("decision", token=next(iter(run.pending)), accept=True)
                break
            await asyncio.sleep(0.01)
        result = await asyncio.wait_for(pending, 5)
        assert "path_check" in result.text
        assert "执行顺序调整" in result.text and "已完成" in result.text
        assert offered == [{"time"}, {"time"}, {"read"}, set()]
        assert (
            await c.post(
                "chat", json=dict(provider="ollama", text=text + "变更", review=review)
            )
        ).status_code == 409
        steps[0]["name"] = "写入"
        assert (
            await c.post(
                "executions/outline",
                json=dict(text=text, provider="ollama", target=target),
            )
        ).status_code == 400

    asyncio.run(scenario(tmp_path, check))
    s.db.close()


def test_proposal_cannot_bypass_prerequisites(tmp_path):
    s = Store(tmp_path)
    text = "/执行 时间,报告 核对时间并保存报告"
    r = plan_review.Review(
        command=text,
        target=plan_review.fingerprint(s, "ollama"),
        outline={
            "steps": [
                dict(name="时间", requires=["报告"], check="看时间"),
                dict(name="报告", requires=[], check="保存报告"),
            ]
        },
    )
    with pytest.raises(ValueError):
        plan_review.validate(s, text, "ollama", r)
    assert Execution(text).allowed() == {"time"}
    s.db.close()


def test_review_repairs_draft_without_premature_write(tmp_path, monkeypatch):
    s = Store(tmp_path)
    text = "/执行 写入 将总结写入「结果.md」"
    version = plan_review.fingerprint(s, "ollama")
    seen = []

    async def fake(store, provider, messages, allow, **kwargs):
        if kwargs:
            assert not allow
            seen.append(messages[-1]["content"])
            yield "text", json.dumps(dict(passed=len(seen) == 2, reason="需要注明日期"))
        elif allow:
            yield (
                "call",
                dict(
                    id=str(len(seen)),
                    function=dict(
                        name="write",
                        arguments=json.dumps(
                            dict(
                                name="结果.md",
                                content="已补正日期" if seen else "错误草稿",
                            )
                        ),
                    ),
                ),
            )
        else:
            yield "text", "已交付"

    monkeypatch.setattr(agent, "model", fake)
    s.add(1, "user", text)

    async def test():
        r = agent.Run(s, 1)
        r.reviewed_plan = plan_review.Review(
            command=text,
            target=version,
            outline=dict(steps=[dict(name="写入", requires=[], check="注明日期")]),
        )
        task = asyncio.create_task(r.start("ollama", text))
        cards = []
        while (e := await r.queue.get()) is not None:
            if e["kind"] == "approval":
                cards.append(e["value"])
                assert not (s.workspace / "结果.md").exists()
                r.pending[cards[-1]["token"]].set_result(True)
        await task
        assert len(cards) == 1 and cards[0]["args"]["content"] == "已补正日期"

    asyncio.run(test())
    assert (s.workspace / "结果.md").read_text() == "已补正日期"
    assert len(seen) == 2
    s.db.close()


def test_feedback_cooling_never_cancels_jobs(tmp_path):
    s = Store(tmp_path)

    async def check(c, get, post, wait):
        s.db.execute("UPDATE rhythm SET start=0,end=0,cap=3")
        for sid in range(1, 4):
            mid = s.add(sid, "user", f"测试{sid}")
            s.db.execute(
                "INSERT INTO execution_runs VALUES(?,?,?,'本地执行','报告','未完成','2026')",
                (f"scope{sid}", sid, mid),
            )
        first = (await get("today"))["focus"]
        await post("attention", key=first["key"], action="忽略")
        second = (await get("today"))["focus"]
        await post("attention", key=second["key"], action="忽略")
        assert not (await get("today"))["focus"]
        state = await get("attention")
        assert len(state["items"]) == 1 and "执行" in state["cooling"]
        await post("attention", key=second["key"], action="恢复")
        assert (await get("today"))["focus"]
        assert len(s.rows("SELECT * FROM execution_runs WHERE state='未完成'")) == 3

    asyncio.run(scenario(tmp_path, check))
    s.db.close()


def test_goal_only_preview_and_disallowed_actions(tmp_path, monkeypatch):
    s = Store(tmp_path)
    s.add(5, "user", "PRIVATE_HISTORY")
    text = "回顾上次的项目记录，整理为报告"
    requested = ["回忆", "报告"]

    async def fake(store, provider, messages, allow, **kwargs):
        assert not allow and "PRIVATE_HISTORY" not in str(messages)
        yield (
            "text",
            json.dumps(
                {
                    "steps": [
                        dict(name=name, requires=requested[:i], check="核对资料")
                        for i, name in enumerate(requested)
                    ]
                }
            ),
        )

    monkeypatch.setattr(agent, "model", fake)

    async def check(c, get, post, wait):
        args = dict(
            text=text,
            provider="ollama",
            discover=True,
            target=plan_review.fingerprint(s, "ollama"),
        )
        plan = await post("executions/outline", **args)
        assert plan["command"] == "/执行 回忆,报告 " + text
        assert not s.rows("SELECT * FROM execution_runs")
        requested.append("写入")
        assert (await c.post("executions/outline", json=args)).status_code == 400

    asyncio.run(scenario(tmp_path, check))
    s.db.close()


def test_project_notes_invalidate_handoff(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.setenv("LINGER_PI_PROJECTS", str(root))
    s = Store(tmp_path / "data")
    key = next(iter(workspace.projects(s.root)))
    s.db.execute("INSERT INTO pi_sessions VALUES(4,?,'demo')", (key,))
    mid = s.add(4, "user", "核对版本")
    s.db.execute("INSERT INTO project_notes VALUES(?,'确认旧版本','',1)", (mid,))
    receipt = history.recent(s, key)[0]["key"]
    s.db.execute("UPDATE project_notes SET decision='确认新版本',revision=2")
    with pytest.raises(ValueError):
        history.selected(s, key, [receipt])
    s.db.close()
