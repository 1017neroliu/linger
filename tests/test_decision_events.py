import asyncio
import time

import pytest

import agent
from core import decision_events as events
from core import conversation, receipts, session_root
from storage import Store
from test_stage3 import scenario


def make_run(store, sid=1):
    store.db.execute("INSERT OR IGNORE INTO sessions VALUES(?,'回放')", (sid,))
    run = agent.Run(store, sid)
    run.goal_mid = store.add(sid, "user", "查价格")
    run.quick_reads = True
    run.request_text = "查价格"
    return run


async def card_for(run):
    while event := await asyncio.wait_for(run.queue.get(), 2):
        if event["kind"] == "approval":
            return event["value"]
    raise AssertionError("没有审批")


def test_search_lifecycle(tmp_path, monkeypatch):
    async def execute(store, tool, args, *rest):
        assert events.recent(store, 1)[0]["state"] == "running"
        raise ValueError("合成故障")

    monkeypatch.setattr(agent, "execute", execute)
    store = Store(tmp_path)
    run = make_run(store)

    async def play():
        task = asyncio.create_task(run.tool("search", {"query": "私有查询"}))
        card = await card_for(run)
        try:
            assert card["event_id"] not in run.pending
            assert card["reason"] and card["reason_code"]
            first = events.recent(store, 1)[0]
            assert first["state"] == "pending" and first["quick_reads"] is True
            assert first["reason"] == card["reason"] and first["mid"] == run.goal_mid
            assert not events.recent(store, 2, event_id=card["event_id"])
            run.pending[card["token"]].set_result(True)
            with pytest.raises(ValueError, match="合成故障"):
                await task
            row = events.recent(store, 1)[0]
            assert (
                row["state"] == "failed"
                and row["decided_at"] <= row["started_at"] <= row["finished_at"]
            )
            assert not row["receipt_id"]
            raw = str(store.rows("SELECT * FROM decision_events"))
            assert all(
                secret not in raw for secret in (card["token"], "私有查询", "合成故障")
            )
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(play())


def test_reminder_cleanup_and_settings(tmp_path):
    async def check(c, get, post, wait):
        path = "decision-events/settings"
        assert await get(path) == {"enabled": True}
        task = asyncio.create_task(
            c.post(
                "chat",
                json=dict(
                    text="明天九点提醒我写稿",
                    provider="offline",
                    unified=True,
                    auto_route=True,
                ),
            )
        )
        for _ in range(200):
            run = c._transport.app.state.active_chats.get(1)
            if run and run.pending:
                break
            await asyncio.sleep(0.01)
        pending = events.recent(run.store, 1)[0]
        assert pending["quick_reads"] is None
        assert (
            await c.post("decision", json=dict(token=pending["event_id"], accept=True))
        ).status_code == 409
        token = next(iter(run.pending))
        await post("decision", token=token, accept=True)
        (await task).raise_for_status()
        assert (
            await c.post("decision", json=dict(token=token, accept=True))
        ).status_code == 409
        row = events.recent(run.store, 1)[0]
        assert row["state"] == "completed" and row["tool"] == "reminder"
        assert row["receipt_id"] == (await get("action-receipts"))[0]["id"]
        assert await post(path, enabled=False, clear=True) == {"enabled": False}
        assert (
            not events.recent(run.store, 1) and len(await get("action-receipts")) == 1
        )
        assert len(await get("jobs")) == 1

    asyncio.run(scenario(tmp_path, check))


def test_cancel_timeout_and_denial(tmp_path, monkeypatch):
    store = Store(tmp_path)

    async def play():
        for state in ("cancelled", "rejected", "expired"):
            run = make_run(store)
            monkeypatch.setattr(
                agent, "APPROVAL_TIMEOUT", 0.03 if state == "expired" else 5
            )
            task = asyncio.create_task(
                session_root.approve(run, "path_check", {"目标": "/secret"})
            )
            card = await card_for(run)
            if state == "cancelled":
                task.cancel()
            elif state == "rejected":
                run.pending[card["token"]].set_result(False)
            with pytest.raises((asyncio.CancelledError, agent.Declined)):
                await task
            row = events.recent(store, 1)[0]
            assert row["state"] == state and not row["started_at"] and not run.pending
            assert (await run.queue.get())["value"] == (
                {"expired": True} if state == "expired" else None
            )

    asyncio.run(play())


async def decide(run, awaitable, accept):
    task = asyncio.create_task(awaitable)
    card = await card_for(run)
    run.pending[card["token"]].set_result(accept)
    return card, task


def test_restart_of_pending_and_dispatched(tmp_path, monkeypatch):
    import sqlite3
    from app import create_app

    store = Store(tmp_path / "live")
    entered = asyncio.Event()

    async def blocked(*args):
        entered.set()
        await asyncio.Future()

    monkeypatch.setattr(agent, "execute", blocked)

    async def play():
        a, b = make_run(store), make_run(store, 2)
        pending = asyncio.create_task(a.tool("search", {"query": "刀头"}))
        card = await card_for(a)
        _, active = await decide(b, b.tool("search", {"query": "刀头"}), True)
        await asyncio.wait_for(entered.wait(), 2)
        # 保存断电时的库快照，随后让原任务正常退出，避免人为改写状态。
        backup = tmp_path / "crash"
        backup.mkdir()
        image = sqlite3.connect(backup / "linger.sqlite")
        store.db.backup(image)
        image.close()
        for task in (pending, active):
            task.cancel()
        await asyncio.gather(pending, active, return_exceptions=True)
        app = create_app(backup)
        restored = app.state.discovery.store
        row = events.recent(restored, 1, event_id=card["event_id"])[0]
        assert row["state"] == "expired" and not row["started_at"]
        row = events.recent(restored, 2)[0]
        assert row["state"] == "unknown" and row["started_at"] and not row["receipt_id"]
        assert not app.state.active_chats
        events.restart(restored)
        assert row == events.recent(restored, 2)[0]
        restored.db.close()

    asyncio.run(play())


def test_disabled_and_diagnostic_failure_preserve_approval(tmp_path, monkeypatch):
    store = Store(tmp_path)
    calls = []

    async def fake(*args):
        calls.append(1)
        return "合成结果"

    monkeypatch.setattr(agent, "execute", fake)

    async def play():
        for enabled in (False, True):
            store.db.execute("UPDATE decision_settings SET enabled=?", (enabled,))
            if enabled:
                store.db.execute(
                    "CREATE TRIGGER broken BEFORE INSERT ON decision_events BEGIN SELECT raise(ABORT,'fault'); END"
                )
            for accept in (False, True):
                run = make_run(store)
                card, task = await decide(
                    run, run.tool("search", {"query": "补入"}), accept
                )
                assert card["event_id"] != card["token"] and card["reason"]
                if accept:
                    assert await task == "合成结果"
                else:
                    with pytest.raises(agent.Declined):
                        await task
            assert not events.recent(store, 1)
            assert not store.db.in_transaction

    asyncio.run(play())
    assert calls == [1, 1]


def test_exclusion_removal_retention_and_scope(tmp_path):
    from recall import signature

    store = Store(tmp_path)
    store.db.execute("INSERT INTO sessions VALUES(1,'父会话')")
    a, b = (
        conversation.branch(store.db, 1, key, None)["sid"] for key in ("one", "two")
    )

    async def reject(branch):
        run = make_run(store, branch)
        run.root_sid = 1
        card, task = await decide(
            run, session_root.approve(run, "path_check", {"目标": "私有文件"}), False
        )
        with pytest.raises(agent.Declined):
            await task
        return card["event_id"], run.goal_mid

    conversation.activate(store.db, 1, a)
    event_a, mid_a = asyncio.run(reject(a))
    assert [row["event_id"] for row in events.recent(store, 1)] == [event_a]
    conversation.activate(store.db, 1, b)
    event_b, mid_b = asyncio.run(reject(b))
    assert [row["event_id"] for row in events.recent(store, 1)] == [event_b]
    assert not events.recent(store, b, event_id=event_a)
    assert events.recent(store, 1, event_id=event_a)[0]["branch_sid"] == a
    store.db.execute(
        "INSERT INTO excluded VALUES(?)",
        (signature(f"会话 {a} · 消息 {mid_a}", "查价格"),),
    )
    assert not events.recent(store, 1, event_id=event_a)
    store.db.execute("DELETE FROM messages WHERE id=?", (mid_b,))
    assert not store.rows("SELECT * FROM decision_events")
    asyncio.run(reject(b))
    store.db.execute("UPDATE decision_events SET stamp=?", (time.time() - events.KEEP,))
    assert not events.recent(store, 1)
    events.prune(store)
    assert not store.rows("SELECT * FROM decision_sources")
    asyncio.run(reject(b))
    store.db.execute("DELETE FROM sessions WHERE id=1")
    assert not store.rows("SELECT * FROM decision_events")
    assert not store.rows("SELECT * FROM decision_sources")


def test_write_and_unverified_receipt(tmp_path, monkeypatch):
    store = Store(tmp_path)

    async def play():
        run = make_run(store)
        args = dict(name="fixture.txt", content="文件正文")
        card, task = await decide(run, run.tool("write", args), True)
        await task
        row = events.recent(store, 1)[0]
        assert row["state"] == "completed" and row["receipt_id"] == card["operation"]
        assert (store.workspace / args["name"]).read_text() == args["content"]
        assert args["content"] not in str(row)

        async def failed(*args):
            raise OSError("写回故障")

        monkeypatch.setattr(agent, "execute", failed)
        run = make_run(store)
        card, task = await decide(run, run.tool("write", args), True)
        with pytest.raises(OSError, match="写回故障"):
            await task
        row = events.recent(store, 1)[0]
        assert row["state"] == "unknown" and not row["receipt_id"]
        store.db.execute("DELETE FROM decision_events")
        with pytest.raises(ValueError, match="待核"):
            receipts.begin(store.db, card["operation"], 1, "write", args)

    asyncio.run(play())


def test_pi_rpc_command_correlation_and_writeback(tmp_path, monkeypatch):
    from pathlib import Path
    import pi_bridge

    store = Store(tmp_path / "data")
    root = tmp_path / "project"
    root.mkdir()
    temp = tmp_path / "snapshot"
    temp.mkdir()
    (root / "test.py").write_text("original")
    run = pi_bridge.PiRun(store, 1, root, "d" * 32)
    run.goal_mid = make_run(store).goal_mid
    run.approval_dir = tmp_path / "approvals"

    async def command(*args, **kw):
        if kw["type"] == "prompt":
            assert events.recent(store, 1)[0]["state"] == "running"

    async def feed(proc):
        yield dict(
            type="response",
            command="get_state",
            data=dict(model=dict(id="fixture", provider="offline")),
        )
        for call_id in ("a", "b", "c"):
            yield dict(
                type="tool_execution_start",
                toolName="project_bash",
                toolCallId=call_id,
                args={"command": "合成命令" + call_id},
            )
        for call_id in ("b", "a"):
            yield dict(
                type="tool_execution_end",
                toolName="project_bash",
                toolCallId=call_id,
                isError=call_id == "b",
            )
        yield dict(
            type="message_update",
            assistantMessageEvent=dict(type="text_delta", delta="模拟答复"),
        )

    monkeypatch.setattr(pi_bridge, "command", command)
    monkeypatch.setattr(pi_bridge, "events", feed)

    async def play():
        task = asyncio.create_task(run.rpc(None, "检查", temp))
        for tool in ["pi_start", "pi_command", "pi_command", "pi_command"]:
            card = await card_for(run)
            assert card["tool"] == tool
            run.pending[card["token"]].set_result(True)
        await task
        assert [row["state"] for row in events.recent(store, 1)] == [
            "unknown",
            "failed",
            "completed",
            "completed",
        ]
        _, task = await decide(
            run,
            run.write_group([(Path("test.py"), "original", "changed", "patch")]),
            True,
        )
        await task
        assert events.recent(store, 1)[0]["state"] == "completed"
        assert (root / "test.py").read_text() == "changed"
        raw = str(store.rows("SELECT * FROM decision_events"))
        assert all(
            secret not in raw
            for secret in ["合成命令", "test.py", "patch", "original", str(root)]
        )

    asyncio.run(play())


def test_recalled_source_revokes_associated_explanation(tmp_path, monkeypatch):
    from test_execution import simulate
    from recall import signature

    store = Store(tmp_path)
    store.db.execute("INSERT INTO sessions VALUES(2,'资料会话')")
    text = "项目代号冬青"
    mid = store.add(2, "user", text)
    simulate(
        monkeypatch,
        store,
        "/执行 回忆 核对项目代号冬青",
        [("recall", dict(query="冬青"))],
        provider="openai",
    )
    (record,) = events.recent(store, 1)
    assert record["tool"] == "recall" and record["state"] == "completed"
    assert record["started_at"] and record["finished_at"]
    store.db.execute(
        "INSERT INTO excluded VALUES(?)", (signature(f"会话 2 · 消息 {mid}", text),)
    )
    assert not events.recent(store, 1)


def test_two_approvals_do_not_swap_state_or_snapshot(tmp_path, monkeypatch):
    store = Store(tmp_path)

    async def fake(*args):
        return "合成结果"

    monkeypatch.setattr(agent, "execute", fake)

    async def play():
        left, right = make_run(store), make_run(store, 2)
        right.quick_reads = False
        work = [
            asyncio.create_task(r.tool("search", {"query": "公开查询"}))
            for r in [left, right]
        ]
        a, b = await asyncio.gather(card_for(left), card_for(right))
        assert a["event_id"] != b["event_id"]
        right.pending[b["token"]].set_result(True)
        assert await work[1] == "合成结果"
        assert events.recent(store, 1)[0]["state"] == "pending"
        left.pending[a["token"]].set_result(False)
        with pytest.raises(agent.Declined):
            await work[0]
        left.quick_reads = False
        first = events.recent(store, 1)[0]
        assert first["state"] == "rejected" and first["quick_reads"] is True
        second = events.recent(store, 2)[0]
        assert second["state"] == "completed" and second["quick_reads"] is False
        assert first["reason"] == a["reason"] and second["reason"] == b["reason"]

    asyncio.run(play())


def test_live_reason_clear_and_disabled_after_restart(tmp_path):
    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        run = make_run(store)
        run.reported_quick_reads = None
        card = dict(
            tool="search",
            args={"query": "上文商品名"},
            reason_code="query_outside_turn",
            reason="本次关键字来自上文。",
        )
        task = asyncio.create_task(events.ask(run, card, 5))
        live = await card_for(run)
        row = events.recent(store, 1)[0]
        assert row["reason_code"] == live["reason_code"] == "query_outside_turn"
        assert row["reason"] == live["reason"] == "本次关键字来自上文。"
        assert row["quick_reads"] is None
        path = "decision-events/settings"
        assert (
            await c.post(path, json={"enabled": False, "clear": "yes"})
        ).status_code == 422
        assert await post(path, enabled=False, clear=True) == {"enabled": False}
        assert not task.done() and live["token"] in run.pending
        run.pending[live["token"]].set_result(False)
        assert await task is False
        assert not events.recent(store, 1) and not store.rows(
            "SELECT * FROM decision_sources"
        )

    asyncio.run(scenario(tmp_path, check))

    async def reopen(c, get, post, wait):
        assert await get("decision-events/settings") == {"enabled": False}

    asyncio.run(scenario(tmp_path, reopen))


def test_background_receipt_and_cancellation(tmp_path, monkeypatch):
    from test_recovery import queue

    async def model(*args, **kw):
        yield "text", "合成结果"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        trace = await queue(c)
        for _ in range(200):
            row = events.recent(store, 1)[0]
            if row["state"] == "completed":
                break
            await asyncio.sleep(0.02)
        assert row["task_id"] == trace and row["state"] == "completed"
        assert row["started_at"] and row["finished_at"] and not row["receipt_id"]
        trace = await queue(c)
        await post(f"recovery-tasks/{trace}/cancel")
        row = events.recent(store, 2)[0]
        assert row["task_id"] == trace and row["state"] == "cancelled"

    asyncio.run(scenario(tmp_path, check))


@pytest.mark.parametrize("failure", ["abort", "ignore", "terminal"])
def test_failed_transition_never_implies_non_execution(tmp_path, monkeypatch, failure):
    from core import self_help

    store = Store(tmp_path)
    run = make_run(store)
    calls = []

    async def execute(*args):
        calls.append(1)
        return "返回结果"

    monkeypatch.setattr(agent, "execute", execute)

    async def play():
        task = asyncio.create_task(run.tool("search", {"query": "刀头"}))
        card = await card_for(run)
        assert events.recent(store, 1)[0]["state"] == "pending"
        if failure == "terminal":
            store.db.execute("UPDATE decision_events SET state='completed'")
        else:
            signal = "ABORT,'fault'" if failure == "abort" else "IGNORE"
            store.db.execute(
                f"CREATE TEMP TRIGGER fault BEFORE UPDATE ON decision_events BEGIN SELECT RAISE({signal}); END"
            )
        run.pending[card["token"]].set_result(True)
        assert await task == "返回结果" and calls == [1]
        assert not store.pending_decisions
        expected = "completed" if failure == "terminal" else "unknown"
        assert events.recent(store, 1)[0]["state"] == expected
        store.db.execute("DROP TRIGGER IF EXISTS fault")
        events.restart(store)
        req = self_help.Inspect(
            help_id="network.quick_reads", sid=1, help_event_id=card["event_id"]
        )
        summary = self_help.inspect(store, req, measure=False)["summary"]
        assert "未执行" not in summary
        assert ("执行完成" if failure == "terminal" else "结果待核实") in summary

    try:
        asyncio.run(play())
    finally:
        store.db.close()
