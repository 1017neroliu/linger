import asyncio
import json
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from app import create_app
from pi_bridge import PiRun, workspace
from storage import Store


def test_workspace(tmp_path):
    root, data, temp = (
        tmp_path / "source",
        tmp_path / "source/private",
        tmp_path / "copy",
    )
    data.mkdir(parents=True)
    temp.mkdir()
    for name in ["main.py", ".env", "private/main.py", "credentials.json", "vault.key"]:
        (root / name).write_text("original")
    (root / "link.py").symlink_to(data / "main.py")
    assert workspace.snapshot(root, temp, data) == {Path("main.py"): "original"}
    with pytest.raises(ValueError):
        workspace.apply(root, Path("main.py"), data, "stale", "changed")
    for name in [
        "link.py",
        "../out.py",
        "private/main.py",
        ".git/config.py",
        "/tmp/escape.py",
    ]:
        with pytest.raises(ValueError):
            workspace.apply(root, Path(name), data, None, "changed")
    workspace.apply(root, Path("sub/a.py"), data, None, "created")
    assert (root / "sub/a.py").read_text() == "created"


def test_session_boundaries(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGER_PI_PROJECTS", str(tmp_path))

    async def check():
        transport = httpx.ASGITransport(app=create_app(tmp_path / "data"))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost", headers={"X-Linger": "1"}
        ) as c:
            key = next(iter((await c.get("/api/home")).json()["projects"]))
            args = dict(provider="offline", text="/时间")
            assert (
                await c.post("/api/chat", json=dict(args, project="0" * 16))
            ).status_code == 400
            assert (
                await c.post("/api/chat", json=dict(args, project=key, attachments=[1]))
            ).status_code == 400
            reply = await c.post("/api/chat", json=args)
            sid = json.loads(reply.text.splitlines()[0])["value"]
            assert (
                await c.post("/api/chat", json=dict(args, project=key, sid=sid))
            ).status_code == 409

    asyncio.run(check())


@pytest.fixture
def local_model(tmp_path, monkeypatch, request):
    calls = []

    class Model(BaseHTTPRequestHandler):
        def do_POST(self):
            calls.append(
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            steps = [
                ("project_read", {"path": "../forbidden.txt"}),
                ("project_read", {"path": "main.py"}),
                ("project_bash", {"command": "pwd"}),
                ("project_write", {"path": "main.py", "content": "print(0)\n"}),
                (
                    "project_edit",
                    {
                        "path": "main.py",
                        "edits": [{"oldText": "print(0)", "newText": "print(2)"}],
                    },
                ),
            ]
            if getattr(request, "param", "") == "readonly":
                steps = steps[1:2]
            n = len(calls) - 1
            delta = {"role": "assistant"}
            if n < len(steps):
                name, args = steps[n]
                delta["tool_calls"] = [
                    dict(
                        index=0,
                        id=f"call{n}",
                        type="function",
                        function=dict(name=name, arguments=json.dumps(args)),
                    )
                ]
            else:
                delta["content"] = "已检查副本"
            for item, finish in [
                (delta, None),
                ({}, "tool_calls" if n < len(steps) else "stop"),
            ]:
                event = dict(
                    id="chatcmpl-test",
                    object="chat.completion.chunk",
                    created=1,
                    model="local",
                    choices=[dict(delta=item, finish_reason=finish, index=0)],
                )
                self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(config))
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    (config / "settings.json").write_text(
        json.dumps(
            dict(
                defaultProvider="fixture",
                defaultModel="local",
                retry={"enabled": False},
            )
        )
    )
    (config / "models.json").write_text(
        json.dumps(
            dict(
                providers=dict(
                    fixture=dict(
                        api="openai-completions",
                        baseUrl=f"http://127.0.0.1:{server.server_port}/v1",
                        apiKey="fixture",
                        models=[dict(id="local")],
                    )
                )
            )
        )
    )
    try:
        yield calls
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(not shutil.which("pi"), reason="需要 Pi CLI")
@pytest.mark.parametrize("accept", [True, False])
def test_pi_rpc(tmp_path, local_model, accept):
    store = Store(tmp_path / "data")
    root = tmp_path / "source"
    root.mkdir()
    file = root / "main.py"
    file.write_text("print(1)\n")

    async def task(prompt):
        run = PiRun(store, 1, root, "a" * 32)
        work = asyncio.create_task(run.start("offline", prompt))
        seen = []
        while (event := await run.queue.get()) is not None:
            seen.append(event)
            if event["kind"] == "approval":
                card = event["value"]
                if card["tool"] == "path_check":
                    assert str(root) in card["args"]["目标"]
                elif card["tool"] == "pi_start":
                    assert card["args"]["模型"] == "Pi · fixture/local"
                elif card["tool"] == "pi_command":
                    assert card["args"]["命令"] == "pwd"
                else:
                    assert "-print(1)" in card["args"]["变更"]
                    assert file.read_text() == "print(1)\n"
                run.pending[card["token"]].set_result(
                    card["tool"] in ("path_check", "pi_start", "pi_command") or accept
                )
        await work
        assert not any(e["kind"] == "error" for e in seen), seen
        assert run.answer == "已检查副本"

    asyncio.run(asyncio.wait_for(task("检查并修改"), 20))
    assert {t["function"]["name"] for t in local_model[0]["tools"]} == {
        "project_" + n for n in ["read", "write", "edit", "ls", "find", "grep", "bash"]
    }
    assert "仅允许访问当前项目副本" in str(local_model[1]["messages"][-1])
    assert "/workspace" in str(local_model[3]["messages"][-1])
    assert "Successfully wrote" in str(local_model[4]["messages"][-1])
    assert file.read_text() == ("print(2)\n" if accept else "print(1)\n")
    asyncio.run(asyncio.wait_for(task("继续"), 20))
    assert "检查并修改" in str(local_model[-1]["messages"])
    # 模拟服务没有 usage，每个实际请求都应留下可对账的未计量原因。
    rows = store.rows(
        "SELECT tokens,reason,trace FROM pi_usage p JOIN pi_meter m ON p.id=m.usage_id"
    )
    assert len(rows) == len(local_model)
    assert len({row["trace"] for row in rows}) == 2
    assert all(not row["tokens"] and row["reason"] for row in rows)
    assert store.rows("SELECT 1 FROM failure_details")


@pytest.mark.skipif(not shutil.which("pi"), reason="需要 Pi CLI")
def test_stop_during_approval(tmp_path, local_model, monkeypatch):
    def unexpected(*args):
        pytest.fail("批准前不能读取源码")

    monkeypatch.setattr(workspace, "snapshot", unexpected)

    async def check():
        run = PiRun(Store(tmp_path / "data"), 1, tmp_path, "b" * 32)
        task = asyncio.create_task(run.start("offline", "取消"))
        while (event := await run.queue.get()) is not None:
            if event["kind"] == "approval":
                task.cancel()
                break
        await task
        assert event and event["kind"] == "approval"
        assert not run.pending
        assert not local_model

    asyncio.run(asyncio.wait_for(check(), 10))


@pytest.mark.skipif(not shutil.which("pi"), reason="需要 Pi CLI")
def test_evidence_invalidated_before_send(tmp_path, local_model):
    from recall import search

    store = Store(tmp_path / "data")
    store.add(2, "user", "待复核的依据")
    digest = search(store, "依据")[0]["digest"]

    async def check():
        run = PiRun(store, 1, tmp_path, "c" * 32)
        run.evidence = [digest]
        task = asyncio.create_task(run.start("offline", "请核对"))
        seen = []
        while (e := await run.queue.get()) is not None:
            seen.append(e)
            if e["kind"] == "approval":
                if e["value"]["tool"] == "pi_start":
                    assert "待复核的依据" in str(e)
                    store.db.execute("INSERT INTO excluded VALUES(?)", (digest,))
                run.pending[e["value"]["token"]].set_result(True)
        await task
        assert not local_model and "所选记忆已变化" in str(seen)

    asyncio.run(asyncio.wait_for(check(), 12))
    store.db.close()


@pytest.mark.skipif(not shutil.which("pi"), reason="需要 Pi CLI")
@pytest.mark.parametrize("local_model", ["readonly"], indirect=True)
def test_pi_readonly_usage(tmp_path, local_model):
    from datetime import date
    import budget

    store = Store(tmp_path / "data")
    sid = store.db.execute(
        "INSERT INTO sessions(title) VALUES(?)", (f"[test] {date.today()} Pi 只读核算",)
    ).lastrowid
    root = tmp_path / "source"
    root.mkdir()
    (root / "main.py").write_text("print(42)\n")

    async def check():
        run = PiRun(store, sid, root, "f" * 32)
        prompt = "只读核实本地样例中输出的数字"
        store.add(sid, "user", prompt)
        task = asyncio.create_task(run.start("offline", prompt))
        while (event := await run.queue.get()) is not None:
            if event["kind"] == "approval":
                card = event["value"]
                run.pending[card["token"]].set_result(
                    card["tool"] in ("pi_start", "path_check")
                )
        await task
        assert run.answer == "已检查副本"
        assert "project_read（副本）" in run.completed
        report = budget.report(store)
        assert len(local_model) == report["pi"][0]["calls"] == 2
        assert report["pi"][0]["unmetered"] == 2
        assert report["pi_tasks"][0]["trace"] == run.trace_id
        assert report["pi_tasks"][0]["reason"]

    asyncio.run(asyncio.wait_for(check(), 30))
    store.db.close()
