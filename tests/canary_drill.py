"""仅在临时项目运行，验证灰度通过、进程退出回退和原入口恢复。"""

import asyncio
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from pi_bridge import canary, improvement, releases, runtime_review, workspace
from storage import Store


async def wait(check):
    for _ in range(1100):
        if check():
            return
        await asyncio.sleep(0.1)
    raise AssertionError("等待灰度状态超时")


async def drill(temp, out):
    root = temp / "site"
    root.mkdir()
    workspace.snapshot(workspace.BASE, root, workspace.BASE / "data")
    runtime_review.add_assets(root, workspace.BASE)
    store = Store(temp / "private")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    records = []
    # 仅临时副本使用协议夹具，验收灰度状态转换。不能作为真实留出题成绩。
    from test_quality_v2 import report
    evaluation = temp / 'fixture-reports'
    evaluation.mkdir()
    with patch.object(workspace, "BASE", root), patch.dict(
        os.environ,
        {
            "LINGER_PI_PROJECTS": str(root),
            "LINGER_EMBED_DIR": "",
            "LINGER_MANAGED": "1",
            "LINGER_EVAL_DIR": str(evaluation),
        },
    ):
        service = canary.Supervisor(store, temp, window=2, interval=0.25)
        runner = asyncio.create_task(service.serve(port))
        try:
            await wait(lambda: service.accepting or runner.done())
            if runner.done():
                await runner
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}",
                headers={"X-Linger": "1"},
                trust_env=False,
            ) as client:

                async def approve(tool, **args):
                    assert tool in ("pi_verify", "pi_edit")
                    if tool == "pi_verify":
                        for build in (args['原版指纹'], args['候选指纹']):
                            (evaluation / f'{build}.json').write_text(json.dumps(report(build)))

                run = SimpleNamespace(
                    root=root,
                    store=store,
                    sid=1,
                    approve=approve,
                    record=lambda *args: None,
                    send=lambda *args: None,
                    improve_reason="灰度隔离演练",
                )
                for i in range(2):
                    copy = temp / f"copy{i}"
                    copy.mkdir()
                    originals = workspace.snapshot(root, copy, store.root)
                    rel = Path("web/style.css")
                    old = originals[rel]
                    new = (
                        old
                        + f"\n#send {{background: rgb({70+100*i},14,150)!important}}\n"
                    )
                    (copy / rel).write_text(new)
                    await improvement.evaluate(run, copy, originals)
                    assert (root / rel).read_text() == old
                    point = (
                        (await client.get("/api/recovery")).raise_for_status().json()[0]
                    )
                    assert point["canary"] and point["status"] == "待灰度确认", point
                    if not i:
                        first = point
                        baseline = old
                    previous = service.proc
                    (
                        await client.post("/api/recovery/canary", json=point)
                    ).raise_for_status()
                    await wait(
                        lambda: service.proc != previous
                        and service.accepting
                        or runner.done()
                    )
                    if runner.done():
                        await runner
                    assert previous.returncode is not None
                    candidate = service.proc
                    assert (await client.get("/style.css")).text == new
                    if i:
                        candidate.kill()
                        await wait(
                            lambda: service.proc != candidate
                            and service.accepting
                            or runner.done()
                        )
                        if runner.done():
                            await runner
                        assert (await client.get("/style.css")).text == old
                    await wait(
                        lambda: not list(releases.location(store).glob("*.trial"))
                    )
                    state = (await client.get("/api/health")).raise_for_status().json()
                    assert state["database"] and state["scheduler"]
                    records.append(
                        dict(
                            previous=previous.pid,
                            candidate=candidate.pid,
                            serving=service.proc.pid,
                            port=port,
                            healthy=True,
                            rollback=bool(i),
                        )
                    )
                    print(records[-1], flush=True)
                last = service.proc
                (await client.post("/api/recovery", json=first)).raise_for_status()
                await wait(
                    lambda: service.proc != last and service.accepting or runner.done()
                )
                if runner.done():
                    await runner
                assert (await client.get("/style.css")).text == baseline
                state = (await client.get("/api/health")).raise_for_status().json()
                assert state["database"] and state["scheduler"]
                records.append(
                    dict(
                        manual_restore=True,
                        previous=last.pid,
                        serving=service.proc.pid,
                        port=port,
                        healthy=True,
                    )
                )
                print(records[-1], flush=True)
            out.write_text(json.dumps(records, indent=2))
        finally:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)
            await service.stop()
            store.db.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(drill(Path(folder), Path(sys.argv[1])))
