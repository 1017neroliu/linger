import asyncio
import pytest
from fastapi import HTTPException
import agent
from core import capabilities
from storage import Store
from test_stage3 import scenario


def test_probes(tmp_path, monkeypatch):
    async def fake(store, provider, messages, allow, **kw):
        assert (
            kw["probe"] and len(messages) == 1 and "私密" not in messages[0]["content"]
        )
        if allow:
            assert allow == {"time"}
            yield "call", dict(function=dict(name="time", arguments="{}"))
        elif "response_format" in kw:
            yield "text", '{"ok":1}'
        else:
            yield "text", "OK"

    monkeypatch.setattr(agent, "model", fake)

    async def check(c, get, post, wait):
        s = Store(tmp_path)
        s.add(1, "user", "私密")
        assert not await get("model-capabilities")
        for kind in ("chat", "tools", "schema"):
            result = await c.post(
                "probe", json=dict(provider="ollama", capability=kind)
            )
            assert result.status_code == (502 if kind == "schema" else 200)
        assert {
            r["capability"]: r["passed"] for r in await get("model-capabilities")
        } == {"chat": True, "tools": True, "schema": False}
        assert len(s.rows("SELECT * FROM messages")) == 1
        s.configure("ollama", "another", None)
        assert not await get("model-capabilities")
        with pytest.raises(HTTPException):
            with capabilities.checking(s, "ollama", "tools"):
                s.configure("ollama", "different", None)
        assert not capabilities.listing(s)
        s.db.close()

    asyncio.run(scenario(tmp_path, check))
