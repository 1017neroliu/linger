"""隔离目录验证可信授权、检索、连续选择和模型分享。"""

import asyncio
import json
import os
import time
import zipfile

import pytest
import agent
from core import local_files as files
from storage import Store
from test_stage3 import scenario


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "Downloads"
    root.mkdir()
    (root / "甲 报告.md").write_text("# 第一版\n预算 100\n")
    (root / "乙.md").write_text("# 第二版\n预算 200\n")
    (root / "子目录").mkdir()
    (root / "子目录" / "第三份.txt").write_text("已复核")
    (root / ".hidden.txt").write_text("隐藏")
    (root / "secret.txt").write_text("凭据")
    (root / "linked.md").symlink_to(root / "乙.md")
    (root / "archive").symlink_to(tmp_path)
    (root / "未选.txt").write_text("不在分享范围")
    return root


async def trust(c, url, **params):
    return (await c.post(url, json=params)).raise_for_status().json()


async def ask(c, post, text, sid=0, provider="offline", approvals=(), before=None):
    task = asyncio.create_task(
        c.post(
            "chat",
            json=dict(
                text=text, sid=sid, unified=True, auto_route=True, provider=provider
            ),
        )
    )
    approved = set()
    for _ in range(400):
        if task.done():
            break
        for run in list(c._transport.app.state.active_chats.values()):
            for token in list(run.pending):
                if token in approved:
                    continue
                if before and len(approved) == len(approvals) - 1:
                    before()
                assert len(approved) < len(approvals), text
                await post("decision", token=token, accept=approvals[len(approved)])
                approved.add(token)
        await asyncio.sleep(0.01)
    res = await asyncio.wait_for(task, 2)
    res.raise_for_status()
    events = [json.loads(line) for line in res.text.splitlines()]
    assert len(approved) == len(approvals), events
    return (
        events[0]["value"],
        "".join(e["value"] for e in events if e["kind"] in ("text", "error", "notice")),
        events,
    )


def test_search_read_and_revoke(folder, tmp_path):
    async def check(c, get, post, wait):
        assert not await get("local-files/roots")
        roots = await trust(c, "local-files/roots/add", path="~/Downloads", minutes=30)
        assert roots[0]["active"] and roots[0]["expires"] > time.time()
        sid, tree, events = await ask(
            c, post, "看看下载目录的目录结构", approvals=[True]
        )
        assert (
            "子目录/第三份.txt" in tree
            and "hidden" not in tree
            and "linked" not in tree
            and "secret" not in tree
        )
        assert any(e["kind"] == "file_choices" for e in events)
        _, result, _ = await ask(c, post, "/找文件 *.md", sid, approvals=[True])
        assert "乙.md" in result and "第三份" not in result
        _, result, _ = await ask(c, post, "对比前两个", sid, approvals=[True])
        assert "```diff" in result and "预算 100" in result and "预算 200" in result
        _, result, _ = await ask(c, post, "分析刚才的文件", sid, approvals=[True])
        assert "第一版" in result and "第二版" in result
        _, result, _ = await ask(
            c, post, "在下载目录里搜索文件名包含报告的文件", sid, approvals=[True]
        )
        assert "甲 报告.md" in result and "乙.md" not in result
        _, result, _ = await ask(c, post, "读取第1个", sid, approvals=[True])
        assert "预算 100" in result
        _, result, _ = await ask(c, post, "/搜内容 已复核", sid, approvals=[True])
        assert "第三份.txt" in result and "第 1 行" in result
        assert (
            "已复核" in (await ask(c, post, "读取第三份.txt", sid, approvals=[True]))[1]
        )
        assert (
            "第一版"
            in (
                await ask(
                    c, post, "/读取 「~/Downloads/甲 报告.md」", sid, approvals=[True]
                )
            )[1]
        )
        assert not await post("recall", query="已复核")
        assert not await trust(c, "local-files/roots/remove", path=str(folder))
        _, result, _ = await ask(
            c, post, "/读取 「~/Downloads/甲 报告.md」", sid, approvals=[False]
        )
        assert "第一版" not in result
        # 撤销后旧编号不再解析到原文件，即便开启快速只读也要重新列目录。
        for text in ("/分析 1", "读取第1个"):
            response = await c.post(
                "chat",
                json=dict(
                    text=text,
                    sid=sid,
                    unified=True,
                    auto_route=True,
                    provider="offline",
                    quick_reads=True,
                ),
            )
            assert response.status_code == 400
            assert "没有有效的文件列表" in response.json()["detail"]

    asyncio.run(scenario(tmp_path / "private", check))


def test_analysis_shares_selected_only(folder, tmp_path, monkeypatch):
    calls = []

    async def model(store, provider, messages, allow):
        assert not allow and len(messages) == 2
        calls.append(messages[-1]["content"])
        yield "text", "两版预算相差 100。"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        await trust(c, "local-files/roots/add", path=str(folder), minutes=0)
        sid, _, _ = await ask(c, post, "/文件列表 ~/Downloads", approvals=[True])
        _, result, events = await ask(
            c,
            post,
            "/分析 「~/Downloads/甲 报告.md」 「~/Downloads/乙.md」",
            sid,
            "openai",
            [True, True],
        )
        assert (
            "相差 100" in result
            and "预算 100" in calls[0]
            and "预算 200" in calls[0]
            and "不在分享范围" not in calls[0]
        )
        assert [e["value"]["tool"] for e in events if e["kind"] == "approval"] == [
            "path_check",
            "share_result",
        ]
        assert calls[0] == next(
            e["value"]["args"]["发送内容"]
            for e in events
            if e["kind"] == "approval" and e["value"]["tool"] == "share_result"
        )
        await ask(c, post, "继续分析刚才的文件", sid, "openai", [True, False])
        assert len(calls) == 1
        _, result, _ = await ask(
            c,
            post,
            "分析刚才的文件",
            sid,
            "openai",
            [True, True],
            lambda: (folder / "乙.md").write_text("文件内容改变"),
        )
        assert "变化" in result and len(calls) == 1
        assert (
            "变化"
            in (
                await ask(
                    c,
                    post,
                    "分析刚才的文件",
                    sid,
                    "openai",
                    [True, True],
                    lambda: files.atomic(
                        tmp_path / "private" / "trusted-directories.json", "{}"
                    ),
                )
            )[1]
        )
        assert len(calls) == 1

    asyncio.run(scenario(tmp_path / "private", check))


def test_trust_boundaries_and_expiry(folder, tmp_path):
    async def check(c, get, post, wait):
        for target in (
            "/",
            str(tmp_path),
            str(tmp_path / "private"),
            str(folder / "archive"),
            str(folder / "乙.md"),
        ):
            assert (
                await c.post("local-files/roots/add", json={"path": target})
            ).status_code == 400
        await trust(c, "local-files/roots/add", path=str(folder), minutes=0)
        s = Store(tmp_path / "private")
        assert files.trusted(s, folder / "乙.md") and not files.trusted(
            s, tmp_path / "Downloads2"
        )
        folder.rename(tmp_path / "old")
        folder.mkdir()
        assert not files.trusted(s, folder)
        await trust(c, "local-files/roots/add", path=str(folder))
        config = s.root / "trusted-directories.json"
        rows = json.loads(config.read_text())
        rows[str(folder)]["expires"] = 1
        config.write_text(json.dumps(rows))
        assert not files.trusted(s, folder)
        s.db.close()

    asyncio.run(scenario(tmp_path / "private", check))


def test_time_filter_and_analysis(folder, tmp_path):
    path = folder / "旧表.xlsx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "xl/worksheets/sheet1.xml", "<sheet><row><c><v>123</v></c></row></sheet>"
        )
    stamp = time.time() - 86400
    os.utime(path, (stamp, stamp))

    async def check(c, get, post, wait):
        await trust(c, "local-files/roots/add", path=str(folder))
        sid, result, _ = await ask(
            c,
            post,
            "帮我找到下载目录里昨天下载的 Excel，分析里面的数据，生成一份总结报告。",
            approvals=[True, True],
        )
        assert "123" in result and "旧表.xlsx" in result
        s = c._transport.app.state.discovery.store
        assert files.parse(s, sid, "今天的工作报告怎么写") is None
        assert files.parse(s, sid, "搜索文件 *.md").query == "*.md"
        assert (
            files.parse(s, sid, "帮我在 ~/Downloads 找所有的 Excel 文件").query
            == "*.xlsx"
        )
        assert files.parse(s, sid, "读一下第一个文件").targets == (path,)
        with pytest.raises(ValueError):
            files.parse(s, sid, "/批量读取 任意")
        with pytest.raises(ValueError):
            files.parse(s, sid, "读取第77个")
        with pytest.raises(ValueError):
            files.parse(s, 999, "/分析 1")
        with pytest.raises(ValueError):
            files.parse(s, sid, "/分析 ../outside.md")

    asyncio.run(scenario(tmp_path / "private", check))
