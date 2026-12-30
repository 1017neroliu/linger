"""通过聊天接口核对 /记忆 的本机读取与会话隔离。"""

import asyncio
import json

import agent
from core import experience
from identity import Profile, UserProfile
from memory import summaries
from storage import atomic, now
from test_stage3 import scenario
from test_summaries import draft, session


def test_memory_command_reads_local_records(tmp_path, monkeypatch):
    calls = []

    async def model(*args, **kwargs):
        calls.append(args[1])
        yield "text", "模型自行判断的状态表"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        atomic(
            store.memory / "USER.md", "偏好：简短回答\n[隐私]隐藏项\n[反馈 #3]反馈项"
        )
        atomic(store.memory / "MEMORY.md", "决定：下周验收\n[已过期]旧内容")
        atomic(store.memory / (now()[:10] + ".md"), "日记：整理照片")
        UserProfile(store).save(Profile(address="小林"), "设置")
        experience.save_preference(
            store, experience.Preference(scene="写作", rule="先列提纲")
        )
        for provider in ["openai", "ollama", "offline", "auto", "main"]:
            res = await c.post(
                "chat",
                json=dict(
                    provider=provider, text=" /记忆 ", unified=True, auto_route=True
                ),
            )
            events = [
                json.loads(line) for line in res.raise_for_status().text.splitlines()
            ]
            assert not calls, calls
            assert any(e["kind"] == "local" for e in events), events
            assert not any(e["kind"] in ("error", "approval") for e in events)
            text = "".join(e["value"] for e in events if e["kind"] == "text")
            for value in ("简短回答", "下周验收", "整理照片", "小林", "先列提纲"):
                assert value in text
            for value in ("隐藏项", "反馈项", "旧内容"):
                assert value not in text
            sid = next(e["value"] for e in events if e["kind"] == "sid")
            reply = (await get(f"history/{sid}"))[-1]
            assert reply["content"] == text and reply["provider"] == "offline"
            assert "先列提纲" not in str(store.context(sid))

    asyncio.run(scenario(tmp_path, check))


def test_memory_command_empty_and_saved_summaries(tmp_path):
    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store

        async def read():
            res = await c.post(
                "chat", json=dict(provider="openai", text="/记忆", simulate=True)
            )
            return res.raise_for_status().text

        assert "暂无" in await read()
        store.add(session(store), "user", "周报按风险和进度分两栏")
        docs = summaries.preview(store, 0)["rows"]
        summaries.persist(
            store, docs, [summaries.Draft.model_validate(draft())], False, False
        )
        assert "周报先列风险再写进度" not in await read()
        store.db.execute("UPDATE memory_summaries SET state='已保存'")
        assert "周报先列风险再写进度" in await read()

    asyncio.run(scenario(tmp_path, check))


def test_memory_command_read_failure_and_literal_text(tmp_path, monkeypatch):
    calls = []

    async def model(*args, **kwargs):
        calls.append(args[1])
        yield "text", "按普通文本处理"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        raw = dict(provider="openai", text="/记忆", unified=True)
        literal = await c.post("chat", json={**raw, "literal": True})
        assert "按普通文本处理" in literal.raise_for_status().text
        assert calls == ["openai"]
        (store.memory / "USER.md").write_bytes(b"\xff")
        result = await c.post("chat", json=raw)
        assert "无法读取本机记忆" in result.raise_for_status().text
        assert "暂无可显示" not in result.text
        assert calls == ["openai"]

    asyncio.run(scenario(tmp_path, check))
