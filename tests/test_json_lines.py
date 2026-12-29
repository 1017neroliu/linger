import asyncio
import json
import agent
from core import json_lines
from test_stage3 import scenario

BODY = '{"name":"蓝鲸","n":1}\r\n{"name":"翠鸟","n":2}\r\n'


def test_json_lines_upload_and_history(tmp_path, monkeypatch):
    calls = []

    async def model(store, provider, messages, allow):
        assert not allow
        assert "蓝鲸" in messages[-1]["content"] and "翠鸟" in messages[-1]["content"]
        calls.append(provider)
        yield "text", "已分析两项"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store

        async def upload(name):
            response = await c.post(
                "attachments",
                files={
                    "file": (name, BODY.encode("utf-8-sig"), "application/octet-stream")
                },
            )
            row = response.raise_for_status().json()
            assert row["kind"] == "text"
            return row["id"]

        async def ask(text, sid=0, aid=None, provider="openai"):
            res = await c.post(
                "chat",
                json=dict(
                    text=text,
                    provider=provider,
                    unified=True,
                    auto_route=True,
                    quick_reads=True,
                    sid=sid,
                    attachments=[aid] if aid else [],
                ),
            )
            events = [json.loads(x) for x in res.raise_for_status().text.splitlines()]
            assert all(e["kind"] not in ("error", "approval") for e in events), events
            return events[0]["value"], "".join(
                e["value"] for e in events if e["kind"] == "text"
            )

        aid = await upload("样本.JSONL")
        assert "2 条有效" in (await get(f"attachments/{aid}/preview?sid=0"))["content"]
        sid, result = await ask("查看这里写了什么", aid=aid)
        assert "蓝鲸" in result and "翠鸟" in result and not calls
        assert (await c.get(f"attachments/{aid}/preview?sid=0")).status_code == 404
        assert "2 条有效" in (await ask("/读取 样本.JSONL", sid))[1]
        assert "已分析两项" in (await ask("分析附件里的数据", sid))[1]
        other = await upload("other.ndjson")
        assert "已分析两项" in (await ask("请总结 other.ndjson", aid=other))[1]
        assert calls == ["openai", "openai"]
        old = await upload("老数据.jsonl")
        s.db.execute(
            "update attachments set kind='file',text='',mime='application/octet-stream' where id=?",
            (old,),
        )
        (s.workspace / "老数据.jsonl").write_text("错误来源")
        sid, answer = await ask("读取老数据.jsonl", aid=old, provider="offline")
        assert "蓝鲸" in answer and "错误来源" not in answer
        assert "翠鸟" in (await ask("读取刚才上传的附件", sid))[1]
        assert "已分析两项" in (await ask("帮我分析刚才上传的附件", sid))[1]
        assert "翠鸟" in (await get(f"attachments/{old}/preview?sid={sid}"))["content"]
        assert (
            await c.get(f"attachments/{old}/preview?sid={sid+1}")
        ).status_code == 404
        assert (
            "蓝鲸"
            in (
                await ask("", aid=await upload("empty-query.jsonl"), provider="offline")
            )[1]
        )
        assert (
            await c.post(
                "attachments", files={"file": ("invalid.jsonl", b"\xff", "text/plain")}
            )
        ).status_code == 400

    asyncio.run(scenario(tmp_path, check))


def test_full_scan_and_format():
    result = json_lines.summary("\n" + BODY * 1000 + "oops\nNaN\n", 300)
    assert "2000 条有效" in result and "2002、2003" in result and "仅展示" in result
    assert "附件为空" in json_lines.summary(" \r\n")
    assert "0 条有效" in json_lines.summary("not json")
    assert "2 条有效" in json_lines.summary("false\nnull")
