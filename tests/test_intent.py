import asyncio
import pytest
from fastapi import HTTPException
import agent
from core import intent
from core.execution import Execution, Trace
from pi_bridge import history, workspace
from storage import Store
from test_stage3 import scenario


def test_local_plan_recognition():
    draft = intent.infer(
        "对比本周.md和上周.md，回顾上次决定，生成风险报告，明早提醒我核查",
        ["本周.md", "上周.md", "周.md"],
    )
    assert draft["files"] == ["本周.md", "上周.md"]
    assert draft["operations"] == ["读取", "回忆", "报告", "提醒"]
    assert intent.infer("读取「a.md」，写到「b.md」", ["a.md", "b.md"])["files"] == [
        "a.md"
    ]
    assert intent.infer("读进度.md，另存为摘要.md", ["进度.md"])["output"] == "摘要.md"
    assert intent.infer("回顾上次的事，不要保存报告，也不用提醒我", [])[
        "operations"
    ] == ["回忆"]
    assert intent.infer("写入a.md，写入b.md", [])["warnings"]


def test_trace_resume_and_scope(tmp_path):
    s = Store(tmp_path)
    goal = "/执行 读取,报告,写入,提醒 读取「a」写入「b」"
    s.add(1, "user", goal)
    plan = Execution(goal)
    t = Trace(s, 1, "original", plan)
    t.begin("read")
    t.update("完成")
    t.begin("artifact")
    t.update("完成", "报告 #1")
    t.finish("未获批准", ["写入", "提醒"])
    result = intent.resume(s, "original")
    assert result["operations"] == ["读取", "写入", "提醒"] and result["receipts"] == [
        "报告 #1"
    ]
    good = "/执行 读取,写入,提醒 读取「a」写入「b」"
    intent.validate_resume(s, "original", 1, good)
    for sid, text in [
        (2, good),
        (1, goal),
        (1, good.replace("「a」", "「c」")),
        (1, good.replace("「b」", "「c」")),
    ]:
        with pytest.raises(HTTPException):
            intent.validate_resume(s, "original", sid, text)
    s.add(1, "user", good)
    t = Trace(s, 1, "second", Execution(good), "original")
    t.begin("write")
    t.update("中断待核")
    t.finish("中断待核", ["提醒"])
    with pytest.raises(HTTPException):
        intent.resume(s, "original")
    assert "写入" not in intent.resume(s, "second")["operations"]
    s.db.close()


def test_project_receipt_boundaries(tmp_path, monkeypatch):
    root = tmp_path / "a"
    root.mkdir()
    other = tmp_path / "b"
    other.mkdir()
    monkeypatch.setenv("LINGER_PI_PROJECTS", f"{root}:{other}")
    s = Store(tmp_path / "data")
    a, b = workspace.projects(s.root)
    for sid, project in enumerate([a, b], 1):
        s.db.execute(
            "INSERT INTO pi_sessions VALUES(?,?,?)", (sid, project, "scope" + str(sid))
        )
        s.add(sid, "user", "提示内容")
        s.add(sid, "assistant", "不能共享的回答")
        s.add(sid, "tool", f"Pi · 已写入 {sid}.py")
    rows = history.recent(s, a)
    assert len(rows) == 1 and "1.py" in str(rows) and "回答" not in str(rows)
    keys = [rows[0]["key"]]
    assert history.selected(s, a, keys)
    with pytest.raises(ValueError):
        history.selected(s, b, keys)
    s.db.execute("INSERT INTO session_flags VALUES(1,0,1)")
    with pytest.raises(ValueError):
        history.selected(s, a, keys)
    s.db.close()


def test_answer_only(tmp_path, monkeypatch):
    async def fake(store, provider, messages, allow):
        assert not allow
        yield "text", "只做分析"

    monkeypatch.setattr(agent, "model", fake)

    async def check(c, get, post, wait):
        result = await c.post(
            "chat",
            json=dict(
                text="以后请先回顾上次的事，保存报告",
                provider="ollama",
                answer_only=True,
            ),
        )
        assert "只做分析" in result.text and "approval" not in result.text
        assert (
            await c.post(
                "chat",
                json=dict(
                    text="/执行 时间 查询时间", provider="ollama", answer_only=True
                ),
            )
        ).status_code == 400

    asyncio.run(scenario(tmp_path, check))
