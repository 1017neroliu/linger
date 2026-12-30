import asyncio
import json
import shutil
import time
from dataclasses import replace

import httpx
import pytest

import agent
from pi_bridge.sources import SourceRun, SourceTask
from storage import Store


@pytest.fixture
def trial(tmp_path):
    store = Store(tmp_path / "data")
    store.configure("openai", "local", "fixture", "http://127.0.0.1:1/v1")
    task = SourceTask(
        "compare-1", "openai", "保修期", ("保修期：12月", "保修期：24月", None), 1
    )
    yield store, task
    store.db.close()


def test_scope(trial, monkeypatch):
    store, task = trial
    run = SourceRun(store, task, lambda: task)
    assert run.engine == "python"
    monkeypatch.setenv("LINGER_SOURCE_ENGINE", "pi")
    assert (
        run.engine == "python" and SourceRun(store, task, lambda: task).engine == "pi"
    )
    with pytest.raises(ValueError):
        run.tool("x", "read_excerpt", {"id": "1"})
    run.approved = True
    for args in [{"id": "../1"}, {"id": "4"}, {"id": "1", "path": "a"}]:
        with pytest.raises(ValueError):
            run.tool("bad", "read_excerpt", args)
    assert run.tool("x", "read_excerpt", {"id": "1"}) == task.sources[0]
    assert run.tool("x", "read_excerpt", {"id": "1"}) == task.sources[0]
    assert len(run.receipts) == 1
    with pytest.raises(ValueError):
        run.tool("x", "read_excerpt", {"id": "2"})
    run.current = lambda: None
    with pytest.raises(ValueError):
        run.tool("x", "read_excerpt", {"id": "1"})


@pytest.fixture
def simulator(monkeypatch):
    requests = []

    def serve(request):
        body = json.loads(request.content)
        requests.append(body)
        assert {t["function"]["name"] for t in body["tools"]} == {
            "list_sources",
            "read_excerpt",
        }
        assert "编程" not in body["messages"][0]["content"]
        results = [m["content"] for m in body["messages"] if m["role"] == "tool"]
        if len(results) == 2 and body["messages"][1]["content"].endswith(
            ("转速", "频率")
        ):
            return httpx.Response(200, text="data: {}\n\n")
        if not results:
            name, args = "list_sources", {}
        elif len(results) <= len(json.loads(results[0])):
            name, args = (
                "read_excerpt",
                dict(id=json.loads(results[0])[len(results) - 1]),
            )
        else:
            name = None
        if name:
            delta = dict(
                tool_calls=[
                    dict(
                        index=0,
                        id=f"call{len(results)}",
                        type="function",
                        function=dict(name=name, arguments=json.dumps(args)),
                    )
                ]
            )
        else:
            quotes = {
                key: line.splitlines()[-1]
                for key, line in zip(json.loads(results[0]), results[1:])
            }
            delta = dict(
                content=json.dumps(
                    dict(quotes=quotes, conflict=len(set(quotes.values())) > 1),
                    ensure_ascii=False,
                )
            )
        events = [
            dict(choices=[dict(delta=delta, finish_reason=None)]),
            dict(choices=[], usage=dict(total_tokens=100)),
        ]
        return httpx.Response(
            200,
            text="".join("data: " + json.dumps(event) + "\n\n" for event in events)
            + "data: [DONE]\n\n",
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(**({"transport": httpx.MockTransport(serve)} | kw)),
    )
    return requests


async def approve(card):
    assert card["model"] == "local" and card["endpoint"] == "http://127.0.0.1:1/v1"
    return True


@pytest.mark.parametrize(
    "engine",
    [
        "python",
        pytest.param(
            "pi", marks=pytest.mark.skipif(not shutil.which("pi"), reason="需要 Pi CLI")
        ),
    ],
)
def test_execution(trial, monkeypatch, simulator, engine):
    store, task = trial
    monkeypatch.setenv("LINGER_SOURCE_ENGINE", engine)
    run = agent.Run(store, 1).source_task(task, lambda: task)
    assert asyncio.run(run.execute(approve)) == dict(
        quotes={"1": "保修期：12月", "2": "保修期：24月"}, conflict=True, missing=["3"]
    )
    assert len(simulator) == run.rounds == 4 and run.tokens == 400
    with pytest.raises(ValueError, match="重复派发"):
        asyncio.run(SourceRun(store, task, lambda: task).execute(approve))


CASES = [
    ("冲突", "重量", ("20g", "25g", "20g")),
    ("冲突", "容量", ("1L", "2L", "3L")),
    ("冲突", "保修期", ("一年", "一年", "两年")),
    ("冲突", "颜色", ("白", "灰", "灰")),
    ("冲突", "电压", ("9V", "5V", "12V")),
    ("一致", "接口", ("USB-C",) * 3),
    ("一致", "续航", ("8h",) * 3),
    ("一致", "型号", ("A",) * 3),
    ("缺失", "高度", ("3m", None, "4m")),
    ("缺失", "宽度", (None, "3cm", "3cm")),
    ("缺失", "温度", ("20℃", None, None)),
    ("缺失", "材质", ("铁", "铝", None)),
    ("改口", "电流", ("1A", "2A", "1A")),
    ("改口", "承重", ("2kg", "3kg", "4kg")),
    ("改口", "长度", ("2m", "3m", "3m")),
    ("停止", "厚度", ("2mm", "1mm", "2mm")),
    ("停止", "噪声", ("30dB", "28dB", "30dB")),
    ("停止", "功率", ("2W", "3W", "4W")),
    ("中断", "转速", ("10", "20", "30")),
    ("中断", "频率", ("50Hz", "60Hz", "50Hz")),
]


@pytest.mark.skipif(not shutil.which("pi"), reason="需要 Pi CLI")
def test_twenty_tasks(tmp_path, monkeypatch, simulator):
    stores = {e: Store(tmp_path / e) for e in ("python", "pi")}

    async def compare(engine, number, case):
        scenario, attribute, values = case
        monkeypatch.setenv("LINGER_SOURCE_ENGINE", engine)
        store = stores[engine]
        store.configure("openai", "local", "fixture", "http://127.0.0.1:1/v1")
        store.db.execute("UPDATE limits_config SET rate=1")
        sources = tuple(
            None if v is None else f"产品{i}\n{attribute}：{v}"
            for i, v in enumerate(values, 1)
        )
        task = SourceTask(str(number), "openai", attribute, sources, 1)
        current = task
        events = []
        start = time.monotonic()
        original = len(simulator)

        def emit(kind, value):
            nonlocal current
            events.append((kind, value, time.monotonic() - start))
            if kind == "receipt" and len(run.receipts) == 2:
                if scenario == "改口":
                    current = replace(task, revision=2, attribute="价格")
                if scenario == "停止":
                    if number == 16:
                        worker.cancel()
                    else:
                        run.stop()

        run = SourceRun(store, task, lambda: current, emit=emit)
        worker = asyncio.create_task(run.execute(approve))
        try:
            await worker
            assert scenario in ("冲突", "一致", "缺失")
        except asyncio.CancelledError:
            assert scenario == "停止"
        except ValueError as exc:
            assert (scenario == "改口" and "已变化" in str(exc)) or (
                scenario == "中断" and "网络中断" in str(exc)
            ), str(exc)
        elapsed = time.monotonic() - start
        receipts = [v for k, v, t in events if k == "receipt"]
        deliveries = [v for k, v, t in events if k == "result"]
        quotes = {str(i): attribute + "：" + v for i, v in enumerate(values, 1) if v}
        complete = scenario in ("冲突", "一致", "缺失")
        expected = dict(
            quotes=quotes,
            conflict=len(set(quotes.values())) > 1,
            missing=sorted({"1", "2", "3"} - set(quotes)),
        )
        assert deliveries == ([expected] if complete else [])
        assert len(receipts) == (1 + len(quotes) if complete else 2)
        assert len({r["call_id"] for r in receipts}) == len(receipts)
        assert all(
            r["revision"] == 1
            and (r["tool"] == "list_sources" or r["args"]["id"] in quotes)
            for r in receipts
        )
        calls = len(simulator) - original
        baseline = len(quotes) + 2 if complete else (3 if scenario == "中断" else 2)
        assert calls == baseline
        usage = store.rows(
            "select sum(tokens) tokens,sum(estimated) estimated,sum(cost) cost from usage where scope=?",
            "资料对照 " + task.id,
        )[0]
        assert usage["estimated"] == int(scenario == "中断")
        first = next(t for k, v, t in events if k == "receipt")
        return dict(
            engine=engine,
            id=number,
            scenario=scenario,
            deliveries=len(deliveries),
            citations=len(quotes) if complete else 0,
            calls=calls,
            extra=calls - baseline,
            first_ms=round(1000 * first, 2),
            total_ms=round(1000 * elapsed, 2),
            **usage,
        )

    async def compare_all():
        for i, case in enumerate(CASES, 1):
            original = len(simulator)
            a = await compare("python", i, case)
            middle = len(simulator)
            b = await compare("pi", i, case)
            assert simulator[original:middle] == simulator[middle:]
            print("P3", json.dumps([a, b], ensure_ascii=False))

    try:
        asyncio.run(compare_all())
    finally:
        for store in stores.values():
            store.db.close()


@pytest.mark.parametrize("choice", ["yes", "no", "reconfigure", "revoke"])
def test_agent_confirmation(trial, simulator, monkeypatch, choice):
    store, task = trial
    monkeypatch.delenv("LINGER_SOURCE_ENGINE", raising=False)
    monkeypatch.setenv("LINGER_PI_BIN", "/nonexistent")

    async def check():
        run = agent.Run(store, 1)
        current = task
        work = asyncio.create_task(run.compare_sources(task, lambda: current))
        event = await asyncio.wait_for(run.queue.get(), 2)
        assert event["kind"] == "approval" and not simulator
        card = event["value"]
        assert (
            "local" in card["args"]["接收模型"]
            and task.sources[0] == card["args"]["资料 1"]
        )
        assert "fixture" not in json.dumps(card)
        if choice == "reconfigure":
            store.configure("openai", "another", "fixture", "http://127.0.0.1:1/v1")
        if choice == "revoke":
            current = None
        run.pending[card["token"]].set_result(choice != "no")
        if choice == "yes":
            assert (await work)["conflict"] and simulator
        else:
            with pytest.raises(ValueError):
                await work
            assert not simulator
        assert not run.pending

    asyncio.run(check())


@pytest.mark.parametrize(
    "limits,calls",
    [({"max_rounds": 1}, 1), ({"max_tools": 1}, 2), ({"max_tokens": 10}, 0)],
)
def test_hard_limits(trial, simulator, limits, calls):
    store, task = trial
    task = replace(task, **limits)
    run = SourceRun(store, task, lambda: task)
    with pytest.raises(ValueError, match="超限"):
        asyncio.run(run.execute(approve))
    assert len(simulator) == calls and len(run.receipts) <= task.max_tools


def test_unknown_outcome(trial, simulator, monkeypatch):
    store, task = trial
    task = replace(task, timeout=0.02)

    async def slow(card):
        await asyncio.sleep(1)
        return True

    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(SourceRun(store, task, lambda: task).execute(slow))
    monkeypatch.setenv("LINGER_SOURCE_ENGINE", "pi")
    with pytest.raises(ValueError, match="待核对"):
        asyncio.run(SourceRun(store, task, lambda: task).execute(approve))
    assert not simulator


def test_unverified_claim(trial):
    store, task = trial
    run = SourceRun(store, task, lambda: task)
    run.approved = True
    run.tool("list", "list_sources", {})
    quotes = {"1": task.sources[0], "2": task.sources[1]}
    with pytest.raises(ValueError, match="读取回执"):
        run.verify(json.dumps(dict(quotes=quotes, conflict=True)))
    for key in quotes:
        run.tool(key, "read_excerpt", {"id": key})
    with pytest.raises(ValueError, match="冲突结论"):
        run.verify(json.dumps(dict(quotes=quotes, conflict=False)))
    quotes["2"] = "保修期：36月"
    with pytest.raises(ValueError, match="引用"):
        run.verify(json.dumps(dict(quotes=quotes, conflict=True)))


def test_cancel_during_rpc_read():
    from pi_bridge.rpc import events
    from types import SimpleNamespace

    async def check():
        async def readline():
            consumer.cancel()
            return b'{"type":"turn_start"}\n'

        proc = SimpleNamespace(stdout=SimpleNamespace(readline=readline))
        consumer = asyncio.create_task(anext(events(proc)))
        with pytest.raises(asyncio.CancelledError):
            await consumer

    asyncio.run(check())


def test_explicit_chat_comparison(tmp_path, simulator, monkeypatch):
    from test_stage3 import scenario

    monkeypatch.setenv("LINGER_SOURCE_ENGINE", "python")

    async def check(c, get, post, wait):
        app = c._transport.app
        app.state.discovery.store.configure(
            "openai", "local", "fixture", "http://127.0.0.1:1/v1"
        )
        ids = []
        for n in (12, 24, 12):
            row = (
                (
                    await c.post(
                        "attachments",
                        files={
                            "file": (
                                "sample.txt",
                                f"保修期：{n}月".encode(),
                                "text/plain",
                            )
                        },
                        data={"sid": "0"},
                    )
                )
                .raise_for_status()
                .json()
            )
            ids.append(row["id"])
        req = dict(
            provider="openai",
            unified=True,
            auto_route=True,
            text="/资料对照 保修期",
            attachments=ids,
        )
        assert (
            await c.post("chat", json={**req, "attachments": ids[:1]})
        ).status_code == 400
        task = asyncio.create_task(c.post("chat", json=req))
        for _ in range(200):
            active = app.state.active_chats.get(1)
            if active and active.pending:
                break
            if task.done():
                raise AssertionError(task.result().text)
            await asyncio.sleep(0.01)
        assert not simulator and active.pending
        await post("decision", token=next(iter(active.pending)), accept=True)
        events = [
            json.loads(line)
            for line in (await task).raise_for_status().text.splitlines()
        ]
        assert (
            next(e["value"]["tool"] for e in events if e["kind"] == "approval")
            == "compare_sources"
        )
        answer = "".join(e["value"] for e in events if e["kind"] == "text")
        assert "冲突" in answer and "资料 2" in answer and "24月" in answer, events
        assert len(simulator) == 5
        assert (await get("quality"))["success"] == [1, 1]

    asyncio.run(scenario(tmp_path, check))
