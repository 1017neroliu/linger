"""阶段一。临时目录内验证授权、审批和偏好状态。"""

import asyncio

import pytest

from agent import Declined
from core import experience, local_files, session_root
from pi_bridge import PiRun, paths, workspace
from storage import Store
from test_local_files import ask, trust
from test_stage3 import scenario


def test_preference_views_and_conflict(tmp_path):
    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        command = "以后技术分析先给结论"
        sid, _, _ = await ask(c, post, command, approvals=[True])
        active = (await get("profile"))["preferences"]
        assert active == experience.rules(store, "技术分析")
        assert active[0]["rule"] == "先给结论"
        rule = (await get("experience"))["saved"][0]
        assert rule["revision"] == 1 and rule["source"].startswith("m")
        assert "无需重复" in (await ask(c, post, command, sid))[1]
        await post("experience", **dict(rule, enabled=False))
        assert not (await get("profile"))["preferences"]
        assert not experience.rules(store, "技术分析")
        assert "暂无" in (await ask(c, post, "查看偏好列表", sid))[1]

        def change():
            store.db.execute(
                "UPDATE preferences SET revision=revision+1,rule=?", ("设置页修改",)
            )

        _, reply, _ = await ask(c, post, command, sid, approvals=[True], before=change)
        assert "变化" in reply and not (await get("profile"))["preferences"]
        assert (await c.post("experience", json=rule)).status_code == 409
        await ask(c, post, command, sid, approvals=[True])
        assert "先给结论" in (await ask(c, post, "查看偏好列表", sid))[1]
        store.db.execute(
            "INSERT OR REPLACE INTO session_flags(sid,archived) VALUES(?,1)", (sid,)
        )
        assert not (await get("profile"))["preferences"]
        assert not experience.rules(store, "技术分析")

    asyncio.run(scenario(tmp_path, check))


def test_revoke_and_rebind(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "note.md").write_text("本地记录")

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        await trust(c, "local-files/roots/add", path=str(project))
        sid, _, _ = await ask(c, post, "/目录 " + str(project), approvals=[True])
        assert (
            "本地记录"
            in (await ask(c, post, "/读取 note.md", sid, approvals=[True]))[1]
        )
        await ask(c, post, "/文件列表", sid, approvals=[True])
        assert sid in store.file_context
        await trust(c, "local-files/roots/remove", path=str(project))
        assert not session_root.grant(store, sid) and sid not in store.file_context
        assert "重新授权" in (await ask(c, post, "/命令 ls", sid))[1]
        await ask(c, post, "/目录 " + str(project), sid, approvals=[True])
        await ask(c, post, "/文件列表", sid, approvals=[True])
        await ask(c, post, "撤销目录授权", sid, approvals=[False])
        assert session_root.grant(store, sid)
        await ask(c, post, "撤销目录授权", sid, approvals=[True])
        assert not session_root.grant(store, sid) and sid not in store.file_context
        assert not session_root.scoped(store, sid)

    asyncio.run(scenario(tmp_path / "private", check))


def test_expired_root_drops_selection(tmp_path):
    store = Store(tmp_path / "private")
    root = tmp_path / "project"
    root.mkdir()
    target = paths.resolve(str(root), store.root)
    local_files.remember(store, 2, target, [])
    session_root.bind(store, 1, target)
    local_files.remember(store, 1, target, [])
    store.session_roots[1] = (target, None, 0)
    assert not local_files.current(store, 1)
    assert local_files.current(store, 2)
    store.db.close()


@pytest.mark.parametrize(
    "case", ["allow", "deny", "conflict", "revoke", "rebind", "mutate"]
)
def test_pi_batch_approval(tmp_path, case):
    store = Store(tmp_path / "private")
    root, temp = tmp_path / "source", tmp_path / "copy"
    root.mkdir()
    temp.mkdir()
    (root / "old.md").write_text("原始")
    originals = workspace.snapshot(root, temp, store.root)
    for name in ["a.md", "b.md", "old.md"]:
        (temp / name).write_text("内容 " + name)
    run = PiRun(store, 1, root, "a" * 32)
    run.path_target = paths.resolve(str(root), store.root)
    session_root.bind(store, 1, run.path_target)
    run.root_grant = session_root.grant(store, 1)
    cards = []

    async def approve(tool, **fields):
        cards.append(tool)
        if tool == "pi_edit":
            assert fields["文件"] == str(root / "old.md")
            assert (root / "old.md").read_text() == "原始"
            return
        assert tool == "pi_create_batch"
        assert "内容 a.md" in fields["新建 a.md"] and "内容 b.md" in fields["新建 b.md"]
        assert "old.md" not in str(fields)
        if case == "deny":
            raise Declined("拒绝")
        if case == "conflict":
            (root / "b.md").write_text("别人创建")
        if case == "revoke":
            session_root.revoke_directory(store, root)
        if case == "rebind":
            session_root.bind(store, 1, run.path_target)
        if case == "mutate":
            (temp / "b.md").write_text("审批后修改")
            (temp / "extra.md").write_text("未展示")

    run.approve = approve
    try:
        if case in ("allow", "mutate"):
            asyncio.run(run.review(temp, originals))
            assert cards == ["pi_create_batch", "pi_edit"]
            assert (root / "b.md").read_text() == "内容 b.md"
            assert (root / "old.md").read_text() == "内容 old.md"
            assert not (root / "extra.md").exists()
        else:
            with pytest.raises(Declined if case == "deny" else ValueError):
                asyncio.run(run.review(temp, originals))
            assert cards == ["pi_create_batch"]
            assert not (root / "a.md").exists()
            assert (root / "old.md").read_text() == "原始"
            if case == "conflict":
                assert (root / "b.md").read_text() == "别人创建"
    finally:
        store.db.close()


@pytest.mark.parametrize("change", [False, True])
def test_workspace_task_scope(tmp_path, monkeypatch, change):
    import agent
    import json

    calls = []

    async def model(store, provider, messages, allow):
        calls.append(messages[-1]["content"])
        if len(calls) <= 2:
            name = ["a.md", "b.md"][len(calls) - 1]
            yield (
                "call",
                dict(
                    id=name,
                    function=dict(name="read", arguments=json.dumps(dict(name=name))),
                ),
            )
        else:
            yield "text", "两份文件已读取"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        for name in ("a.md", "b.md", "other.md"):
            (store.workspace / name).write_text("正文 " + name)

        def modify():
            if change:
                (store.workspace / "b.md").write_text("审批时被替换")

        _, reply, events = await ask(
            c,
            post,
            "/执行 读取 读取「a.md」「b.md」",
            provider="openai",
            approvals=[True, True],
            before=modify,
        )
        check_card, card = [e["value"] for e in events if e["kind"] == "approval"]
        assert check_card["tool"] == "path_check"
        assert card["tool"] == "read" and "other.md" not in str(card)
        assert card["args"]["本次任务的工作区输入"] == {
            "a.md": "正文 a.md",
            "b.md": "正文 b.md",
        }
        if change:
            assert "变化" in reply and len(calls) == 1
        else:
            assert "两份文件已读取" in reply and len(calls) == 3
            assert "正文 a.md" in calls[1] and "正文 b.md" in calls[2]

    asyncio.run(scenario(tmp_path, check))


def test_expired_tool_list(tmp_path, monkeypatch):
    import agent

    seen = []

    async def model(store, provider, messages, allow):
        seen.append({t["function"]["name"] for t in agent.tool_set(allow)})
        yield "text", "授权已过期，无法使用文件读写工具。"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        store = c._transport.app.state.discovery.store
        project = tmp_path / "project"
        project.mkdir()
        sid, _, _ = await ask(c, post, "/目录 " + str(project), approvals=[True])
        session_root.revoke(store, sid)
        _, answer, _ = await ask(c, post, "请帮我整理会议要点", sid, provider="ollama")
        assert seen and not (seen[0] & {"shell", "read", "write"})
        assert "覆盖文本文件" not in answer
        _, overview, _ = await ask(c, post, "/能力", sid)
        assert "shell" not in overview and "核对授权范围" in overview

    asyncio.run(scenario(tmp_path / "private", check))


def test_pi_batch_split_and_partial_receipts(tmp_path, monkeypatch):
    store = Store(tmp_path / "private")
    root, temp = tmp_path / "source", tmp_path / "copy"
    root.mkdir()
    temp.mkdir()
    for i in range(23):
        (temp / f"{i:02}.md").write_text("审阅内容")
    run = PiRun(store, 1, root, "b" * 32)
    sizes = []

    async def approve(tool, **fields):
        sizes.append(sum(k.startswith("新建 ") for k in fields))

    write = workspace.apply

    def fail(root, rel, data, old, new):
        if rel.name == "21.md":
            raise OSError("模拟磁盘写入错误")
        write(root, rel, data, old, new)

    run.approve = approve
    monkeypatch.setattr(workspace, "apply", fail)
    with pytest.raises(ValueError, match="本批已写入 1/3"):
        asyncio.run(run.review(temp, {}))
    assert sizes == [20, 3]
    assert len(list(root.glob("*.md"))) == 21
    assert not (root / "22.md").exists()
    assert store.rows("SELECT result FROM audit WHERE action='Pi 写入 21.md'") == [
        {"result": "写回未确认"}
    ]
    store.db.close()
