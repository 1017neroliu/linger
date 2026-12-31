"""状态机目录和运行时快照的契约测试。"""

import asyncio

from agent import Run
from storage import Store

from core.state_machines import catalog, normalize_run_phase
from test_stage3 import scenario


def test_catalog_has_cross_layer_machines():
    machines = {item["id"]: item for item in catalog()}
    assert {
        "conversation",
        "job",
        "decision",
        "memory_candidate",
        "discovery",
        "goal",
        "workspace",
    } <= machines.keys()
    for item in machines.values():
        states = set(item["states"])
        assert item["transitions"]
        assert all(
            source in states and target in states
            for source, target in item["transitions"]
        )


def test_run_phase_normalization():
    assert normalize_run_phase("思考中") == "thinking"
    assert normalize_run_phase("等待确认") == "waiting"
    assert normalize_run_phase("未收到选项，正在重试一次") == "retrying"
    assert normalize_run_phase("未知阶段") == "working"


def test_state_machine_endpoint_is_read_only(tmp_path):
    async def check(client, get, post, wait):
        response = await client.get("state-machines")
        data = response.raise_for_status().json()
        ids = {machine["id"] for machine in data["machines"]}
        assert "conversation" in ids and "workspace" in ids
        assert data["runtime"]["active_chats"] == []
        assert data["runtime"]["jobs_running"] == 0

    asyncio.run(scenario(tmp_path, check))


def test_terminal_phase_preserves_idle_event(tmp_path):
    async def check():
        store = Store(tmp_path)
        for outcome, expected in [
            (None, "done"),
            (ValueError(), "error"),
            (asyncio.CancelledError(), "cancelled"),
        ]:
            run = Run(store, 1)

            async def loop(provider, text):
                run.send("state", "思考中")
                if outcome:
                    raise outcome

            run.loop = loop
            await run.start("offline", "测试")
            assert run.state_snapshot()["phase"] == expected
            events = []
            while (event := run.queue.get_nowait()) is not None:
                events.append(event)
            assert events[-1] == {"kind": "state", "value": "空闲"}

    asyncio.run(check())


def test_diagnostic_history_is_bounded_and_independent(tmp_path):
    run = Run(Store(tmp_path), 1)
    for _ in range(12):
        run.send("state", "思考中")
        run.send("state", "未注册的私人内容")
    history = run.state_snapshot()["history"]
    assert len(history) == 20 and "私人内容" not in str(history)
    history.clear()
    assert len(run.state_snapshot()["history"]) == 20
    catalog()[0]["transitions"][0].clear()
    assert len(catalog()[0]["transitions"][0]) == 2
