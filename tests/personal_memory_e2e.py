"""在独立临时数据目录启动三个真实服务进程，按流式 HTTP 协议重放个人资料生命周期。"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

from test_personal_memory import INTRO, QUESTION, UPDATE


@contextmanager
def service(root):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--no-access-log",
            "--log-level",
            "warning",
        ],
        env={**os.environ, "LINGER_DATA": str(root), "LINGER_EMBED_DIR": ""},
    )
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}/api/",
            headers={"X-Linger": "1"},
            trust_env=False,
            timeout=10,
        ) as client:
            for _ in range(150):
                assert proc.poll() is None
                try:
                    if client.get("health").raise_for_status().json()["database"]:
                        break
                except httpx.ConnectError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("测试实例启动超时")
            yield client
    finally:
        proc.terminate()
        proc.wait(timeout=15)


def chat(client, text, expected=""):
    seen = []
    body = ""
    with client.stream(
        "POST",
        "chat",
        json=dict(provider="offline", text=text, unified=True, auto_route=True),
    ) as stream:
        stream.raise_for_status()
        for line in stream.iter_lines():
            event = json.loads(line)
            kind, value = event["kind"], event["value"]
            assert kind != "error", value
            if kind == "sid":
                sid = value
            if kind == "approval":
                assert value["tool"] == expected
                seen.append(expected)
                client.post(
                    "decision", json={"token": value["token"], "accept": True}
                ).raise_for_status()
            if kind == "text":
                body += value
    assert seen == ([expected] if expected else [])
    return sid, body


def check(root):
    with service(root) as c:
        sid, result = chat(c, INTRO, "remember")
        assert "USER.md" in result
        new, result = chat(c, QUESTION)
        assert sid != new and "四口" in result and "老师" in result
        print("新建独立会话 · 写入回读与家庭概述通过")
    with service(root) as c:
        assert "老师" in chat(c, "我爱人是做什么工作的？")[1]
        chat(c, UPDATE, "correct_memory")
        current = chat(c, "我妻子现在是做什么工作的？")[1]
        assert "会计" in current and "老师" not in current
        chat(c, "请忘记我妻子的职业", "forget_memory")
        print("第一次重启 · 自然提问、更新与遗忘审批通过")
    from storage import Store
    from memory import index

    store = Store(root)
    index.reset(store)
    index.sync(store)
    store.db.close()
    with service(root) as c:
        assert "没有找到" in chat(c, "我老婆做什么工作？")[1]
        assert "女儿5岁" in chat(c, QUESTION)[1]
        for word in ("会计", "老师"):
            assert not c.post("recall", json={"query": word}).raise_for_status().json()
        print("第二次重启 · 重建索引后旧值不可召回，其他资料保留")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        check(Path(folder))
