import asyncio
import time

import agent
import jobs
import maintenance
import runtime
from identity import read_profile
from storage import Store
from test_stage3 import scenario


def test_resume_chat_after_restart(tmp_path, monkeypatch):
    async def first(store, provider, messages, allow):
        yield "text", "第一段🌿"
        assert (
            Store(tmp_path).rows("SELECT content FROM messages WHERE role='partial'")[
                0
            ]["content"]
            == "第一段🌿"
        )
        raise ValueError("模拟服务中断")

    async def second(store, provider, messages, allow):
        assert (
            not allow
            and messages[-2]["content"] == "第一段🌿"
            and messages[-3]["content"] == "原问题"
        )
        assert "小叶" in messages[0]["content"]
        yield "text", "第二段"

    async def before(c, get, post, wait):
        await post("profile", name="小叶", tone="温和")
        await c.post("chat", json=dict(text="原问题", provider="ollama"))
        assert (await get("checkpoints"))[0]["size"] == 4

    async def after(c, get, post, wait):
        part = (await get("history/1"))[1]
        req = dict(text="续写", provider="ollama", resume=part["id"], length=4, sid=1)
        for change in [dict(length=5), dict(provider="offline"), dict(sid=99)]:
            assert (await c.post("chat", json={**req, **change})).status_code >= 400
        assert "第二段" in (await c.post("chat", json=req)).text
        assert (await c.post("chat", json=req)).status_code == 409
        rows = await get("history/1")
        assert rows[1]["role"] == "assistant" and rows[1]["content"] == "第一段🌿第二段"
        assert not await get("checkpoints") and (await get("health"))["scheduler"]

    monkeypatch.setattr(agent, "model", first)
    asyncio.run(scenario(tmp_path, before))
    monkeypatch.setattr(agent, "model", second)
    asyncio.run(scenario(tmp_path, after))


def test_background_resume_after_restart(tmp_path, monkeypatch):
    async def interrupted(store, provider, messages, allow):
        yield "text", "上半部分"
        await asyncio.sleep(20)

    async def complete(store, provider, messages, allow):
        assert messages[-2]["content"] == "上半部分" and not allow
        yield "text", "下半部分"

    async def before(c, get, post, wait):
        await post("jobs", text="任务", kind="agent", provider="ollama")
        for _ in range(60):
            if (await get("jobs"))[0].get("saved"):
                return
            await asyncio.sleep(0.02)
        raise AssertionError("没有保存断点")

    async def after(c, get, post, wait):
        row = (await get("jobs"))[0]
        assert row["status"] == "中断" and "上半部分" in row["result"]
        await post("jobs/1/retry", runs=0, resume=True)
        row = await wait(1)
        assert row["result"] == "上半部分下半部分" and "saved" not in row

    monkeypatch.setattr(jobs, "model", interrupted)
    asyncio.run(scenario(tmp_path, before))
    monkeypatch.setattr(jobs, "model", complete)
    asyncio.run(scenario(tmp_path, after))


def test_active_stream_outlives_idle_limit(tmp_path, monkeypatch):
    async def stream(*args):
        for _ in range(6):
            await asyncio.sleep(0.04)
            yield "text", "好"

    monkeypatch.setattr(agent, "model", stream)
    monkeypatch.setattr(agent, "MODEL_TIMEOUT", 0.15)
    store = Store(tmp_path)
    start = time.monotonic()
    asyncio.run(agent.Run(store, 1).start("ollama", "继续"))
    assert time.monotonic() - start > 0.15 and store.rows(
        "SELECT content FROM messages WHERE role='assistant'"
    ) == [{"content": "好" * 6}]


def test_profile_in_backup_and_log_rotation(tmp_path):
    src = tmp_path / "src"

    async def check(c, get, post, wait):
        await post("profile", name="小叶", tone="轻松", animate=False)
        assert (
            await c.post("profile", json=dict(name="小叶", avatar="../"))
        ).status_code == 400
        assert (await c.post("pictures", json=dict(png="no"))).status_code == 400

    asyncio.run(scenario(src, check))
    store = Store(src)
    pw = "test-passphrase-v5"
    maintenance.restore(maintenance.export(store, pw), pw, tmp_path / "restored")
    p = read_profile(Store(tmp_path / "restored"))
    assert p.name == "小叶" and not p.animate
    log = runtime.runtime_log(src)
    handler = log.handlers[0]
    handler.maxBytes = 80
    for _ in range(8):
        log.info("测试运行日志轮转")
    handler.close()
    assert len(list(src.glob("runtime.log*"))) == 4


def test_personal_greeting_and_real_question(tmp_path, monkeypatch):
    calls = []

    async def fake(store, provider, messages, allow):
        calls.append((messages, allow))
        yield "text", "先看这个例子。" if allow else "我在呢。"

    monkeypatch.setattr(agent, "model", fake)

    async def check(c, get, post, wait):
        await post("profile", name="星星", address="小林")

        async def chat(text, provider="openai"):
            await c.post(
                "chat",
                json=dict(
                    text=text,
                    provider=provider,
                    sid=1 if (await get("home"))["sessions"] else 0,
                ),
            )
            return (await get("history/1"))[-1]["content"]

        assert await chat("hi") == "我在呢。"
        assert not calls[0][1] and "小林" in calls[0][0][0]["content"]
        assert await chat("星星，在吗？", "offline") == "在呢，你说。"
        await post("profile", address="林老师", tone="正式")
        await chat("Hi 👋")
        assert (
            "林老师" in calls[1][0][0]["content"]
            and "正式" in calls[1][0][0]["content"]
        )
        assert await chat("hi，帮我解释 Agent") == "先看这个例子。"
        assert (
            len(calls) == 3
            and calls[-1][1]
            and "简体中文" in calls[-1][0][0]["content"]
        )

    asyncio.run(scenario(tmp_path, check))
