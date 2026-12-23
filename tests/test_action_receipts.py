import asyncio
import pytest
import studio
from core import receipts
from storage import Store
from jobs import Jobs, Job
from tools import execute


def test_replay_and_conflict(tmp_path, monkeypatch):
    s = Store(tmp_path)
    jobs = Jobs(s)
    args = dict(title="标题", format="md", body="不应进入回执")

    def save():
        return studio.from_chat(s, 1, **args)

    a = receipts.apply(s.db, "a", 1, "artifact", args, save)
    assert receipts.apply(s.db, "a", 1, "artifact", args, save) == a
    with pytest.raises(ValueError):
        receipts.apply(s.db, "a", 1, "artifact", dict(args, body="其他"), save)
    assert len(s.rows("SELECT * FROM versions")) == 1
    assert args["body"] not in str(s.rows("SELECT * FROM action_receipts"))

    def fail(*args):
        raise RuntimeError()

    monkeypatch.setattr(receipts, "finish", fail)
    with pytest.raises(RuntimeError):
        receipts.apply(
            s.db,
            "b",
            1,
            "schedule",
            {},
            lambda: jobs.create(Job(kind="reminder", text="test")),
        )
    assert not s.rows("SELECT * FROM jobs")
    assert not s.rows("SELECT * FROM action_receipts WHERE id='b'")
    s.db.close()


def test_unknown_file_after_restart(tmp_path, monkeypatch):
    s = Store(tmp_path)
    args = dict(name="demo.md", content="原稿")

    def fail(*args):
        raise RuntimeError()

    with monkeypatch.context() as patch:
        patch.setattr(receipts, "finish", fail)
        with pytest.raises(RuntimeError):
            asyncio.run(receipts.write(s, "w", 1, args, execute))
    s.db.close()
    s = Store(tmp_path)
    assert "一致" in receipts.check_file(s, "w")
    path = s.workspace / "demo.md"
    path.write_text("外部改动")
    assert "不同" in receipts.check_file(s, "w")
    with pytest.raises(ValueError, match="待核"):
        asyncio.run(receipts.write(s, "w", 1, args, execute))
    assert path.read_text() == "外部改动"
    assert asyncio.run(receipts.write(s, "new", 1, args, execute)) == "已写入 demo.md"
    path.write_text("外部改动")
    assert asyncio.run(receipts.write(s, "new", 1, args, execute)) == "已写入 demo.md"
    assert path.read_text() == "外部改动"
    s.db.close()


def test_decision_cannot_repeat(tmp_path):
    from test_stage3 import scenario

    async def check(c, get, post, wait):
        import json

        async def send():
            return await c.post(
                "chat",
                json=dict(
                    provider="offline",
                    unified=True,
                    auto_route=True,
                    text="每天上午八点提醒我喝水",
                ),
            )

        task = asyncio.create_task(send())
        for _ in range(100):
            active = c._transport.app.state.active_chats
            if active and next(iter(active.values())).pending:
                break
            await asyncio.sleep(0.01)
        token = next(iter(next(iter(active.values())).pending))
        await post("decision", token=token, accept=True)
        result = await task
        events = [json.loads(line) for line in result.text.splitlines()]
        op = next(e["value"]["operation"] for e in events if e["kind"] == "approval")
        assert (
            await c.post("decision", json=dict(token=token, accept=True))
        ).status_code == 409
        rows = await get("action-receipts")
        assert len(rows) == 1 and rows[0]["id"] == op and "喝水" not in str(rows)
        assert len(await get("jobs")) == 1

    asyncio.run(scenario(tmp_path, check))
