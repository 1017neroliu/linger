"""阶段三子任务运行时。A 方案只开放一次确认的公开只读联网。"""

import asyncio
import json

import pytest

import agent
import tools
from core import task_runtime
from jobs import Jobs
from storage import Store


async def consume_approval(run, task, accept):
    while True:
        event = await asyncio.wait_for(run.queue.get(), 3)
        if event["kind"] == "approval":
            assert event["value"]["tool"] == "subtask_network"
            run.pending[event["value"]["token"]].set_result(accept)
            break
    return await task


def test_readonly_network_subtask_requires_one_task_approval(tmp_path, monkeypatch):
    async def check():
        store = Store(tmp_path)
        store.db.execute("INSERT INTO sessions VALUES(1,'子任务测试')")
        run = agent.Run(store, 1, Jobs(store))
        run.provider = run.kind = "ollama"
        run.unified = True
        calls = []

        async def model(*args, **kwargs):
            calls.append((args, kwargs))
            yield "text", "不应运行"

        monkeypatch.setattr(agent, "model", model)
        task = asyncio.create_task(
            task_runtime.run_readonly_network_subtask(
                run,
                "搜索最新的 Python 结构化输出文档",
                "研究公开资料",
                allow_network=True,
            )
        )
        with pytest.raises(agent.Declined, match="拒绝"):
            await consume_approval(run, task, False)
        assert not calls
        assert not store.rows("SELECT * FROM task_checkpoints")
        store.db.close()

    asyncio.run(check())


def test_subtask_search_fetch_checkpoint_and_scope(tmp_path, monkeypatch):
    async def check():
        store = Store(tmp_path)
        store.db.execute("INSERT INTO sessions VALUES(1,'子任务测试')")
        run = agent.Run(store, 1, Jobs(store))
        run.provider = run.kind = "ollama"
        run.unified = True
        seen = []
        model_calls = []

        async def fake_execute(current_store, tool, args, report=None):
            seen.append((tool, args))
            if tool == "search":
                return tools.SearchResults(
                    [("官方文档", "https://example.org/python.json")]
                )
            if tool == "fetch":
                assert args["url"] == "https://example.org/python.json"
                return "官方文档说明 JSON Schema 可以约束结构化输出。"
            raise AssertionError(tool)

        async def model(store, provider, messages, allow, **kwargs):
            model_calls.append((messages, allow))
            if len(model_calls) == 1:
                yield (
                    "call",
                    dict(
                        id="search-1",
                        function=dict(
                            name="search",
                            arguments=json.dumps({"query": "Python JSON Schema"}),
                        ),
                    ),
                )
            elif len(model_calls) == 2:
                yield (
                    "call",
                    dict(
                        id="fetch-1",
                        function=dict(
                            name="fetch",
                            arguments=json.dumps(
                                {"url": "https://example.org/python.json"}
                            ),
                        ),
                    ),
                )
            else:
                yield "text", "已核对官方文档，JSON Schema 可以约束结构化输出。"

        monkeypatch.setattr(agent, "model", model)
        monkeypatch.setattr("tools.execute", fake_execute)
        task = asyncio.create_task(
            task_runtime.run_readonly_network_subtask(
                run,
                "搜索最新 Python JSON Schema 文档并总结",
                "研究公开资料",
                allow_network=True,
            )
        )
        result = await consume_approval(run, task, True)
        assert "已核对官方文档" in result
        assert [name for name, _ in seen] == ["search", "fetch"]
        assert all(allow == {"search", "fetch"} for _, allow in model_calls)
        assert not any("read" in allow or "write" in allow for _, allow in model_calls)
        checkpoints = store.rows(
            "SELECT state FROM task_checkpoints WHERE trace=? ORDER BY step",
            run.trace_id,
        )
        assert any(row["state"] == "已授权" for row in checkpoints)
        assert any(row["state"] == "收到工具结果" for row in checkpoints)
        assert checkpoints[-1]["state"] == "完成"
        assert not store.rows("SELECT * FROM task_checkpoints WHERE state='写入'")
        store.db.close()

    asyncio.run(check())


def test_subtask_rejects_unapproved_fetch_and_local_tools(tmp_path, monkeypatch):
    async def check():
        store = Store(tmp_path)
        store.db.execute("INSERT INTO sessions VALUES(1,'子任务测试')")
        run = agent.Run(store, 1, Jobs(store))
        run.provider = run.kind = "ollama"
        run.unified = True

        async def model(store, provider, messages, allow, **kwargs):
            if len(messages) == 2:
                yield (
                    "call",
                    dict(
                        id="fetch-1",
                        function=dict(
                            name="fetch",
                            arguments=json.dumps(
                                {"url": "https://not-returned.example/"}
                            ),
                        ),
                    ),
                )

        monkeypatch.setattr(agent, "model", model)
        task = asyncio.create_task(
            task_runtime.run_readonly_network_subtask(
                run, "读取公开网页", "研究公开资料", allow_network=True
            )
        )
        with pytest.raises(ValueError, match="只能读取用户提供或搜索结果"):
            await consume_approval(run, task, True)
        assert not store.rows("SELECT * FROM messages WHERE role='tool'")
        store.db.close()

    asyncio.run(check())


GOAL = "并行分析最新的陶艺资料"


async def run_turn(store, accept, text=GOAL):
    run = agent.Run(store, 1, Jobs(store))
    run.unified = True
    store.add(1, "user", text)
    job = asyncio.create_task(run.start("ollama", text))
    cards = []
    while (event := await asyncio.wait_for(run.queue.get(), 4)) is not None:
        if event["kind"] == "approval":
            card = event["value"]
            assert len(run.pending) == 1
            cards.append(card)
            run.pending[card["token"]].set_result(accept)
    await job
    assert not run.pending
    return run, cards


def test_parallel_reject_then_recover_after_restart(tmp_path, monkeypatch):
    calls = []
    reviews = []

    async def model(store, provider, messages, allow, **kwargs):
        if kwargs:
            role = messages[0]["content"].split("。")[0]
            assert "上一轮私有笔记" not in str(messages)
            assert allow == {"search", "fetch"}
            calls.append(role)
            if role == task_runtime.ROLES[1] and len(calls) == 2:
                raise asyncio.TimeoutError()
            yield "text", "独立子结论" + role
        else:
            assert not allow
            reviews.append(messages[0]["content"])
            yield "text", "主模型复核完毕"

    monkeypatch.setattr(agent, "model", model)

    async def check():
        store = Store(tmp_path)
        store.db.execute("INSERT INTO sessions VALUES(1,'测试')")
        store.add(1, "user", "上一轮私有笔记")
        run, cards = await run_turn(store, False)
        assert len(cards) == 1 and not calls and not reviews and not run.answer
        run, cards = await run_turn(store, True)
        assert len(cards) == 1 and cards[0]["tool"] == "subtask_network"
        assert run.answer == "主模型复核完毕" and len(calls) == 2
        assert "独立子结论" in reviews[0] and "null" in reviews[0]
        assert "独立子结论" not in str(store.rows("SELECT * FROM task_checkpoints"))
        store.db.close()
        store = Store(tmp_path)
        run, cards = await run_turn(store, True)
        assert (
            len(cards) == 1
            and cards[0]["args"]["复用已完成分析"] == task_runtime.ROLES[0]
        )
        assert len(calls) == 3 and calls[-1] == task_runtime.ROLES[1]
        assert reviews[-1].count("独立子结论") == 2
        assert not store.rows(
            "SELECT 1 FROM task_checkpoints WHERE state='完成' AND result!=''"
        )
        await run_turn(store, True)
        assert len(calls) == 5
        store.db.close()

    asyncio.run(check())


@pytest.mark.parametrize(
    "name,args",
    [
        ("write", {"name": "note", "content": "test"}),
        ("read", {"name": "note"}),
        ("mcp", {}),
        ("schedule", {}),
        ("shell", {"command": "ls"}),
        ("artifact", {}),
        ("search", {"query": "不是原问题的词"}),
        ("search", {"query": "陶艺", "extra": "x"}),
        ("fetch", {"url": "https://example.org/new"}),
        ("fetch", {"url": "https://example.org/delete"}),
    ],
)
def test_unapproved_calls_never_execute(tmp_path, monkeypatch, name, args):
    async def model(*a, **kw):
        yield "call", dict(id="1", function=dict(name=name, arguments=json.dumps(args)))

    async def unexpected(*a, **kw):
        pytest.fail("不允许执行")

    monkeypatch.setattr(agent, "model", model)
    monkeypatch.setattr(tools, "execute", unexpected)

    async def check():
        store = Store(tmp_path)
        run = agent.Run(store, 1)
        run.provider = "ollama"
        task = asyncio.create_task(
            task_runtime.run_readonly_network_subtask(
                run, GOAL + " https://example.org/delete", "研究", allow_network=True
            )
        )
        with pytest.raises(ValueError):
            await consume_approval(run, task, True)
        store.db.close()

    asyncio.run(check())


def test_network_limits_and_sibling_isolation(tmp_path, monkeypatch):
    async def check():
        s = Store(tmp_path)
        seen = []

        async def execute(store, name, args):
            seen.append(name)
            assert name == "search"
            return tools.SearchResults(
                [("标题 https://example.org/untrusted", "https://example.org/one")]
            )

        async def model(store, provider, messages, allow, **kwargs):
            if not kwargs:
                assert not allow
                yield "text", "主任务"
                return
            if task_runtime.ROLES[1] in messages[0]["content"]:
                await asyncio.sleep(0.01)
                name, args = "fetch", {"url": "https://example.org/one"}
            elif allow:
                name, args = "search", {"query": "陶艺"}
            else:
                yield "text", "完成"
                return
            yield (
                "call",
                dict(id="1", function=dict(name=name, arguments=json.dumps(args))),
            )

        monkeypatch.setattr(agent, "model", model)
        monkeypatch.setattr(tools, "execute", execute)
        run, cards = await run_turn(s, True)
        assert len(cards) == 1 and seen == ["search"] * 4
        assert run.answer == "主任务" and s.rows(
            "SELECT 1 FROM task_checkpoints WHERE state='失败'"
        )
        s.db.close()

    asyncio.run(check())


def test_timeout_and_target_change_do_not_dispatch(tmp_path, monkeypatch):
    async def check():
        store = Store(tmp_path)
        run = agent.Run(store, 1)
        run.provider = "ollama"
        monkeypatch.setattr(agent, "APPROVAL_TIMEOUT", 0.02)
        with pytest.raises(agent.Declined, match="超时"):
            await task_runtime.perform(run, GOAL)
        assert not run.pending
        run = agent.Run(store, 1)
        run.provider = "ollama"
        monkeypatch.setattr(agent, "APPROVAL_TIMEOUT", 2)
        job = asyncio.create_task(task_runtime.perform(run, GOAL))
        while (event := await run.queue.get())["kind"] != "approval":
            pass
        monkeypatch.setattr(store, "target", lambda provider: "different")
        run.pending[event["value"]["token"]].set_result(True)
        with pytest.raises(ValueError, match="模型或称呼已变化"):
            await job
        assert not store.rows("SELECT * FROM task_checkpoints") and not run.pending
        store.db.close()

    asyncio.run(check())


def test_budget_and_cancellation(tmp_path, monkeypatch):
    async def check():
        s = Store(tmp_path)
        run = agent.Run(s, 1)
        run.provider = "ollama"
        s.db.execute("UPDATE limits_config SET task=500")
        assert not (await task_runtime.perform(run, GOAL))["子任务"] and not run.pending
        s.db.execute("UPDATE limits_config SET task=0")
        started = asyncio.Event()
        stopped = []

        async def model(*a, **kw):
            started.set()
            try:
                await asyncio.sleep(5)
                yield "text", "不应完成"
            finally:
                stopped.append(1)

        monkeypatch.setattr(agent, "model", model)
        job = asyncio.create_task(task_runtime.perform(run, GOAL))
        while (event := await run.queue.get())["kind"] != "approval":
            pass
        run.pending[event["value"]["token"]].set_result(True)
        await asyncio.wait_for(started.wait(), 2)
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        assert len(stopped) == 2 and not run.pending
        assert len(s.rows("SELECT * FROM task_checkpoints WHERE state='取消'")) == 2
        s.db.close()

    asyncio.run(check())
