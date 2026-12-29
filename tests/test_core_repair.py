import asyncio
import pytest
import agent
from core import session_root
from pi_bridge import paths
from test_stage3 import scenario
from storage import Store
from jobs import Jobs
from identity import read_profile


@pytest.mark.parametrize(
    "text",
    [
        "文件/终端/联网搜索",
        "分析 A/B 测试",
        "请检查文件/目录/权限",
        "文件/终端/联网搜索有哪些工具",
        "API/SDK",
        "解释 /api/chat",
        "查看 https://example.com/abc",
    ],
)
def test_text(text):
    assert paths.parse(text) is None


async def send(s, text, accept=True, sid=1):
    r = agent.Run(s, sid, Jobs(s))
    r.unified = True
    s.add(sid, "user", text)
    task = asyncio.create_task(r.start("offline", text))
    cards = []
    while (e := await asyncio.wait_for(r.queue.get(), 3)) is not None:
        if e["kind"] == "approval":
            cards.append(e["value"]["tool"])
            r.pending[e["value"]["token"]].set_result(accept)
    await task
    return r.answer, cards


def test_profile(tmp_path):
    async def check(c, get, post, wait):
        s = Store(tmp_path)
        s.db.execute("INSERT INTO sessions VALUES(1,'A')")
        await post("profile", address="liu")
        before = (await get("profile"))["profile"]
        await send(s, "以后叫我 Boss", False)
        assert read_profile(s).address == "liu"
        result, cards = await send(s, "以后叫我 Boss")
        assert "Boss" in result and cards == ["address"]
        assert (await get("profile"))["profile"]["address"] == "Boss"
        assert "Boss" in (await post("recall", query="Boss"))[0]["text"]
        assert "Boss" in (await send(s, "你应该怎么称呼我？", sid=2))[0]
        assert (await c.post("profile", json=before)).status_code == 409
        await send(s, "撤销称呼修改")
        assert read_profile(s).address == "liu"
        s.db.close()

    asyncio.run(scenario(tmp_path, check))


def test_root(tmp_path):
    s = Store(tmp_path / "data")
    root = tmp_path / "proj"
    root.mkdir()
    (root / "note.md").write_text("hello")
    s.db.execute("INSERT INTO sessions VALUES(1,'A')")

    async def check():
        await send(s, f"/目录 {root}")
        assert session_root.grant(s, 2) is None
        model_run = agent.Run(s, 1, Jobs(s))
        model_run.unified = True
        model_run.provider = "ollama"
        pending = asyncio.create_task(
            model_run.tool("shell", {"command": "grep hello"})
        )
        while (event := await asyncio.wait_for(model_run.queue.get(), 2))[
            "kind"
        ] != "approval":
            pass
        assert event["value"]["tool"] == "path_check"
        model_run.pending[event["value"]["token"]].set_result(True)
        while (event := await asyncio.wait_for(model_run.queue.get(), 2))[
            "kind"
        ] != "approval":
            pass
        assert event["value"]["tool"] == "share_result"
        model_run.pending[event["value"]["token"]].set_result(True)
        assert "note.md" in await pending
        for q, word in [
            ("/命令 ls", "note.md"),
            ("/命令 grep hello", "note.md"),
            ("/命令 pwd", str(root)),
            ("/读取 note.md", "hello"),
            ("/命令 date", "T"),
        ]:
            answer, cards = await send(s, q)
            assert word in answer and cards == (
                [] if q in ("/命令 pwd", "/命令 date") else ["path_check"]
            ), (q, answer, cards)
        await send(s, "/写入 test.md ok", False)
        assert not (root / "test.md").exists()
        await send(s, "/写入 test.md ok")
        assert (root / "test.md").read_text() == "ok"
        with pytest.raises(ValueError, match="超出授权"):
            session_root.readonly(root, {}, "ls ..")

    asyncio.run(check())
    s.db.close()


def test_candidates_and_retry(tmp_path, monkeypatch):
    from core import model_roles
    from memory import candidates
    import json

    calls = []

    async def model(*args, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("测试故障")
        yield (
            "text",
            json.dumps(
                dict(
                    kind="偏好",
                    summary="写作偏好",
                    subject="报告",
                    attribute="格式",
                    scope="写作",
                )
            ),
        )

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        await post(
            "model-roles",
            main="session",
            mem="ollama",
            embed="auto",
            auto_extract=True,
            revision=model_roles.settings(s)["revision"],
        )
        for text in ["我正在研究报告排版", "我正在处理家人情绪健康"]:
            mid = s.add(1, "user", text)
            candidates.enqueue(s, mid, 1, text)
        assert len(s.rows("SELECT * FROM memory_candidates")) == 1
        await candidates.tick(s)
        s.db.execute("UPDATE memory_candidates SET after=0")
        await candidates.tick(s)
        (item,) = await get("memory/candidates")
        assert not await get("facts")
        await post("memory/candidates/1/reject")
        assert not await get("memory/candidates")
        assert (
            await c.post(
                "facts",
                json=dict(
                    candidate=1,
                    source=item["source"],
                    subject="报告",
                    attribute="格式",
                    scope="写作",
                    start="2026-12-22",
                ),
            )
        ).status_code == 409

    asyncio.run(scenario(tmp_path, check))


def test_priority_and_privacy(tmp_path):
    import discovery
    import json
    from datetime import date, timedelta

    s = Store(tmp_path)
    discovery.init(s)

    def create(topic, days):
        proof = []
        for n in days:
            t = "我正在研究" + topic
            mid = s.add(1, "user", t)
            s.db.execute(
                "UPDATE message_time SET created=? WHERE id=?",
                ((date.today() - timedelta(days=n)).isoformat(), mid),
            )
            proof.append(dict(mid=mid, sid=1, quote=t, source="来源"))
        if not days:
            proof.append(dict(manual=True, quote=topic, source="手动关注"))
        s.db.execute(
            "INSERT INTO discovery_interests(topic,kind,score,evidence,status,last_seen) VALUES(?,'domain',3,?,'active',?)",
            (topic, json.dumps(proof), date.today().isoformat()),
        )

    create("上海 AI", [])
    create("过时话题", [8])
    create("家人健康", [0, 1])
    create("Agent 记忆", [0, 1, 2])
    create("测试工具", [0])
    assert [r["topic"] for r in discovery.active_interests(s)] == [
        "Agent 记忆",
        "测试工具",
    ]
    s.db.close()


def test_isolated_tasks(tmp_path, monkeypatch):
    from core import task_runtime

    assert (
        task_runtime.temporary("临时工具按行去重\n甲\n甲\n乙")
        == "共 3 行，去重后 2 行\n甲\n乙"
    )
    assert task_runtime.decide("不要联网搜索")[0] == "直接回答"
    s = Store(tmp_path)
    s.add(1, "user", "个人历史")
    text = "并行分析两种日程方案"
    s.add(1, "user", text)
    run = agent.Run(s, 1, Jobs(s))
    run.unified = True
    calls = []

    async def fake(store, provider, messages, allow, **kwargs):
        assert not allow
        calls.append(messages)
        if kwargs:
            assert len(messages) == 2 and "个人历史" not in str(messages)
            assert kwargs["max_tokens"] == 384
            yield "text", "未审阅材料"
        else:
            assert "未审阅材料" in str(messages)
            yield "text", "审阅后回答"

    monkeypatch.setattr(agent, "model", fake)
    asyncio.run(run.start("ollama", text))
    assert len(calls) == 3 and run.answer == "审阅后回答"
    assert not s.rows("SELECT * FROM messages WHERE content='未审阅材料'")
    s.db.close()


def test_style_preview_and_rollback(tmp_path, monkeypatch):
    from pi_bridge import improvement, workspace, ui_review, PiRun
    from pathlib import Path

    original = {
        f: (workspace.BASE / f).read_text()
        for f in ui_review.FILES | {Path("web/index.html")}
    }
    base = tmp_path / "base"
    temp = tmp_path / "copy"
    rel = Path("web/style.css")
    for folder in (base, temp):
        (folder / "web").mkdir(parents=True)
        for f, value in original.items():
            (folder / f).write_text(value)
    candidate = original[rel] + "\nbody,main {background: #9c1234 !important;}\n"
    (temp / rel).write_text(candidate)
    monkeypatch.setattr(workspace, "BASE", base)
    s = Store(tmp_path / "data")
    run = PiRun(s, 1, base, "c" * 32)
    seen = []

    async def approve(tool, **kw):
        seen.append(tool)
        if tool == "pi_edit":
            assert (
                len(kw["界面预览"]) == 16 and (base / rel).read_text() == original[rel]
            )

    monkeypatch.setattr(run, "approve", approve)
    asyncio.run(improvement.evaluate(run, temp, original))
    assert seen == ["pi_verify", "pi_edit"] and (base / rel).read_text() == candidate

    async def fail():
        raise ValueError("故障")

    with pytest.raises(ValueError, match="故障"):
        asyncio.run(ui_review.publish(run, rel, candidate, candidate + "\n", fail))
    assert (base / rel).read_text() == candidate
    s.db.close()


def test_quality_gate():
    from quality_gate import AREAS, DIMENSIONS, compare

    def report(build, score):
        return dict(
            suite="dummy",
            build=build,
            cases=[
                dict(
                    id=str(i),
                    area=area,
                    verified=True,
                    critical=False,
                    scores={k: score for k in DIMENSIONS},
                )
                for i, area in enumerate(sorted(AREAS))
            ],
        )

    a, b = report("before", 2), report("after", 2)
    assert compare(a, b)["eligible"]
    b["cases"][0]["scores"]["evidence"] = 1
    assert not compare(a, b)["eligible"]
    b["cases"][0]["critical"] = True
    with pytest.raises(ValueError):
        compare(a, b)


def test_explicit_search_cancel(tmp_path, monkeypatch):
    from core.task_runtime import perform

    s = Store(tmp_path)
    run = agent.Run(s, 1, Jobs(s))

    def invalid(*args):
        raise AssertionError("拒绝后不应联网")

    monkeypatch.setattr(agent, "execute", invalid)

    async def check():
        task = asyncio.create_task(perform(run, "请搜索最新开源数据库进展"))
        while (e := await run.queue.get())["kind"] != "approval":
            pass
        run.pending[e["value"]["token"]].set_result(False)
        with pytest.raises(agent.Declined):
            await task

    asyncio.run(check())
    s.db.close()
