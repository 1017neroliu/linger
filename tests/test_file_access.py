"""确认前没有目标探测，知识问答不带文件工具，授权不能从上一轮继承。"""

import asyncio
import json
from pathlib import Path

import agent
from core import file_access
from pi_bridge import paths
from test_stage3 import scenario


def test_confirmation_before_io(tmp_path, monkeypatch):
    root = tmp_path / "notes"
    root.mkdir()
    item = root / "observation.txt"
    item.write_text("原始正文")
    calls = []
    probes = []
    stat = Path.stat

    def observe(path, *args, **kwargs):
        if path == item or path == root:
            probes.append(path)
        return stat(path, *args, **kwargs)

    async def model(store, provider, messages, allow):
        assert not allow and "原始正文" not in str(messages)
        calls.append(messages)
        yield "text", "按通用知识解释。"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        await c.post("local-files/roots/add", json={"path": str(root)})
        monkeypatch.setattr(Path, "stat", observe)
        sid = 0

        async def send(text, approval, quick=True):
            nonlocal sid
            probes.clear()
            job = asyncio.create_task(
                c.post(
                    "chat",
                    json=dict(
                        sid=sid,
                        text=text,
                        unified=True,
                        auto_route=True,
                        quick_reads=quick,
                        provider="ollama",
                    ),
                )
            )
            for _ in range(200):
                active = list(c._transport.app.state.active_chats.values())
                if job.done() or (active and active[0].pending):
                    break
                await asyncio.sleep(0.01)
            assert not probes, (text, probes)
            if approval is not None:
                assert not job.done(), text
                (token,) = active[0].pending
                await post("decision", token=token, accept=approval)
            result = (await asyncio.wait_for(job, 3)).raise_for_status()
            events = [json.loads(line) for line in result.text.splitlines()]
            sid = events[0]["value"]
            cards = [e["value"] for e in events if e["kind"] == "approval"]
            assert [x["tool"] for x in cards] == (
                [] if approval is None else ["path_check"]
            )
            if cards:
                assert file_access.SCOPE in cards[0]["args"]["权限"]
            if not approval:
                assert not probes
            return result.text

        assert "原始正文" in await send(f"读一读「{item}」", True)
        assert "原始正文" not in await send(f"读一读「{item}」", False)
        assert "原始正文" in await send(f"读一读「{item}」", True, False)
        await send(f"/目录 {root}", True)
        await send("/命令 ls", False)
        await send("/文件列表", False)
        await send("读取 observation.txt", False)
        await send(f"在操作系统规范里，{item} 的含义是什么？", None)
        assert len(calls) == 1
        await send(f"「{item}」这个你怎么看呢？", False)
        assert len(calls) == 2 and str(item) not in str(calls[-1])
        assert file_access.BOUNDARY in await send("麻烦展示父目录", None)
        assert file_access.description() in await send("你支持浏览文件夹吗？", None)
        assert not probes

    asyncio.run(scenario(tmp_path / "private", check))


def test_profile_injection_failure_and_mismatch(tmp_path, monkeypatch):
    calls = []

    async def model(store, provider, messages, allow):
        calls.append(messages[0]["content"])
        yield "text", "错误的旧称谓"

    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        await post("profile", address="小舟")

        async def ask(text):
            res = await c.post(
                "chat",
                json=dict(text=text, unified=True, auto_route=True, provider="ollama"),
            )
            return res.raise_for_status().text

        assert "小舟" in await ask("你会怎么称呼我？")
        await ask("帮我分析学习计划")
        assert len(calls) == 2 and all(
            'UserProfile.address="小舟"' in prompt for prompt in calls
        )
        (tmp_path / "memory" / "identity.json").write_text("{")
        assert "用户档案读取失败" in await ask("你会怎么称呼我？")
        assert len(calls) == 2

    asyncio.run(scenario(tmp_path, check))


def test_knowledge_and_actions_are_distinct():
    for target in ("/usr/share", "/srv/pool/unused", "~/cache", "/usr/lib64"):
        for abstract in ("按照约定，{} 一般有什么作用？", "解释一下 {} 的用途。"):
            assert paths.read_intent(abstract.format(target)) is None
        for action in (
            "请检查这台机器的 {} 并说明用途",
            "今天就看 {} 吧",
            "打开 {} 看看有什么",
        ):
            assert paths.read_intent(action.format(target))[1] == target
