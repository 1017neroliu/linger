"""跨会话验收只使用临时用户根及虚构资料。"""

import asyncio
import json
import sqlite3

import pytest
import agent
import recall
import tools
from memory import index, personal
from storage import Store, atomic
from test_acceptance import run_chat
from test_stage3 import scenario

INTRO = "我叫张三，家里有四口人，我和妻子，还有一个儿子和一个女儿。妻子是老师，儿子8岁，女儿5岁。帮我记住这些信息。"
QUESTION = "介绍下我的家庭情况呢"
UPDATE = "之前说错了，我妻子现在已经不当老师了，改做会计了，帮我更新一下。"


def chat(s, sid, text, approve=None, provider="offline"):
    answer, events = run_chat(s, sid, text, provider, approve)
    assert not [e for e in events if e["kind"] == "error"], events
    return answer


def save(s):
    assert "USER.md" in chat(s, 1, INTRO, True)
    assert "妻子是老师" in s.notes()["USER.md"]
    assert s.rows("SELECT 1 FROM recall_docs WHERE file='USER.md'")
    assert s.rows(
        "SELECT 1 FROM audit WHERE action='remember USER.md' AND result='完成'"
    )


def test_restart_and_paraphrases(tmp_path):
    s = Store(tmp_path)
    save(s)
    save(s)
    assert s.notes()["USER.md"].count("张三") == 1
    s.db.close()
    s = Store(tmp_path)
    for i, (prompt, expected) in enumerate(
        [
            (QUESTION, "妻子是老师"),
            ("你还记得我家里的情况吗", "儿子8岁"),
            ("我家里有哪些人", "女儿5岁"),
            ("我家有几口人？", "四口"),
            ("我爱人是做什么工作的？", "老师"),
            ("我有几个孩子？", "女儿"),
            ("我之前跟你说过家庭情况吗？", "张三"),
            ("你对我的家庭了解多少？", "妻子"),
            ("我之前跟你说过的家庭背景是什么", "四口"),
            ("说说你对我家庭的了解", "儿子"),
            ("你还记得我老婆和孩子的情况吗", "女儿"),
            ("你还记得我吗", "张三"),
        ],
        2,
    ):
        answer = chat(s, i, prompt, provider="openai")
        assert expected in answer and "帮我记住" not in answer
    assert "妻子" in chat(
        s,
        2,
        "上一个会话我刚介绍完，你还追加到记忆文件中了，切了一个新的对话就一点都想不起来了？",
    )
    assert "没有找到" in chat(s, 20, "我父亲叫什么名字？")
    assert "没有找到" in chat(s, 21, "我父母是做什么的？")
    assert "张三" not in str(s.rows("SELECT action,result FROM audit"))
    s.db.close()


def test_distractors_index_outage_and_fallback(tmp_path, monkeypatch):
    s = Store(tmp_path)
    for i in range(400):
        s.add(1, "user", f"我的项目 docs/architecture.md 架构文档 {i}")
    s.add(2, "user", QUESTION)
    s.add(3, "assistant", "我的女儿叫不存在")
    s.add(4, "user", "比如我家有十口人")
    atomic(s.memory / "2024-06-01.md", "我妈妈是一名园艺师")
    s.add(5, "user", "我的哥哥在研究天文学")
    index.reset(s)
    s.embedding_block = "语义服务不可用"

    def failure(*args):
        raise sqlite3.OperationalError("mock")

    monkeypatch.setattr(index, "sync", failure)
    assert "园艺师" in chat(s, 6, "我妈妈是做什么的？")
    assert "天文学" in chat(s, 7, "介绍一下我的哥哥")
    assert "没有找到" in chat(s, 8, "我女儿叫什么名字？")
    hits = asyncio.run(recall.ranked_search(s, "家庭情况"))
    assert hits and all(
        "docs/" not in h["text"] and "十口" not in h["text"] and QUESTION != h["text"]
        for h in hits
    )
    assert len(recall.search(s, QUESTION)) == 2
    s.db.close()


def test_update_and_forget_after_rebuild(tmp_path):
    s = Store(tmp_path)
    save(s)
    assert "已更新" in chat(s, 2, UPDATE, True)
    answer = chat(s, 3, "我妻子现在是做什么工作的？")
    assert "会计" in answer and "老师" not in answer
    assert "老师" not in chat(s, 4, QUESTION)
    assert "已移除" in chat(s, 5, "请忘记我妻子的职业", True)
    s.db.close()
    s = Store(tmp_path)
    index.reset(s)
    index.sync(s)
    assert "没有找到" in chat(s, 6, "我老婆是做什么的？")
    answer = chat(s, 7, QUESTION)
    assert "儿子8岁" in answer and "老师" not in answer and "会计" not in answer
    for word in ("老师", "会计"):
        assert not recall.search(s, word)
    assert s.rows("SELECT 1 FROM messages WHERE content=?", INTRO)
    s.db.close()


def test_two_roots_and_untrusted_channels(tmp_path):
    a, b = Store(tmp_path / "a"), Store(tmp_path / "b")
    save(a)
    chat(b, 1, "请记住我爱人是木匠", True)
    assert "木匠" not in chat(a, 2, QUESTION)
    assert "张三" not in chat(b, 2, QUESTION) and "木匠" in chat(b, 3, QUESTION)
    for sid, body in [
        (4, "我的父亲叫不应出现"),
        (5, "我的父亲叫项目资料"),
        (6, "我的父亲叫归档资料"),
    ]:
        b.add(sid, "user", body)
    b.db.execute("INSERT INTO peers VALUES('telegram','x','y',4)")
    b.db.execute("INSERT INTO pi_sessions VALUES(5,'p','s')")
    b.db.execute("INSERT INTO session_flags VALUES(6,0,1)")
    assert "没有找到" in chat(b, 7, "我父亲叫什么名字？")
    assert not recall.search(b, "不应出现")
    a.db.close()
    b.db.close()


def test_write_and_read_failures(tmp_path, monkeypatch):
    s = Store(tmp_path)

    def denied(*a):
        raise PermissionError("synthetic")

    monkeypatch.setattr(tools, "atomic", denied)
    a, events = run_chat(s, 1, INTRO, "offline", True)
    assert not a and "记忆未保存" in str(events)
    assert "没有找到" in chat(s, 2, QUESTION)
    monkeypatch.setattr(s, "notes", denied)
    a, events = run_chat(s, 3, QUESTION)
    assert not a and "读取或校验失败" in str(events)
    assert "丢失" not in str(events)
    s.db.close()


def test_rejected_and_revoked(tmp_path):
    s = Store(tmp_path)
    chat(s, 1, INTRO, False)
    assert not s.notes()["USER.md"] and "没有找到" in chat(s, 2, QUESTION)
    save(s)
    chat(s, 3, UPDATE, False)
    assert "老师" in chat(s, 4, "我老婆做什么工作？")
    chat(s, 5, "请忘记我的家庭信息", False)
    assert "儿子" in chat(s, 6, QUESTION)
    s.db.close()


def test_real_prompt_budget_and_false_receipts(tmp_path, monkeypatch):
    s = Store(tmp_path)
    save(s)
    atomic(
        s.memory / "USER.md", s.notes()["USER.md"] + "架构说明及关于我的内容。\n" * 500
    )

    async def model(store, provider, messages, allow):
        prompt = messages[0]["content"]
        assert "儿子8岁" in prompt and prompt.count("架构说明") < 200
        yield "text", "我已"
        yield "text", "经记住了。"
        yield "text", "我已检索过记忆文件。"

    monkeypatch.setattr(agent, "model", model)
    for i, provider in enumerate(("openai", "ollama"), 2):
        answer = chat(s, i, "结合我家里孩子的兴趣，推荐周末去处", provider=provider)
        assert "记住了" not in answer and "检索过" not in answer and "回执" in answer
        assert not s.rows(
            "SELECT 1 FROM audit WHERE sid=? AND action LIKE 'remember%'", i
        )
    s.db.close()


def test_http_cross_session_and_restart(tmp_path):
    async def ask(c, post, text, approve=False):
        task = asyncio.create_task(
            c.post(
                "chat",
                json=dict(provider="offline", text=text, unified=True, auto_route=True),
            )
        )
        if approve:
            for _ in range(150):
                active = c._transport.app.state.active_chats
                if active and (pending := next(iter(active.values())).pending):
                    await post("decision", token=next(iter(pending)), accept=True)
                    break
                await asyncio.sleep(0.01)
        response = await asyncio.wait_for(task, 4)
        response.raise_for_status()
        rows = [json.loads(line) for line in response.text.splitlines()]
        return rows[0]["value"], "".join(
            e["value"] for e in rows if e["kind"] == "text"
        )

    async def before(c, get, post, wait):
        sid, result = await ask(c, post, INTRO, True)
        assert "USER.md" in result
        other, result = await ask(c, post, QUESTION)
        assert other != sid and "四口人" in result

    async def after(c, get, post, wait):
        _, result = await ask(c, post, "我爱人做什么工作？")
        assert "老师" in result
        hits = await post("recall", query="家庭情况")
        assert hits[0]["source"].startswith("USER.md:") and all(
            "？" not in h["text"] for h in hits
        )
        await ask(c, post, UPDATE, True)
        assert "会计" in (await ask(c, post, "我妻子是做什么的？"))[1]
        await ask(c, post, "请忘记我妻子的职业", True)

    async def restart(c, get, post, wait):
        assert "没有找到" in (await ask(c, post, "我爱人做什么工作？"))[1]

    for fn in (before, after, restart):
        asyncio.run(scenario(tmp_path, fn))


def test_other_profile_fields_and_aliases(tmp_path):
    s = Store(tmp_path)
    chat(s, 1, "请记住我的常用编辑器是星环", True)
    chat(s, 2, "请记住我的长期目标是学习木工", True)
    chat(s, 3, "请记住我的偏好是回答简短", True)
    for prompt, word in [
        ("我的常用编辑器是什么？", "星环"),
        ("我的长期目标是什么？", "学习木工"),
        ("我的偏好是什么？", "简短"),
    ]:
        assert word in chat(s, 4, prompt)
    assert "没有找到" in chat(s, 5, "我的毕业学校是什么？")
    s.db.close()


def test_unverified_readback_and_failed_index(tmp_path, monkeypatch):
    s = Store(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(tools, "atomic", lambda *_: None)
        answer, events = run_chat(s, 1, INTRO, "offline", True)
        assert not answer and "未确认" in str(events)

    def failure(*args):
        raise sqlite3.OperationalError("offline")

    monkeypatch.setattr(index, "files", failure)
    assert "索引待更新" in chat(s, 2, INTRO, True)
    assert "妻子是老师" in chat(s, 3, QUESTION)
    s.db.close()


def test_cloud_tool_receives_only_relevant_sources(tmp_path, monkeypatch):
    s = Store(tmp_path)
    save(s)
    s.add(2, "user", "我已更新 docs/architecture.md")
    calls = []

    async def model(store, provider, messages, allow):
        calls.append(bool(allow))
        if allow:
            assert "妻子是老师" in messages[0]["content"]
            yield "call", dict(
                id="x",
                function=dict(
                    name="recall", arguments=json.dumps({"query": "家庭情况"})
                ),
            )
        else:
            result = json.loads(messages[-1]["content"])["data"]
            assert "妻子是老师" in result and "docs/" not in result
            yield "text", "可以根据这些资料安排。"

    monkeypatch.setattr(agent, "model", model)
    assert "安排" in chat(s, 4, "结合家庭情况推荐周末安排", provider="openai")
    assert calls == [True, False]
    s.db.close()


def test_manual_exclusion_survives_line_change_and_prompt(tmp_path, monkeypatch):
    async def check(c, get, post, wait):
        s = c._transport.app.state.discovery.store
        path = s.memory / "USER.md"
        atomic(path, "我父亲叫苏禾")
        hit = (await post("recall", query="苏禾"))[0]
        await post("exclude", digest=hit["digest"])
        atomic(path, "偏好：简短\n我父亲叫苏禾")
        index.reset(s)
        index.sync(s)
        assert not await post("recall", query="苏禾")
        assert not await post("recall", query="我父亲叫什么名字？")

        async def model(store, provider, messages, allow):
            assert "苏禾" not in str(messages)
            yield "text", "完成"

        monkeypatch.setattr(agent, "model", model)
        res = await c.post(
            "chat", json={"provider": "ollama", "text": "简短回答一个问题"}
        )
        assert "完成" in res.text

    asyncio.run(scenario(tmp_path, check))


def test_revision_change_rejects_stale_approval(tmp_path):
    s = Store(tmp_path)
    save(s)

    async def check():
        run = agent.Run(s, 2)
        s.add(2, "user", UPDATE)
        task = asyncio.create_task(run.start("offline", UPDATE))
        while event := await asyncio.wait_for(run.queue.get(), 3):
            if event["kind"] == "approval":
                atomic(s.memory / "USER.md", "妻子是研究员")
                run.pending[event["value"]["token"]].set_result(True)
        await task
        assert not run.answer and s.notes()["USER.md"] == "妻子是研究员"

    asyncio.run(check())
    s.db.close()


@pytest.mark.parametrize(
    "note,query,expected",
    [
        ("用户说儿子团团“喜欢画画”。", "我儿子叫什么", "团团"),
        ("我的女儿小名叫果果。", "我女儿叫什么名字？", "果果"),
        ("周舟是我的儿子，喜欢足球。", "我儿子叫什么", "周舟"),
        ("我妈妈的名字是陆芳。", "妈妈叫什么名字", "陆芳"),
        ("我妻子，名叫李晴。", "我爱人叫什么", "李晴"),
        ("他是我的儿子，出生于2020年1月1日。", "我儿子叫什么", "没有找到"),
        ("儿子叫我爸爸。", "我儿子叫什么", "没有找到"),
        ("我儿子今年8岁，我女儿叫安安。", "我儿子叫什么", "没有找到"),
        ("我儿子是小学生，妻子叫秦月。", "我儿子叫什么", "没有找到"),
        ("我儿子喜欢画画。", "我儿子叫什么", "没有找到"),
    ],
)
def test_kin_names(note, query, expected):
    result = personal.answer(query, [dict(text=note)])
    assert expected in result and "喜欢画画" not in result


def test_kin_name_and_birthday_across_sources(tmp_path):
    from datetime import date

    s = Store(tmp_path)
    atomic(s.memory / "USER.md", "用户说儿子团团“喜欢画画”。")
    atomic(s.memory / "MEMORY.md", "他是我的儿子，2020年1月1日上午10点出生。")
    s.db.close()
    s = Store(tmp_path)
    assert "团团" in chat(s, 1, "我儿子叫什么")
    result = chat(s, 2, "我儿子叫什么，今年多大了")
    assert "团团" in result and f"{date.today().year-2020}周岁" in result
    assert "2020" not in result and "画画" not in result
    assert "团团" in recall.search(s, "我儿子叫什么")[0]["text"]
    s.db.close()
