import asyncio
import json
import pytest
import agent
from core.read_policy import automatic
from test_stage3 import scenario

URL = "https://www.chinanews.com.cn/sh/2026/12-28/10756005.shtml"


@pytest.mark.parametrize(
    "tool,args,text,allowed",
    [
        ("fetch", {"url": URL}, f"请帮我解读这条新闻\n{URL}", True),
        ("fetch", {"url": URL}, f"不要打开{URL}", False),
        ("fetch", {"url": URL + "?extra=a"}, URL, False),
        ("fetch", {"url": URL}, URL + "-other", False),
        ("fetch", {"url": URL + "?token=foo"}, URL + "?token=foo", False),
        (
            "fetch",
            {"url": "https://example.org/delete"},
            "打开 https://example.org/delete",
            False,
        ),
        (
            "browse",
            {"url": URL, "steps": '[{"action":"extract","selector":"p"}]'},
            URL,
            True,
        ),
        (
            "browse",
            {"url": URL, "steps": '[{"action":"click","selector":"a"}]'},
            URL,
            False,
        ),
        ("search", {"query": "天气"}, "帮我搜索天气", True),
        ("search", {"query": "档案里的私密关键词"}, "帮我搜索天气", False),
        ("search", {"query": "手机号"}, "搜索手机号", False),
        ("shell", {"command": "ls"}, "看看文件", False),
        ("shell", {"command": "rm"}, "删除", False),
        ("write", {}, "写入", False),
        ("remember", {}, "记住", False),
        ("mcp", {}, "调用", False),
    ],
)
def test_policy(tool, args, text, allowed):
    assert automatic(tool, args, text) == allowed


def test_auto_read_only_chat(tmp_path, monkeypatch):
    calls = []

    async def execute(store, tool, args, *rest):
        calls.append(tool)
        return "公开资料"

    async def model(store, provider, messages, allow):
        if allow:
            yield (
                "call",
                dict(
                    id="1",
                    function=dict(name="fetch", arguments=json.dumps(dict(url=URL))),
                ),
            )
        else:
            yield "text", "已阅读"

    monkeypatch.setattr(agent, "execute", execute)
    monkeypatch.setattr(agent, "model", model)

    async def check(c, get, post, wait):
        for provider, text in [
            ("openai", "解读这条新闻\n" + URL),
            ("offline", "打开 " + URL),
            ("offline", "/搜索 杭州天气"),
            ("offline", "/命令 rm"),
        ]:
            res = await asyncio.wait_for(
                c.post(
                    "chat",
                    json=dict(
                        provider=provider,
                        text=text,
                        quick_reads=True,
                        unified=True,
                        auto_route=True,
                        ask_extra_memory=False,
                    ),
                ),
                3,
            )
            assert (
                res.status_code == 200
                and "approval" not in res.text
                and "等待确认" not in res.text
            ), res.text
            if text.endswith("rm"):
                assert "已拦截" in res.text
        from test_local_files import ask

        _, _, events = await ask(c, post, "/命令 ls", approvals=[True])
        assert [e["value"]["tool"] for e in events if e["kind"] == "approval"] == [
            "path_check"
        ]
        assert calls == ["fetch", "fetch", "search", "shell"]

    asyncio.run(scenario(tmp_path, check))
