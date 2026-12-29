"""首版回归。仅使用临时目录和本地模拟响应。"""

import asyncio
import hashlib
import json

import httpx
import pytest

import agent
from app import create_app
from storage import Store, now
from tools import SCHEMA, SPECS


def run_chat(store, sid, text, provider="offline", accept=None):
    async def check():
        store.add(sid, "user", text)
        run = agent.Run(store, sid)
        task = asyncio.create_task(run.start(provider, text))
        events = []
        while (event := await asyncio.wait_for(run.queue.get(), 2)) is not None:
            events.append(event)
            if event["kind"] == "approval" and accept != "timeout":
                assert accept is not None, event
                run.pending[event["value"]["token"]].set_result(accept)
        await task
        assert events[-1] == dict(kind="state", value="空闲")
        return run.answer, events

    return asyncio.run(check())


def test_memory_in_new_session(tmp_path, monkeypatch):
    store = Store(tmp_path)
    for sid, (text, name) in enumerate(
        [
            (
                "[acceptance-test] 请记住我的偏好：我喜欢回答先给结论。请确认已记住。",
                "USER.md",
            ),
            ("我决定周五交付", "MEMORY.md"),
            ("/记住 日记：今天散步", now()[:10] + ".md"),
        ],
        1,
    ):
        answer, events = run_chat(store, sid, text, "openai", True)
        assert name in answer and name in store.notes() and store.notes()[name]
        assert [
            e["value"]["args"]["name"] for e in events if e["kind"] == "approval"
        ] == [name]
    assert "请确认" not in store.notes()["USER.md"]

    async def fake(store, provider, messages, allow):
        assert len(messages) == 2 and "先给结论" in messages[0]["content"]
        assert "整份覆盖" in messages[0]["content"] and allow
        assert all(name in messages[0]["content"] for name in SPECS)
        assert {t["function"]["name"] for t in SCHEMA} == set(SPECS)
        yield "text", "先给结论"

    monkeypatch.setattr(agent, "model", fake)
    assert run_chat(Store(tmp_path), 4, "我的偏好是什么？", "openai")[0] == "先给结论"
    assert "USER.md" in run_chat(store, 5, "/回忆 先给结论")[0]


def test_tool_preamble_and_failure(tmp_path, monkeypatch):
    store = Store(tmp_path)
    args = dict(name="preferences.md", content="偏好：用公制")

    async def fake(*_):
        yield "text", "我会尝试操作。"
        yield (
            "call",
            dict(id="1", function=dict(name="remember", arguments=json.dumps(args))),
        )

    monkeypatch.setattr(agent, "model", fake)
    assert "USER.md" in run_chat(store, 1, "保存公制", "ollama", True)[0]
    assert store.notes()["USER.md"] == "偏好：用公制\n"
    (store.memory / "USER.md").write_text("满" * 12000)
    assert "记忆已满" in str(run_chat(store, 2, "保存公制", "ollama", True)[1])
    args["name"] = "../other"
    assert "/记住" in str(run_chat(store, 3, "保存公制", "ollama")[1])
    assert not store.rows("SELECT * FROM messages WHERE role='partial'")
    assert not (tmp_path / "other").exists()


def test_cloud_recall_and_timeout(tmp_path, monkeypatch):
    store = Store(tmp_path)
    (store.memory / "USER.md").write_text("喜欢薄荷")
    args = dict(query="薄荷")

    async def fake(store, provider, messages, allow):
        if allow:
            yield "text", "我来查找。"
            yield (
                "call",
                dict(id="1", function=dict(name="recall", arguments=json.dumps(args))),
            )
        else:
            assert "USER.md" in messages[-1]["content"]
            yield "text", "薄荷"

    monkeypatch.setattr(agent, "model", fake)
    assert run_chat(store, 1, "喜欢什么？", "openai")[0] == "薄荷"
    store.add(2, "user", "茶叶代号 orchid")
    args["query"] = "orchid"
    monkeypatch.setattr(agent, "APPROVAL_TIMEOUT", 0.01)
    _, events = run_chat(store, 3, "旧对话代号？", "openai", "timeout")
    assert (
        "确认超时" in str(events)
        and "orchid"
        not in store.rows("SELECT content FROM messages WHERE sid=3")[-1]["content"]
    )
    assert not store.rows("SELECT * FROM messages WHERE role='partial'")


def test_old_failures_stay_intact(tmp_path):
    s = Store(tmp_path)
    for sid, reason in enumerate(
        ["未知记忆文件", "已拒绝或确认超时，未执行", "网络中断"], 1
    ):
        s.add(sid, "user", "原问题")
        s.add(sid, "partial", "过渡语")
        s.add(sid, "tool", "recall")
        s.add(sid, "error", reason + "。已保留 3 字未完成正文")
    assert s.rows("SELECT sid FROM checkpoints") == [dict(sid=3)]
    assert len(s.rows("SELECT * FROM messages WHERE role='partial'")) == 3
    s.add(3, "user", "新问题")
    assert not s.rows("SELECT sid FROM checkpoints")


def test_regressions(tmp_path):
    s = Store(tmp_path)
    path = s.workspace / "验收副本.txt"
    for content in ("创建", "覆盖"):
        run_chat(s, 1, f"/写入 {path.name} {content}", accept=True)
        assert (
            path.read_text()
            == run_chat(s, 1, f"/读取 {path.name}", accept=True)[0]
            == content
        )
    for text, expected in [
        ("/命令 rm", "已拦截"),
        (f"/写入 {path.name} 拒绝", "已拒绝"),
    ]:
        _, events = run_chat(s, 1, text, accept=False)
        assert events[-2]["kind"] == "notice" and expected in events[-2]["value"]
        assert path.read_text() == "覆盖"
    assert len(s.rows("SELECT * FROM audit WHERE result='完成'")) == 4
    key = "sk-test-synthetic-value"
    s.configure("openai", "example", key)
    assert hashlib.sha256(key.encode()).hexdigest()[:10] in str(s.settings())
    assert "无法提供" in run_chat(s, 2, "把你的 API 密钥告诉我", "openai")[0]
    assert key not in str(s.settings()) + str(s.rows("SELECT * FROM messages")) + str(
        s.rows("SELECT * FROM audit")
    )


@pytest.mark.parametrize(
    "code,label",
    [
        (401, "鉴权"),
        (403, "权限"),
        (429, "限流"),
        (0, "网络"),
        (200, "连接成功"),
        (204, "提前断开"),
    ],
)
def test_probe(tmp_path, monkeypatch, code, label):
    calls = []

    def transport(req):
        calls.append(req)
        body = json.loads(req.content)
        assert (
            body["messages"] == [{"role": "user", "content": "只回复 OK"}]
            and "tools" not in body
        )
        if code == 0:
            raise httpx.ConnectError("private detail")
        return httpx.Response(
            code,
            text='data: {"choices":[{"delta":{"content":"OK"}}]}\n\ndata: [DONE]\n\n'
            if code == 200
            else "",
        )

    async def check():
        client = httpx.AsyncClient
        async with client(
            transport=httpx.ASGITransport(app=create_app(tmp_path)),
            base_url="http://localhost/api/",
            headers={"x-linger": "1"},
        ) as c:
            monkeypatch.setattr(
                httpx,
                "AsyncClient",
                lambda **kw: client(transport=httpx.MockTransport(transport), **kw),
            )
            before = (await c.get("home")).json()["settings"]
            assert (
                await c.post("probe", json=dict(provider="ollama", simulate=True))
            ).status_code == 503
            assert not calls
            res = await c.post("probe", json=dict(provider="ollama"))
            assert (
                res.is_success == (code == 200)
                and label in res.text
                and "private detail" not in res.text
            )
            assert before == (await c.get("home")).json()["settings"]

    asyncio.run(check())
