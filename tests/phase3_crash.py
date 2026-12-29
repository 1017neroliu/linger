"""只终止本脚本创建的临时服务。真实进程崩溃，模型和网页使用固定响应。"""

import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

import httpx


def serve(root, port):
    import agent
    from app import create_app
    import tools
    import uvicorn

    def record(name):
        with (root / "calls").open("a") as file:
            print(name, file=file)

    async def model(store, provider, messages, allow, **kwargs):
        if kwargs.get("response_format"):
            record("规划")
            yield (
                "text",
                json.dumps(
                    dict(
                        steps=[
                            dict(name="材料", requires=[], check="核实原文"),
                            dict(name="风险", requires=["材料"], check="风险分析"),
                            dict(
                                name="建议",
                                requires=["材料", "风险"],
                                check="可执行建议",
                            ),
                        ]
                    )
                ),
            )
        elif kwargs:
            role = messages[0]["content"].split("。")[0]
            record(role)
            if role == "材料" and len(messages) == 2:
                yield (
                    "call",
                    dict(
                        id="s",
                        function=dict(
                            name="search", arguments=json.dumps(dict(query="陶艺"))
                        ),
                    ),
                )
            elif role == "材料" and not (root / "restart").exists():
                record("搜索后中断")
                await asyncio.sleep(30)
            elif role == "风险" and not (root / "second").exists():
                await asyncio.sleep(30)
            else:
                if role == "建议":
                    assert (
                        "风险结论" in messages[1]["content"]
                        and "材料结论" in messages[1]["content"]
                    )
                yield "text", role + "结论"
        else:
            assert not allow and "建议结论" in str(messages)
            record("复核")
            yield "text", "模拟复核交付成功"

    async def execute(store, tool, args):
        assert tool == "search"
        record("搜索")
        return tools.SearchResults([("陶艺", "https://example.org/art")])

    tools.execute = execute
    agent.model = model
    uvicorn.run(
        create_app(root / "private"), host="127.0.0.1", port=port, log_level="error"
    )


def wait(predicate):
    for _ in range(300):
        try:
            if predicate():
                return
        except httpx.ConnectError:
            pass
        time.sleep(0.1)
    raise AssertionError("超时")


def test(root, out):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    results = []
    for stage in range(4):
        if stage >= 2:
            (root / "second").touch()
        if stage:
            (root / "restart").touch()
        proc = subprocess.Popen(
            [sys.executable, __file__, "server", str(root), str(port)],
            env={**os.environ, "LINGER_EMBED_DIR": ""},
        )
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}/api/",
                headers={"X-Linger": "1"},
                trust_env=False,
                timeout=10,
            ) as c:
                wait(lambda: c.get("health").status_code == 200)

                def status():
                    return c.get("executions").raise_for_status().json()[0]

                if stage == 0:
                    with c.stream(
                        "POST",
                        "chat",
                        json=dict(
                            text="自主规划并联网分析陶艺，生成报告",
                            provider="ollama",
                            unified=True,
                            auto_route=True,
                        ),
                    ) as stream:
                        for line in stream.iter_lines():
                            event = json.loads(line)
                            if event["kind"] == "approval":
                                assert event["value"]["tool"] == "subtask_network"
                                c.post(
                                    "decision",
                                    json=dict(
                                        token=event["value"]["token"],
                                        accept=True,
                                        unattended=True,
                                    ),
                                ).raise_for_status()
                            assert event["kind"] != "error", event
                if stage < 2:
                    marker = "搜索后中断" if stage == 0 else "风险"
                    wait(
                        lambda: (root / "calls").exists()
                        and marker in (root / "calls").read_text()
                    )
                    results.append(status())
                    assert results[-1]["actions"][stage]["state"] == "执行中"
                    if stage == 1:
                        assert results[-1]["actions"][0]["state"] == "完成"
                    proc.kill()
                    proc.wait(timeout=10)
                else:
                    wait(lambda: status()["state"] == "已完成")
                    time.sleep(1.2)
                    results.append(status())
                    history = c.get("history/1").raise_for_status().json()
                    assert sum("模拟复核交付成功" in m["content"] for m in history) == 1
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=15)
    calls = (root / "calls").read_text().splitlines()
    assert calls == [
        "规划",
        "材料",
        "搜索",
        "材料",
        "搜索后中断",
        "材料",
        "风险",
        "风险",
        "建议",
        "复核",
    ], calls
    out.write_text(
        json.dumps(
            dict(calls=calls, stages=results, history=history),
            ensure_ascii=False,
            indent=2,
        )
    )
    print("恢复成功，首次批准后三次重启，搜索和交付各一次")


if __name__ == "__main__":
    if sys.argv[1] == "server":
        serve(Path(sys.argv[2]), int(sys.argv[3]))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            test(Path(tmp), Path(sys.argv[1]))
