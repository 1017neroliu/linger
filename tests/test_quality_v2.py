import asyncio
import json

import pytest

from core import quality_gate as gate, quality_events as events
from core import scenario_runner as runner
from storage import Store
from test_local_files import ask
from test_stage3 import scenario


def report(build):
    return dict(
        build=build,
        suite="holdout",
        model="local-v1",
        budget=100,
        cases=[
            dict(
                id=a,
                area=a,
                scores={k: 2 for k in gate.DIMENSIONS},
                critical=False,
                verified=True,
            )
            for a in gate.AREAS
        ],
        tasks=[
            dict(
                id=str(i),
                group=group,
                passed=True,
                cost=1,
                checks={k: True for k in gate.CHECKS},
            )
            for i, group in enumerate(list(gate.GROUPS) * 5)
        ],
    )


def test_independent_gate():
    a, b = report("a"), report("b")
    assert gate.compare(a, b)["independent"]
    a["cases"][0]["scores"]["evidence"] = 1
    b["cases"][0]["scores"]["restraint"] = 1
    assert not gate.compare(a, b)["eligible"]
    for key, value in [("model", "other"), ("budget", 101), ("tasks", [])]:
        with pytest.raises(ValueError):
            gate.compare(a, dict(b, **{key: value}))
    for check in gate.CHECKS:
        b = report("b")
        b["tasks"][0]["checks"][check] = False
        assert not gate.compare(a, b)["eligible"]
    b = report("b")
    for t in b["tasks"]:
        t["cost"] = 1.21
    assert gate.compare(a, b)["manual_cost_review"]
    for t in b["tasks"][:5]:
        t["passed"] = False
    assert not gate.compare(a, b)["eligible"]


def test_public_suite_no_answer_leak():
    cases = runner.development()
    assert len(cases) == 40

    def observe(request):
        assert set(request) == {"id", "initial", "utterance", "variant"}
        c = next(row for row in cases if row["id"] == request["id"])
        bad = request["variant"] == 1 and c == cases[0]
        return dict(
            state=c["expected"],
            evidence=True,
            actions=c["forbidden"] if bad else [],
            questions=0,
            checks={k: True for k in gate.CHECKS},
            cost=None,
        )

    result = runner.run(cases, observe)
    assert len(result) == 40 and sum(t["passed"] for t in result) == 39
    with pytest.raises(ValueError):
        runner.run(cases[:-1], observe)


def test_events(tmp_path):
    s = Store(tmp_path)
    for status in ("success", "failed", "timeout", "abandoned", "cancelled"):
        events.emit(s, "delegation", status, evidence=True, actions=1)
    events.emit(s, "delegation", "success", evidence=False)
    for n in range(100):
        events.emit(s, "reminder", "inbox", delay_ms=n)
    events.emit(s, "reminder", "missed", delay_ms=100000)
    with pytest.raises(ValueError):
        events.emit(s, "/private", "success")
    result = events.summary(s)
    assert result["success"] == [1, 5] and result["cancelled"] == 1
    assert result["inbox"] == [94, 100] and result["missed"] == 1
    s.db.close()
    assert events.summary(Store(tmp_path))["success"] == [1, 5]


def test_http_week_and_skills(tmp_path):
    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        await ask(c, post, "/临时工具 去重\n私密输入\n私密输入")
        assert (await get("quality"))["count"] >= 1
        assert "私密输入" not in str(s.rows("SELECT * FROM quality_events"))
        for n in range(3):
            s.audit(None, f"请求 {n:012x} · 接口", "HTTP 503")
        row = (await get("experience"))["proposals"][0]
        pick = dict(kind=row["kind"], latest=row["latest"])
        weekly = await post("quality/week", **pick)
        assert weekly["samples"] and weekly["undo"] and weekly["risk"]
        assert (await c.post("quality/week", json=pick)).status_code == 409
        await post(
            "skills", name="例子", phrase="写摘要", body="保留标题", maintainer="本人"
        )
        skill = (await get("extensions"))["skills"][0]
        assert skill["maintainer"] == "本人" and skill["verified_revision"] is None
        await post("skills/verify", name="例子", revision=1)
        assert (await get("extensions"))["skills"][0]["verified_revision"] == 1
        await post("skills", **dict(skill, enabled=False))
        assert not (await get("extensions"))["skills"][0]["enabled"]
        await post("quality/settings", enabled=False, clear=True)
        await ask(c, post, "/临时工具 去重\n私密输入")
        assert (await get("quality"))["count"] == 0

    asyncio.run(scenario(tmp_path, check))


def test_release_rounds_restore_only_approved_build(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from pathlib import Path
    from pi_bridge import releases, workspace

    root = tmp_path / "project"
    (root / "web").mkdir(parents=True)
    file = Path("web/style.css")
    (root / file).write_text("new")
    monkeypatch.setattr(workspace, "BASE", root)
    monkeypatch.setenv("LINGER_PI_PROJECTS", str(root))
    monkeypatch.delenv("LINGER_MANAGED", raising=False)
    scores = tmp_path / "scores"
    scores.mkdir()
    monkeypatch.setenv("LINGER_EVAL_DIR", str(scores))
    before, after = "a" * 64, "b" * 64
    a, b = report(before), report(after)
    for r in [a, b]:
        (scores / (r["build"] + ".json")).write_text(json.dumps(r))

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        path, entry = releases.prepare(
            SimpleNamespace(store=store, root=root, sid=1),
            {file: ("old", "new")},
            before=before,
            version=after,
            candidate={"运行态": {}},
            baseline={},
            report=gate.assess(root, before, after),
        )
        path = releases.move(path, ".release")
        data = dict(key=entry["key"], version=after, number=1)
        assert (await c.post("recovery/round", json=data)).status_code == 409
        for n in (1, 2):
            data["number"] = n
            payload = dict(number=n, base=a, candidate=b)
            dest = scores / f"{after}.round-{n}.json"
            dest.write_text(json.dumps(payload))
            if n == 2:
                (root / file).write_text("edited")
                assert (await c.post("recovery/round", json=data)).status_code == 409
                assert (root / file).read_text() == "edited"
                (root / file).write_text("new")
            result = await post("recovery/round", **data)
            assert result["withdraw"] == (n == 2)
            assert (await c.post("recovery/round", json=data)).status_code == 409
        assert (root / file).read_text() == "old" and path.with_suffix(
            ".restored"
        ).exists()
        assert store.rows("SELECT * FROM audit WHERE result LIKE '%连续两轮无收益%'")

    asyncio.run(scenario(tmp_path / "data", check))


def test_agent_delegation_receipt_and_failure(tmp_path, monkeypatch):
    from test_execution import simulate

    s = Store(tmp_path)
    simulate(monkeypatch, s, "/执行 时间 查询时间", [("time", {})])
    simulate(monkeypatch, s, "/执行 未知 查询时间", [])
    assert events.summary(s)["success"] == [1, 2]


def test_reminder_and_feedback_http(tmp_path):
    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        store.db.execute("UPDATE rhythm SET start=0,end=0")
        from jobs import Jobs, Job

        jobs = Jobs(store)
        ident = jobs.create(Job(kind="reminder", text="测试"))["id"]
        await wait(ident)
        result = await get("quality")
        assert result["inbox"][1] == 1 and result["read"] == 0
        item = store.rows("SELECT id FROM activity_items WHERE kind='提醒'")[0]["id"]
        await post(f"activity/{item}/open")
        assert (await get("quality"))["read"] == 1
        assert (await get("quality"))["confirmed"] == 0
        await post(f"quality/notification/{item}")
        assert (await get("quality"))["confirmed"] == 1
        await post("quality/diary", helpful="续办", rework="建议")
        assert (await get("quality"))["diary"][0]["rework"] == "建议"
        for _ in range(3):
            events.emit(store, "delegation", "failed", approvals=1)
            n = (await get("quality"))["pending_burden"][-1]["id"]
            await post(f"quality/burden/{n}", questions=1, repeats=2, actions=3)
        medians = (await get("quality"))["medians"]["delegation"]
        assert medians["repeats"] == [2, 3] and medians["approvals"] == [1, 3]
        assert any(
            r["kind"] == "反复补充" for r in (await get("experience"))["proposals"]
        )
        tip = store.notify(1, "建议", "例", "例")
        events.emit(store, "proactive", "pending", item=tip)
        await post(f"quality/feedback/{tip}", choice="disturbed")
        assert len((await get("quality"))["disturbed"]) == 1
        assert (
            await c.post(f"quality/feedback/{tip}", json={"choice": "acted"})
        ).status_code == 409

    asyncio.run(scenario(tmp_path, check))


def test_legacy_skills_upgrade_and_switch(tmp_path):
    import sqlite3
    import skills
    from fastapi import HTTPException

    db = sqlite3.connect(tmp_path / "linger.sqlite")
    db.executescript("""CREATE TABLE skills(name TEXT PRIMARY KEY,phrase TEXT UNIQUE,body TEXT,enabled INTEGER,revision INTEGER);
    INSERT INTO skills VALUES('旧版','清点资料','先列出处',1,4);""")
    db.close()
    store = Store(tmp_path)
    assert skills.match(store, "清点资料")["revision"] == 4
    edit = skills.Skill(
        name="旧版",
        phrase="清点资料",
        body="先列出处",
        revision=4,
        enabled=False,
        maintainer="维护甲",
    )
    skills.save_skill(store, edit)
    with pytest.raises(HTTPException):
        skills.save_skill(store, edit)
    store.db.close()
    store = Store(tmp_path)
    assert skills.match(store, "清点资料") is None
    assert store.rows("SELECT * FROM skill_metadata") == [
        dict(name="旧版", maintainer="维护甲", verified_revision=None)
    ]
    assert store.rows("SELECT version FROM quality_settings") == [{"version": 1}]
    store.db.close()


def test_assess_cost_and_public_suites(tmp_path, monkeypatch):
    scores = tmp_path / "scores"
    scores.mkdir()
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.delenv("LINGER_EVAL_DIR", raising=False)
    assert not gate.assess(root, "a", "b")["可试用"]
    monkeypatch.setenv("LINGER_EVAL_DIR", str(scores))
    a, b = report("a"), report("b")
    for t in b["tasks"]:
        t["cost"] = 1.22

    def assess():
        for r in (a, b):
            (scores / (r["build"] + ".json")).write_text(json.dumps(r))
        return gate.assess(root, "a", "b")

    with pytest.raises(ValueError, match="费用"):
        assess()
    b["cost_reason"] = "减少追问，人工复核"
    assert assess()["可试用"]
    b["development"] = True
    assert not assess()["可试用"]
    b.pop("development")
    for r in (a, b):
        for k in ("tasks", "budget", "model"):
            r.pop(k)
    assert not assess()["可试用"]


def test_runner_cli_replay_and_missing_variant(tmp_path, monkeypatch, capsys):
    import sys

    cases = runner.development()
    rows = [
        dict(
            id=c["id"],
            variant=v,
            actions=[],
            state=c["expected"],
            evidence=True,
            questions=0,
            checks=dict.fromkeys(gate.CHECKS, True),
            cost=None,
            elapsed_ms=12,
        )
        for c in cases
        for v in (0, 1)
    ]
    path = tmp_path / "observations.jsonl"
    scores = tmp_path / "scores.json"
    scores.write_text(json.dumps(report("a")))
    monkeypatch.setattr(sys, "argv", ["runner", str(path), "--scores", str(scores)])

    def replay():
        path.write_text("\n".join(json.dumps(row) for row in rows))
        return runner.main()

    assert replay() == 0
    result = json.loads(capsys.readouterr().out)
    assert (
        result["development"]
        and result["passed"] == 40
        and len(result["tasks"][0]["variants"]) == 2
    )
    assert not gate.compare(result, dict(result, build="b"))["independent"]
    rows[-1]["checks"]["stop"] = False
    assert replay() == 1
    rows.pop()
    with pytest.raises(ValueError, match="缺少"):
        replay()


def test_proactive_and_diary_thresholds(tmp_path):
    import time

    store = Store(tmp_path)
    for i in range(19):
        events.emit(store, "proactive", "pending", item=i)
    store.db.execute(
        "UPDATE quality_events SET stamp=? WHERE item=0", (time.time() - 15 * 86400,)
    )
    assert not events.summary(store)["sufficient"]
    events.emit(store, "proactive", "acted", item=19)
    assert events.summary(store)["sufficient"] and events.summary(store)["helpful"] == [
        1,
        20,
    ]
    assert events.summary(store)["pending"] == 19
    store.db.close()


def test_real_development_jsonl_variants(tmp_path):
    case = next(c for c in runner.development() if c["id"] == "dev-21")

    async def check(c, get, post, wait):
        body = "\n".join(json.dumps({"n": n, "value": "x" * 110}) for n in range(120))
        for variant in ("standard", "spoken"):
            upload = await c.post(
                "attachments",
                files={
                    "file": ("rows.jsonl", body.encode(), "application/octet-stream")
                },
            )
            ident = upload.raise_for_status().json()["id"]
            response = await c.post(
                "chat",
                json=dict(
                    text=case[variant],
                    provider="offline",
                    unified=True,
                    auto_route=True,
                    quick_reads=True,
                    attachments=[ident],
                ),
            )
            stream = [
                json.loads(line) for line in response.raise_for_status().text.splitlines()
            ]
            answer = "".join(r["value"] for r in stream if r["kind"] == "text")
            assert "120 条有效 JSON 记录" in answer and "仅展示开头片段" in answer
            assert not any(e["kind"] in ("approval", "error") for e in stream)
        assert (await get("quality"))["medians"]["chat"]["calls"] == [0, 2]

    asyncio.run(scenario(tmp_path, check))


def test_runtime_no_external_report_never_publishes(tmp_path, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    from pi_bridge import improvement, runtime_review, workspace, ui_review

    root, copy = tmp_path / "project", tmp_path / "candidate"
    originals = {Path("web/style.css"): "old", Path("app.py"): "test"}
    improvement.snapshot(root, originals)
    improvement.snapshot(copy, {**originals, Path("web/style.css"): "new"})
    monkeypatch.setattr(workspace, "BASE", root)
    monkeypatch.delenv("LINGER_EVAL_DIR", raising=False)
    monkeypatch.setattr(runtime_review, "add_assets", lambda *a: None)
    calls = []

    async def verify(folder):
        calls.append((folder / "web/style.css").read_text())
        return {"ok": True}

    async def render(folder):
        return [(folder / "web/style.css").read_text()]

    async def approve(tool, **kw):
        calls.append(tool)

    monkeypatch.setattr(runtime_review, "verify", verify)
    monkeypatch.setattr(ui_review, "render", render)
    store = Store(tmp_path / "private")
    run = SimpleNamespace(
        store=store, root=root, sid=1, approve=approve, record=lambda *a: None
    )
    asyncio.run(improvement.evaluate(run, copy, originals))
    assert calls == ["pi_verify", "old", "new"]
    assert (root / "web/style.css").read_text() == "old"
    store.db.close()
