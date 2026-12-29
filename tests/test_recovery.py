"""后台分析只继承用户明确勾选的有期限任务，使用隔离目录与合成模型。"""

import asyncio
import json
import time

import pytest

import agent
import budget
import maintenance
from core import planner, recovery, task_runtime
from test_local_files import ask
from test_stage3 import scenario


async def queue(c, text="后台分析并分别评估：成本、可靠性、维护", accept=True):
    app = c._transport.app
    request = asyncio.create_task(
        c.post(
            "chat",
            json=dict(text=text, unified=True, auto_route=True, provider="ollama"),
        )
    )
    for _ in range(200):
        if request.done():
            break
        active = list(app.state.active_chats.values())
        if active and active[0].pending:
            (token,) = active[0].pending
            response = await c.post(
                "decision", json=dict(token=token, accept=accept, unattended=True)
            )
            assert response.status_code == 200, response.text
            break
        await asyncio.sleep(0.01)
    response = await asyncio.wait_for(request, 3)
    assert "approval" in response.text, response.text
    return response.headers["X-Linger-Request"]


def test_background_delivery_and_cancellation(tmp_path, monkeypatch):
    calls = []

    async def model(store, provider, messages, allow, **kw):
        assert not allow
        calls.append(budget.scope.get())
        if kw:
            yield "text", "分支依据"
        else:
            assert messages[-1]["content"].count("分支依据") == 3
            yield "text", "复核完成"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        await queue(c, accept=False)
        assert not s.rows("SELECT * FROM task_recovery")
        trace = await queue(c)
        for _ in range(100):
            entry = (await get("executions"))[0]
            if entry["state"] == "已完成":
                break
            await asyncio.sleep(0.05)
        assert len(entry["actions"]) == 3 and entry["state"] == "已完成"
        assert calls == [entry["scope"]] * 4
        assert "task_recovery" not in maintenance.tables(s.db)
        assert (await c.post(f"recovery-tasks/{trace}/cancel")).status_code == 409
        assert s.rows("SELECT content FROM messages WHERE role='delivery'")[0][
            "content"
        ].endswith("复核完成")
        assert not s.rows("SELECT * FROM task_recovery WHERE payload IS NOT NULL")
        trace = await queue(c)
        await post(f"recovery-tasks/{trace}/cancel")
        assert (await get("executions"))[0]["state"] == "已取消"
        assert len(calls) == 4

    asyncio.run(scenario(tmp_path, check))


@pytest.mark.parametrize(
    "change", ["model", "budget", "archive", "deleted", "expired", "damaged"]
)
def test_invalid_recovery_never_calls_model(tmp_path, monkeypatch, change):
    async def model(*a, **kw):
        pytest.fail("失效任务不能调用模型")
        yield "text", ""

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        await queue(c)
        s.db.execute("UPDATE task_recovery SET state='分析中',attempts=1")
        row = s.rows("SELECT * FROM task_recovery")[0]
        assert "成本".encode() not in row["payload"]
        if change == "model":
            monkeypatch.setattr(s, "target", lambda p: "changed")
        elif change == "budget":
            s.db.execute("UPDATE limits_config SET task=300")
        elif change == "archive":
            s.db.execute("INSERT INTO session_flags(sid,archived) VALUES(1,1)")
        elif change == "deleted":
            s.db.execute("DELETE FROM messages WHERE id=?", (row["mid"],))
        elif change == "expired":
            spec = json.loads(s.cipher.decrypt(row["payload"]))
            spec["until"] = time.time() - 1
            row["payload"] = recovery.seal(s, spec)
        else:
            row["payload"] = b"bad"
        await recovery.process(s, row)
        assert (await get("executions"))[0]["state"] == "已停止"
        assert not s.rows("SELECT * FROM messages WHERE role='delivery'")
        assert not s.rows("SELECT * FROM task_recovery WHERE payload IS NOT NULL")

    asyncio.run(scenario(tmp_path, check))


def test_graph_failure_skips_dependent_and_keeps_independent():
    plan = planner.Outline(
        steps=[
            dict(name=n, requires=deps, check="核对")
            for n, deps in [
                ("甲", []),
                ("乙", []),
                ("丙", ["甲", "乙"]),
                ("丁", ["乙"]),
            ]
        ]
    )
    seen = []
    results = {}

    async def worker(step):
        seen.append(step.name)
        return None if step.name == "甲" else "已完成"

    asyncio.run(task_runtime.waves(plan, results, worker))
    assert seen == ["甲", "乙", "丁"] and set(results) == {"乙", "丁"}


def test_pipeline_generated_checked_saved_and_reused(tmp_path, monkeypatch):
    calls = []

    async def model(store, provider, messages, allow, **kw):
        assert not allow and "Sample" not in str(messages)
        calls.append(True)
        yield "text", json.dumps(dict(steps=["去空格", "小写", "去重", "排序"]))

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        spec = (
            "/临时工具 自动生成 按小写去重排序 保存为技能 整理名单\nSample\nsample\nB"
        )
        _, result, events = await ask(
            c, post, spec, provider="ollama", approvals=[True]
        )
        assert "b\nsample" in result and "已保存" in result
        row = c._transport.app.state.discovery.store.rows("SELECT * FROM skills")[0]
        assert "Sample" not in row["body"]
        _, result, _ = await ask(c, post, "/运行技能 整理名单\nZ\nA\nz")
        assert "a\nz" in result and len(calls) == 1
        _, result, _ = await ask(
            c, post, "/临时工具 去重 保存为技能 不保存\n甲\n甲", approvals=[False]
        )
        assert "放弃保存" in result
        _, result, _ = await ask(c, post, "/临时工具 执行命令\nabc")
        assert "仅允许" in result
        assert (
            len(c._transport.app.state.discovery.store.rows("SELECT * FROM skills"))
            == 1
        )

    asyncio.run(scenario(tmp_path, check))


def test_retry_review_only_and_atomic_delivery(tmp_path, monkeypatch):
    branches = []
    reviews = []

    async def model(store, provider, messages, allow, **kw):
        if kw:
            branches.append(1)
            yield "text", "分析完成"
        else:
            reviews.append(1)
            if len(reviews) == 1:
                raise asyncio.TimeoutError()
            yield "text", "最终结论"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        await queue(c)
        for state in ["等待恢复", "已完成"]:
            for _ in range(100):
                if (await get("executions"))[0]["state"] == state:
                    break
                await asyncio.sleep(0.05)
            assert (await get("executions"))[0]["state"] == state
            s.db.execute("UPDATE task_recovery SET due=0")
        assert len(branches) == 3 and len(reviews) == 2
        row = s.rows("SELECT * FROM task_recovery")[0]
        assert not recovery.transition(s, row, "已完成", answer="重复交付")
        assert len(s.rows("SELECT * FROM messages WHERE role='delivery'")) == 1

    asyncio.run(scenario(tmp_path, check))


def test_running_cancel_does_not_retry(tmp_path, monkeypatch):
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def model(*args, **kw):
        started.set()
        try:
            await asyncio.sleep(30)
            yield "text", "不应交付"
        finally:
            stopped.set()

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        trace = await queue(c)
        await asyncio.wait_for(started.wait(), 4)
        await post(f"recovery-tasks/{trace}/cancel")
        await asyncio.wait_for(stopped.wait(), 2)
        assert (await get("executions"))[0]["state"] == "已取消"
        assert not s.rows("SELECT * FROM messages WHERE role='delivery'")
        assert not s.rows("SELECT * FROM task_recovery WHERE payload IS NOT NULL")

    asyncio.run(scenario(tmp_path, check))
