"""仅使用临时数据库和合成日志，检查建议范围、版本与灰度开关。"""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import improvement_signals as signals
from pi_bridge import canary, releases, runtime_review, workspace
from storage import Store
from test_local_files import ask
from test_stage3 import scenario


def test_failure_groups_deduplicate_and_hide_details(tmp_path):
    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        for ident in (1, 1, 2, 3):
            s.audit(
                None, f"请求 {ident:012x} · 接口", "/api/private-path · HTTP 503 · 2 ms"
            )
            mid = s.add(1, "error", "原始错误")
            s.db.execute(
                "INSERT INTO failure_details VALUES(?,?)",
                (
                    mid,
                    json.dumps(
                        dict(
                            id=str(ident),
                            stage="工具执行",
                            tool="recall",
                            category="执行失败",
                            model="机密",
                        )
                    ),
                ),
            )
        rows = (await get("experience"))["proposals"]
        assert {r["kind"]: r["hits"] for r in rows} == {"接口异常": 3, "记忆检索": 3}
        assert (
            "原始错误" not in str(rows)
            and "private-path" not in str(rows)
            and "机密" not in str(rows)
        )
        item = rows[0]
        await post("improvements/" + item["kind"] + "/dismiss", latest=item["latest"])
        assert len((await get("experience"))["proposals"]) == 1
        s.db.execute("INSERT INTO session_flags(sid,archived) VALUES(1,1)")
        assert all(r["kind"] != "记忆检索" for r in signals.discover(s))
        s.audit(None, "自改验证失败", "敏感原始信息")
        assert any(r["kind"] == "自改回退" for r in signals.discover(s))
        assert not s.rows("SELECT * FROM jobs")

    asyncio.run(scenario(tmp_path, check))


def test_recipe_threshold_dismiss_save_and_forget(tmp_path):
    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        text = "/临时工具 去重、排序\n内部内容\n重复\n重复"
        sid, _, _ = await ask(c, post, text)
        await ask(c, post, text, sid)
        await ask(c, post, text, sid)
        assert not (await get("experience"))["skill_candidates"]
        await ask(c, post, text)
        (row,) = (await get("experience"))["skill_candidates"]
        assert row["runs"] == 4 and row["sessions"] == 2
        assert "内部内容" not in str(row) and not s.rows("SELECT * FROM skills")
        url = "skill-candidates/" + row["recipe"]
        await post(url, latest=row["latest"], version=row["version"])
        assert not (await get("experience"))["skill_candidates"]
        await ask(c, post, text)
        stale = await c.post(
            url, json=dict(name="整理", latest=row["latest"], version=row["version"])
        )
        assert stale.status_code == 409
        (row,) = (await get("experience"))["skill_candidates"]
        await post(url, name="整理", latest=row["latest"], version=row["version"])
        assert not (await get("experience"))["skill_candidates"]
        assert "内部内容" not in str(s.rows("SELECT * FROM skills"))
        s.db.execute(
            "INSERT INTO excluded SELECT source FROM recipe_usage ORDER BY id LIMIT 1"
        )
        assert len(s.rows("SELECT * FROM recipe_usage")) == 4
        s.db.execute("DELETE FROM messages WHERE role='user'")
        assert not s.rows("SELECT * FROM recipe_usage")

    asyncio.run(scenario(tmp_path, check))


def test_trial_requires_managed_version_and_idle(tmp_path, monkeypatch):
    async def check():
        root = tmp_path / "site"
        (root / "web").mkdir(parents=True)
        store = Store(tmp_path / "private")
        monkeypatch.setattr(workspace, "BASE", root)
        monkeypatch.setenv("LINGER_PI_PROJECTS", str(root))
        monkeypatch.delenv("LINGER_MANAGED", raising=False)
        rel = Path("web/style.css")
        (root / rel).write_text("old")
        version = "a" * 64
        run = SimpleNamespace(store=store, root=root, sid=1)
        path, entry = releases.prepare(
            run,
            {rel: ("old", "new")},
            staged={str(rel): "new"},
            candidate={"运行态": {}},
            before="b" * 64,
            report={"可试用": True},
            version=version,
        )
        path = releases.move(path, ".staged")
        with pytest.raises(ValueError):
            canary.request(store, entry["key"], version)
        monkeypatch.setenv("LINGER_MANAGED", "1")
        assert not canary.eligible(store, dict(entry, report={}))
        assert not canary.eligible(store, dict(entry, report={"可试用":False}))
        with pytest.raises(ValueError):
            canary.request(store, entry["key"], "b" * 64)
        canary.request(store, entry["key"], version)
        supervisor = canary.Supervisor(store, tmp_path)

        async def preflight(entry):
            pass

        async def health(path):
            return {"active": 1, "jobs": 0}

        monkeypatch.setattr(supervisor, "preflight", preflight)
        monkeypatch.setattr(runtime_review, "healthy", health)
        with pytest.raises(ValueError, match="任务"):
            await supervisor.trial(path.with_suffix(".requested"))
        assert path.exists() and (root / rel).read_text() == "old"
        store.db.close()

    asyncio.run(check())


def test_unhealthy_candidate_and_timeout(tmp_path, monkeypatch):
    async def check():
        async def fail(path):
            raise ValueError("调度器异常")

        monkeypatch.setattr(runtime_review, "healthy", fail)
        proc = SimpleNamespace(returncode=1)
        with pytest.raises(ValueError, match="退出"):
            await runtime_review.ready(proc, tmp_path)
        proc.returncode = None
        with pytest.raises(ValueError, match="超时"):
            await runtime_review.ready(proc, tmp_path, timeout=0.01)
        server = canary.Supervisor(None, tmp_path, window=1, interval=0.001)
        server.proc = proc
        with pytest.raises(ValueError, match="连续失败"):
            await server.observe()

    asyncio.run(check())


def test_canary_interrupted_and_error_threshold(tmp_path, monkeypatch):
    root = tmp_path / "project"
    (root / "web").mkdir(parents=True)
    store = Store(tmp_path / "data")
    monkeypatch.setattr(workspace, "BASE", root)
    monkeypatch.setenv("LINGER_PI_PROJECTS", str(root))
    rel = Path("web/style.css")
    (root / rel).write_text("candidate")
    run = SimpleNamespace(store=store, sid=1, root=root)
    path, _ = releases.prepare(run, {rel: ("stable", "candidate")})
    releases.move(path, ".trial")
    server = canary.Supervisor(store, tmp_path, window=1, interval=0.001)
    server.recover()
    assert (root / rel).read_text() == "stable"
    assert path.with_suffix(".restored").exists()
    server.recover()
    assert len(store.rows("SELECT * FROM audit WHERE action LIKE '服务回滚 %'")) == 1

    async def unhealthy(path):
        return dict(server_errors=3)

    monkeypatch.setattr(runtime_review, "healthy", unhealthy)
    server.proc = SimpleNamespace(returncode=None)
    with pytest.raises(RuntimeError, match="累计异常"):
        asyncio.run(server.observe())
    store.db.close()


def test_expression_identity_ignores_generated_examples():
    def recipe(example):
        return "transform-v1 " + json.dumps(
            dict(expression="line.upper()", examples=[example])
        )

    assert signals.recipe_id(recipe("a")) == signals.recipe_id(recipe("b"))
    assert signals.recipe_id(recipe("a")) != signals.recipe_id(
        recipe("b").replace("upper", "lower")
    )
